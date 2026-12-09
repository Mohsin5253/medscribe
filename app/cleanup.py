"""Transcript polish: a fast LLM fixes punctuation and mis-heard medical terms in each Whisper segment.

This is the step that makes dictation tools read like typed text. It is deliberately conservative:
the model may only correct how things were written, never what was said, and any output that drifts
too far from the raw text (or fails) falls back to the raw Whisper text. The raw text is always kept.
"""

from __future__ import annotations

import difflib
import logging
import re
from collections.abc import Sequence
from typing import Protocol

from . import vocabulary as vocab

log = logging.getLogger(__name__)

CLEANUP_PROMPT = """You proofread live speech-to-text output from a doctor-patient consultation.
You get the recent transcript for context and one NEW segment. Return the whole NEW segment, corrected.
Keep every spoken word in order, including the start of the sentence ("so he's been taking ...").

Fix only:
- punctuation, capitalisation and sentence breaks;
- words Whisper clearly mis-heard, mainly drug names, conditions, anatomy and units \
(e.g. "met forming" -> "metformin", "azithro my sin" -> "azithromycin", "a ml o deep in" -> "amlodipine");
- numbers and doses in standard clinical form ("five hundred milligrams" -> "500 mg", \
"one forty over ninety" -> "140/90");
- filler words (um, uh, you know) and stutters that carry no meaning.

Never:
- add, remove or change any symptom, negation ("no", "not", "denies"), dose, frequency, duration or name;
- add a unit that was not spoken ("forty" stays "40", never "40 mg");
- swap a drug for a different one: correct a drug name only to the drug that sounds the same, else keep it as heard;
- summarise, reorder, answer questions or add words that were not spoken;
- translate: keep Hindi and Hinglish exactly as spoken, in the same script.

If unsure, keep the original wording. Output the corrected segment text only, no quotes or comments."""

NUMBER = re.compile(r"\d+(?:\.\d+)?")
# Words are runs between spaces and punctuation, not regex \w: \w splits Devanagari at vowel signs.
WORD = re.compile(r"[^\s\d.,;:!?।|\"'“”‘’()\[\]{}<>/\\\-–—_*#+=%&]+")
MAX_MISSING = 0.15  # share of spoken words the polish may lose (merged mis-hearings, stutters)

# Words the polish is allowed to remove or turn into digits and abbreviations.
DROPPABLE = {
    "um", "umm", "uh", "uhh", "er", "erm", "hmm", "mm", "ah", "like", "you", "know",
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
    "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty",
    "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "point", "over", "and",
    "milligram", "milligrams", "microgram", "micrograms", "gram", "grams", "millilitre", "millilitres",
    "milliliter", "milliliters", "units", "percent", "per", "degrees",
}
# A word the polish introduces must come from what was heard: a single word or up to five run together
# ("a ml o deep in" -> amlodipine, 0.80) at this similarity. It stops drug swaps such as
# "tell Misartan" -> Losartan (0.75), where the right answer was telmisartan (0.96).
MIN_EXPLAINED = 0.8
EXPLAIN_FROM_LETTERS = 5  # shorter words (Hinglish spellings like "meh" -> "mein") are not checked
UNITS = {
    "mg": {"mg", "milligram", "milligrams"}, "mcg": {"mcg", "microgram", "micrograms"},
    "ml": {"ml", "millilitre", "millilitres", "milliliter", "milliliters"}, "g": {"g", "gram", "grams"},
    "kg": {"kg", "kilogram", "kilograms", "kilo", "kilos"}, "iu": {"iu", "units", "unit"},
    "mmhg": {"mmhg", "mercury"},
}
NEGATIONS = {"no", "not", "never", "denies", "denied", "without", "nahi", "nahin", "nahī", "नहीं", "न"}


class Cleaner(Protocol):
    def clean(self, text: str, context: str = "", vocabulary: Sequence[str] = ()) -> str: ...


def _words(text: str) -> list[str]:
    return [w.lower() for w in WORD.findall(text.replace("n't", " not"))]


def _survives(word: str, cleaned_words: list[str]) -> bool:
    if word in cleaned_words:
        return True
    # A correction keeps a trace of the mis-hearing: "met forming" -> "metformin", "pencil in" -> "penicillin".
    return any(
        (len(word) >= 2 and word in c) or difflib.SequenceMatcher(None, word, c).ratio() >= 0.7
        for c in cleaned_words
    )


def _explained(word: str, raw_words: list[str]) -> bool:
    for n in range(1, 6):
        for i in range(len(raw_words) - n + 1):
            if difflib.SequenceMatcher(None, word, "".join(raw_words[i : i + n])).ratio() >= MIN_EXPLAINED:
                return True
    return False


def acceptable(raw: str, cleaned: str, vocabulary: Sequence[str] = ()) -> bool:
    """Guard against an LLM that rewrites, drops or invents content instead of proofreading."""
    if not cleaned:
        return False
    if len(cleaned) / max(len(raw), 1) > 1.6:  # it added content
        return False
    # Digits Whisper wrote must survive (doses, vitals); spelled-out numbers may become new digits.
    if not set(NUMBER.findall(raw)) <= set(NUMBER.findall(cleaned)):
        return False
    raw_words, cleaned_words = _words(raw), _words(cleaned)
    # Negations flip clinical meaning ("no chest pain"), so their count must match exactly.
    if sum(w in NEGATIONS for w in raw_words) != sum(w in NEGATIONS for w in cleaned_words):
        return False
    # Units must have been spoken: "500" must not silently become "500 mg".
    for unit, spoken_forms in UNITS.items():
        if cleaned_words.count(unit) > sum(raw_words.count(f) for f in spoken_forms):
            return False
    # New words must trace back to the audio (or be one of the clinician's own vocabulary words).
    known = set(raw_words) | {w.lower() for w in vocab.words_of(list(vocabulary))}
    for word in set(cleaned_words) - known:
        if len(word) >= EXPLAIN_FROM_LETTERS and not _explained(word, raw_words):
            return False
    spoken = [w for w in raw_words if w not in DROPPABLE]
    missing = sum(not _survives(w, cleaned_words) for w in spoken)
    return missing <= MAX_MISSING * len(spoken)


class GroqCleaner:
    def __init__(self, api_key: str, model: str = "openai/gpt-oss-20b", client: object | None = None) -> None:
        if client is None:
            from groq import Groq

            client = Groq(api_key=api_key, timeout=15.0, max_retries=1)
        self.client = client
        self.model = model

    def clean(self, text: str, context: str = "", vocabulary: Sequence[str] = ()) -> str:
        raw = text.strip()
        if len(raw) < 3:
            return raw
        terms = vocab.prompt_text(list(vocabulary), 1500)
        spelling = f"Always spell these names and terms exactly like this: {terms}\n\n" if terms else ""
        recent = context.strip()[-600:] or "(start of consultation)"
        user = f"{spelling}Recent transcript:\n{recent}\n\nNEW segment:\n{raw}"
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                temperature=0,
                reasoning_effort="low",
                max_completion_tokens=1024,
                messages=[{"role": "system", "content": CLEANUP_PROMPT}, {"role": "user", "content": user}],
            )
            # split() also folds the narrow/no-break spaces models like to put in "500 mg".
            cleaned = " ".join((response.choices[0].message.content or "").split()).strip('"').strip()
        except Exception as exc:  # polish is best-effort: the raw text is still correct Whisper output
            log.warning("Transcript cleanup failed: %s", exc)
            return raw
        if not acceptable(raw, cleaned, vocabulary):
            log.info("Cleanup rejected (too different from the raw text)")
            return raw
        return cleaned
