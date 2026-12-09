"""Hindi interviews: show what the patient said in English letters, with the English meaning underneath.

Whisper transcribes Hindi most accurately in Devanagari (its training script), so that is what it is asked
for. A fast LLM then writes the same words in English letters the everyday Hinglish way ("Mujhe teen din se
bukhar hai") and translates them. The Devanagari stays in the record as what Whisper heard.
"""

from __future__ import annotations

import json
import logging
import re
from typing import NamedTuple, Protocol

log = logging.getLogger(__name__)

PROMPT = """A patient in an Indian clinic said the NEW line below (speech-to-text, usually Hindi in Devanagari,
sometimes with English words). Return it two ways:

- "roman": a strict word-for-word transliteration of EXACTLY these words into English letters: the same
  words, in the same order, the same number of words. Do not correct, add, drop, reorder or translate
  anything. Use the common everyday Hinglish spelling Indians type on phones ("Mujhe teen din se bukhar
  hai", "pet mein dard", "nahin"). Words that are English (medicine names, "BP", "sugar", "tablet") are
  written as normal English. Keep the punctuation; start with a capital letter.
- "english": a faithful, natural English translation, in the speaker's own voice ("I have stomach pain").
  Preserve every symptom, number, duration, unit, medicine name and negation exactly. Do not infer
  a dose, diagnosis, medicine or intended symptom from an unclear word. Keep numbers written as digits
  in the input as digits in both outputs. For example, keep an ambiguous
  use of "sugar" as "sugar", rather than turning it into a diagnosis of diabetes.
Use the recent conversation only to understand the line.
Return JSON only: {"roman": string, "english": string}"""


class Rendered(NamedTuple):
    roman: str
    english: str


class Renderer(Protocol):
    def render(self, text: str, context: str = "") -> Rendered: ...


def has_devanagari(text: str) -> bool:
    return any("ऀ" <= ch <= "ॿ" for ch in text)


def _word_count(text: str) -> int:
    return len([w for w in text.replace("।", " ").split() if any(ch.isalnum() for ch in w)])


def same_words(original: str, roman: str) -> bool:
    """Word for word: the transliteration may differ by at most one word (a split or joined compound)."""
    return abs(_word_count(original) - _word_count(roman)) <= max(1, _word_count(original) // 12)


# A plain letter-by-letter fallback, used only when the model's transliteration is not word for word.
_VOWELS = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ए": "e", "ऐ": "ai",
           "ओ": "o", "औ": "au", "ऑ": "o"}
_SIGNS = {"ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o",
          "ौ": "au", "ॉ": "o", "ं": "n", "ँ": "n", "ः": "h", "़": "", "्": ""}
_CONSONANTS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh",
               "ञ": "n", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d",
               "ध": "dh", "न": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r",
               "ल": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h"}
_NUKTA = {"क": "q", "ख": "kh", "ग": "gh", "ज": "z", "फ": "f", "ड": "r", "ढ": "rh"}
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def transliterate(text: str) -> str:
    """Devanagari -> simple English letters, word for word (no inherent 'a' at word ends, as in speech)."""
    import unicodedata

    out = []
    for word in unicodedata.normalize("NFD", text).translate(_DIGITS).replace("।", ".").split():
        letters: list[str] = []
        chars = list(word)
        for i, ch in enumerate(chars):
            nxt = chars[i + 1] if i + 1 < len(chars) else ""
            if ch in _CONSONANTS:
                letters.append(_NUKTA[ch] if nxt == "़" and ch in _NUKTA else _CONSONANTS[ch])
                after = chars[i + 2] if nxt == "़" and i + 2 < len(chars) else nxt
                if after and after not in _SIGNS and after in _CONSONANTS:
                    letters.append("a")  # inherent vowel between consonants
            elif ch in _VOWELS:
                letters.append(_VOWELS[ch])
            elif ch in _SIGNS:
                letters.append(_SIGNS[ch])
            else:
                letters.append(ch)
        out.append("".join(letters))
    roman = " ".join(out)
    return roman[:1].upper() + roman[1:]


class GroqRenderer:
    def __init__(self, api_key: str, model: str = "openai/gpt-oss-20b", client: object | None = None) -> None:
        if client is None:
            from groq import Groq

            client = Groq(api_key=api_key, timeout=15.0, max_retries=1)
        self.client = client
        self.model = model

    def render(self, text: str, context: str = "") -> Rendered:
        text = " ".join(text.split())
        if not text:
            return Rendered("", "")
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                temperature=0,
                reasoning_effort="low",
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": PROMPT},
                    {"role": "user",
                     "content": f"Recent conversation:\n{context[-800:] or '(start)'}\n\nNEW line:\n{text}"},
                ],
            )
            data = json.loads(response.choices[0].message.content or "{}")
            roman = " ".join(str(data.get("roman", "")).split())
            english = " ".join(str(data.get("english", "")).split())
        except Exception as exc:  # display falls back to what Whisper wrote; nothing is lost
            log.warning("Hindi rendering failed (%s)", type(exc).__name__)
            return Rendered(transliterate(text), "")
        # The roman line must be the patient's exact words: in English letters, and word for word.
        if not roman or has_devanagari(roman) or not same_words(text, roman):
            log.info("Transliteration rejected (not word for word); using the deterministic one")
            roman = transliterate(text)
        spoken_numbers = re.findall(r"\d+(?:[.,]\d+)?", text.translate(_DIGITS))
        if spoken_numbers:
            roman_numbers = re.findall(r"\d+(?:[.,]\d+)?", roman)
            english_numbers = re.findall(r"\d+(?:[.,]\d+)?", english)
            if spoken_numbers != roman_numbers:
                roman = transliterate(text)
            if spoken_numbers != english_numbers:
                english = ""
        return Rendered(roman, english)


NAME_PROMPT = """Write this person's first name in Devanagari exactly as an Indian would pronounce it
(e.g. "Mohsin" -> "मोहसिन", "Priya" -> "प्रिया", "John" -> "जॉन"). Return JSON only: {"name": string}"""


class NameSpeller:
    """The patient's first name in Devanagari for the Hindi voice; cached, falls back to the typed name."""

    def __init__(self, api_key: str, model: str = "openai/gpt-oss-20b", client: object | None = None) -> None:
        self.api_key, self.model, self.client = api_key, model, client
        self._cache: dict[str, str] = {}

    def spell(self, name: str) -> str:
        name = " ".join(name.split())
        if not name or has_devanagari(name):
            return name
        if name in self._cache:
            return self._cache[name]
        try:
            if self.client is None:
                from groq import Groq

                self.client = Groq(api_key=self.api_key, timeout=10.0, max_retries=1)
            response = self.client.chat.completions.create(
                model=self.model, temperature=0, reasoning_effort="low", response_format={"type": "json_object"},
                messages=[{"role": "system", "content": NAME_PROMPT}, {"role": "user", "content": name}],
            )
            spelled = " ".join(str(json.loads(response.choices[0].message.content or "{}").get("name", "")).split())
        except Exception as exc:
            log.warning("Could not spell the name in Devanagari: %s", exc)
            return name
        # Only a short, pure-Devanagari answer is trusted.
        result = spelled if spelled and has_devanagari(spelled) and len(spelled) <= 3 * len(name) else name
        self._cache[name] = result
        return result
