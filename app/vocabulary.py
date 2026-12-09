"""Personal vocabulary: names and terms that must always be spelled exactly as the clinician wrote them.

Whisper gets the vocabulary in its prompt, which helps but does not guarantee spelling (it hears
"Mohsin Ismail Sidhpurwala" as "Mohasin ... Siddhpurwala"). So after transcription every near-miss
of a vocabulary word is replaced with the exact spelling, including a word heard as several
("Sid pur wala" -> "Sidhpurwala"). Matching is conservative (same first letter, high similarity,
words of 4+ letters, common words never touched) so ordinary speech is not rewritten.
"""

from __future__ import annotations

import difflib
import re

from .drugs import DRUGS

MAX_TERMS = 200
MAX_TERM_CHARS = 60
MIN_WORD = 4  # shorter words are too easy to confuse ("Ali" vs "all")
MIN_SIMILARITY = 0.8
TITLES = {"dr", "dr.", "doctor", "mr", "mr.", "mrs", "mrs.", "ms", "ms.", "prof", "prof."}

# Everyday words a fuzzy match must never replace, even if they look like a vocabulary word.
COMMON = set(
    """
    about after again also always another because before being between both came come could day days
    does doing done down each even every from going good have having here into just know last like
    made make many more most much must name never next only other over said same says should since
    some still such take than that their them then there these they thing think this those time today
    told very want were what when where which while will with would year years your mother father
    sister brother morning evening night week weeks month months pain fever cough blood pressure sugar
    tablet tablets twice daily once three four five seven eight nine hundred thousand
    clinic hospital centre center medical health care nursing home doctor patient
    """.split()
)

TOKEN = re.compile(r"\S+")
EDGE_PUNCT = "\"'“”‘’()[]{}.,;:!?।"


def normalize(terms: list[str]) -> list[str]:
    """Trim, de-duplicate (case-insensitively, keeping the first spelling) and bound the list."""
    seen: set[str] = set()
    out: list[str] = []
    for term in terms:
        term = " ".join(str(term).split())[:MAX_TERM_CHARS]
        if term and term.lower() not in seen:
            seen.add(term.lower())
            out.append(term)
    return out[:MAX_TERMS]


def name_terms(name: str) -> list[str]:
    """The clinician's own name, without titles: "Dr. Mohsin Sidhpurwala" -> ["Mohsin Sidhpurwala"]."""
    words = [w for w in name.split() if w.lower() not in TITLES]
    return [" ".join(words)] if words else []


def words_of(terms: list[str]) -> list[str]:
    """Single words worth matching on, e.g. ["Mohsin", "Ismail", "Sidhpurwala", "telmisartan"]."""
    out: list[str] = []
    for term in terms:
        for w in term.split():
            w = w.strip(EDGE_PUNCT)
            if len(w) >= MIN_WORD and w not in out:
                out.append(w)
    return out


def prompt_text(terms: list[str], limit: int) -> str:
    """Comma-separated terms that fit in ``limit`` characters (Whisper's prompt is small)."""
    picked: list[str] = []
    used = 0
    for term in terms:
        if used + len(term) + 2 > limit:
            break
        picked.append(term)
        used += len(term) + 2
    return ", ".join(picked)


def _split(token: str) -> tuple[str, str, str]:
    core = token.strip(EDGE_PUNCT)
    if not core:
        return token, "", ""
    start = token.find(core)
    return token[:start], core, token[start + len(core):]


MAX_JOIN = 5  # a drug can be heard as up to five fragments: "a ml o deep in" -> amlodipine


def _best(candidate: str, targets: list[str]) -> tuple[str | None, float]:
    """The closest target and its similarity, or (None, 0) when nothing is close enough."""
    c = candidate.lower()
    if len(c) < MIN_WORD or c in COMMON:
        return None, 0.0
    best, best_score = None, 0.0
    for t in targets:
        tl = t.lower()
        if c == tl:
            return t, 1.0
        if c[0] != tl[0] or abs(len(c) - len(tl)) > max(2, len(tl) // 3):
            continue
        score = difflib.SequenceMatcher(None, c, tl).ratio()
        if score >= MIN_SIMILARITY and score > best_score:
            best, best_score = t, score
    return best, best_score


def _window(parts: list[tuple[str, str, str]], n: int) -> str | None:
    """The tokens' letters run together, or None if they can't be one mis-split word."""
    window = parts[:n]
    if len(window) < n or not all(core.isalpha() for _, core, _ in window):
        return None  # digits are never touched: a dose or vital must survive exactly
    if any(suffix for _, _, suffix in window[:-1]) or any(prefix for prefix, _, _ in window[1:]):
        return None  # punctuation between the words: they are not one mis-split word
    if n > 1 and any(core.lower() in COMMON for _, core, _ in window):
        return None
    return "".join(core for _, core, _ in window)


def _best_at(parts: list[tuple[str, str, str]], i: int, targets: list[str]) -> tuple[str | None, float, int]:
    """Best (target, score, words used) for a match starting at token i; fewer words win ties."""
    best: tuple[str | None, float, int] = (None, 0.0, 0)
    for n in range(1, MAX_JOIN + 1):
        joined = _window(parts[i:], n)
        if joined is None:
            continue
        match, score = _best(joined, targets)
        if match is not None and score > best[1]:
            best = (match, score, n)
    return best


def apply(text: str, terms: list[str], drugs: bool = True) -> str:
    """Replace near-misses of vocabulary words (and, by default, common drug names) with their exact spelling."""
    targets = words_of(terms)
    if drugs:
        own = {t.lower() for t in targets}
        targets += [d for d in DRUGS if d not in own]  # the clinician's own spelling wins
    if not targets or not text:
        return text
    tokens = TOKEN.findall(text)
    parts = [_split(t) for t in tokens]
    out: list[str] = []
    i = 0
    while i < len(tokens):
        match, score, n = _best_at(parts, i, targets)
        # A join must not swallow a real word in front of the term: "and a torvastatin" is
        # "and" + atorvastatin, which shows up as a better match starting one word later.
        if match is not None and n > 1 and _best_at(parts, i + 1, targets)[1] > score:
            match = None
        if match is None:
            out.append(tokens[i])
            i += 1
            continue
        out.append(parts[i][0] + match + parts[i + n - 1][2])
        i += n
    return " ".join(out)


def new_words(before: str, after: str) -> list[str]:
    """Words a clinician typed while correcting a segment, to remember for next time."""
    old = {w.strip(EDGE_PUNCT).lower() for w in before.split()}
    found: list[str] = []
    for w in after.split():
        core = w.strip(EDGE_PUNCT)
        if (
            len(core) >= MIN_WORD
            and core.lower() not in old
            and core.lower() not in COMMON
            and not any(ch.isdigit() for ch in core)
            and core not in found
        ):
            found.append(core)
    return found
