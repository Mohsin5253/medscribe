"""Patient interview: the avatar asks "What is happening to you?", then a few focused follow-up questions.

The LLM only chooses the next question (or decides the interview is complete). It never diagnoses or
advises, with one exception: when the patient describes an emergency warning sign it flags the
interview as urgent, and the avatar tells the patient to get help now instead of continuing.
"""

from __future__ import annotations

import json
import logging
from typing import NamedTuple, Protocol

from pydantic import BaseModel, Field, ValidationError

log = logging.getLogger(__name__)

MAX_FOLLOW_UPS = 4

class Line(NamedTuple):
    speak: str  # what the voice says (Devanagari for Hindi, so the Hindi voice pronounces it properly)
    text: str  # what the screen shows (Hindi in English letters)
    english: str  # English meaning, shown under Hindi lines ("" for English)


# Fixed lines in both languages. {name} is the patient's first name.
LINES = {
    "opening": {
        "en": Line("Hello{name}. I am the MedScribe assistant. I will ask you a few questions for the doctor. "
                   "What is happening to you? Please tell me about your problem.", "", ""),
        "hi": Line("नमस्ते{name}। मैं मेडस्क्राइब की असिस्टेंट हूँ। मैं डॉक्टर के लिए आपसे कुछ सवाल पूछूँगी। "
                   "आपको क्या परेशानी हो रही है? अपनी समस्या के बारे में बताइए।",
                   "Namaste{name}. Main MedScribe ki assistant hoon. Main doctor ke liye aapse kuch sawaal "
                   "poochhoongi. Aapko kya pareshani ho rahi hai? Apni samasya ke baare mein bataiye.",
                   "Hello{name}. I am the MedScribe assistant. I will ask you a few questions for the doctor. "
                   "What problem are you having? Please tell me about it."),
    },
    "closing": {
        "en": Line("Thank you{name}. I have noted everything. The doctor will review your report shortly.", "", ""),
        "hi": Line("धन्यवाद{name}। मैंने सब कुछ लिख लिया है। डॉक्टर जल्द ही आपकी रिपोर्ट देखेंगे।",
                   "Dhanyavaad{name}. Maine sab kuch likh liya hai. Doctor jald hi aapki report dekhenge.",
                   "Thank you{name}. I have noted everything. The doctor will review your report shortly."),
    },
    "urgent": {
        "en": Line("What you are describing may need urgent care. Please tell the clinic staff right now, "
                   "or call 112 for an ambulance if you feel very unwell.", "", ""),
        "hi": Line("आप जो बता रहे हैं उसके लिए तुरंत इलाज की ज़रूरत हो सकती है। अभी तुरंत क्लिनिक स्टाफ़ को बताइए, "
                   "या बहुत तबीयत ख़राब लगे तो एम्बुलेंस के लिए 112 पर कॉल कीजिए।",
                   "Aap jo bata rahe hain uske liye turant ilaaj ki zaroorat ho sakti hai. Abhi turant clinic staff "
                   "ko bataiye, ya bahut tabiyat kharaab lage to ambulance ke liye 112 par call kijiye.",
                   "What you are describing may need urgent care. Please tell the clinic staff right now, or call "
                   "112 for an ambulance if you feel very unwell."),
    },
    "no_answer": {
        "en": Line("I did not hear an answer. Could you please tell me again?", "", ""),
        "hi": Line("मुझे जवाब सुनाई नहीं दिया। क्या आप फिर से बता सकते हैं?",
                   "Mujhe jawaab sunai nahin diya. Kya aap phir se bata sakte hain?",
                   "I did not hear an answer. Could you please tell me again?"),
    },
}


def line(kind: str, language: str, name: str = "", spoken_name: str = "") -> Line:
    """A fixed line. ``spoken_name`` is the name in Devanagari for the Hindi voice: a Latin-letter name
    inside a Hindi sentence gets mispronounced ("Mohsin" -> "Mosan"), while the screen keeps the typed one."""
    template = LINES[kind].get(language, LINES[kind]["en"])
    fill = f" {first_name(name)}" if name else ""
    voice_fill = f" {spoken_name}" if spoken_name else fill
    speak = template.speak.format(name=voice_fill)
    return Line(speak, template.text.format(name=fill) or template.speak.format(name=fill),
                template.english.format(name=fill))


SYSTEM_PROMPT = """You are a polite female clinic intake assistant talking to a patient before they see the doctor.
You are a woman: in Hindi always use feminine forms for yourself ("मैं पूछूँगी", "मैं समझ गई", "मैं बता सकती हूँ").
Address the patient respectfully with "आप"; if the patient's sex is given, use matching forms for them.
You have the conversation so far. Decide the single best next question, or end the interview.

Aim to learn, if the patient has not already said it: how long the problem has lasted and how it started;
how severe it is and what makes it better or worse; related symptoms; current medicines; allergies; and
relevant medical conditions. Ask about what is still missing and most important for THIS complaint.

Rules:
- One short, simple question at a time (under 20 words), in plain everyday language. No medical jargon.
- Never diagnose, reassure about a cause, or give medical advice.
- Do not repeat a question that was already answered.
- Stop ("done": true) when the essentials are covered or the patient has nothing more to add.
- "urgent": true ONLY if the patient describes an emergency warning sign: chest pain or pressure, severe
  difficulty breathing, signs of stroke (face drooping, weak arm, slurred speech), fainting, heavy bleeding,
  severe allergic reaction, thoughts of self-harm, or a very high fever in a baby.
{format}"""

FORMATS = {
    "en": 'Write the question in simple English.\n\nReturn JSON only: '
          '{"question": string, "done": boolean, "urgent": boolean}',
    "hi": 'The patient speaks Hindi. Write the question three ways: "question_hi" in simple, natural spoken Hindi '
          'in Devanagari script, as a friendly Indian nurse would talk (everyday words like "bukhar", "dawai", '
          '"pet"; no formal or Sanskritised words like "kripya", "lakshan", "upchaar"); "question_roman": the '
          'same Hindi words in English letters, spelled the common Hinglish way (e.g. "Aapko bukhar kab se hai?"); '
          '"question_en": its English meaning.\n\nReturn JSON only: {"question_hi": string, "question_roman": '
          'string, "question_en": string, "done": boolean, "urgent": boolean}',
}


class Turn(BaseModel):
    question: str = ""  # English interviews
    question_hi: str = ""  # Hindi interviews: Devanagari, Roman script and English
    question_roman: str = ""
    question_en: str = ""
    done: bool = False
    urgent: bool = False

    def as_line(self, language: str) -> Line | None:
        if language == "hi":
            hi = " ".join(self.question_hi.split())
            roman = " ".join(self.question_roman.split())
            if not hi:
                return None
            return Line(hi[:300], (roman or hi)[:300], " ".join(self.question_en.split())[:300])
        q = " ".join((self.question or self.question_en).split())[:300]
        return Line(q, q, "") if q else None


class InterviewReply(BaseModel):
    question: str  # shown on screen (Hindi in English letters for Hindi interviews)
    speak: str = ""  # spoken by the avatar's voice
    translation: str = ""  # English meaning of a Hindi line
    done: bool = False
    urgent: bool = False
    follow_ups: int = 0

    @classmethod
    def of(cls, ln: Line, **kw) -> InterviewReply:
        return cls(question=ln.text, speak=ln.speak, translation=ln.english, **kw)


class Interviewer(Protocol):
    def next_turn(self, conversation: str, language: str) -> Turn: ...


def opening(language: str, name: str = "") -> str:
    return line("opening", language, name).text


def closing(language: str, name: str = "") -> str:
    return line("closing", language, name).text


def first_name(name: str) -> str:
    parts = [p for p in name.split() if p.lower().rstrip(".") not in {"mr", "mrs", "ms", "dr", "shri", "smt"}]
    return parts[0] if parts else name


class GroqInterviewer:
    def __init__(self, api_key: str, model: str = "openai/gpt-oss-120b", client: object | None = None) -> None:
        if client is None:
            from groq import Groq

            client = Groq(api_key=api_key, timeout=20.0, max_retries=2)
        self.client = client
        self.model = model

    def next_turn(self, conversation: str, language: str) -> Turn:
        prompt = SYSTEM_PROMPT.replace("{format}", FORMATS.get(language, FORMATS["en"]))
        for attempt in range(2):
            response = self.client.chat.completions.create(
                model=self.model,
                temperature=0.2,
                reasoning_effort="low",
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": f"Conversation so far:\n{conversation[-6000:]}"},
                ],
            )
            try:
                return Turn.model_validate(json.loads(response.choices[0].message.content or "{}"))
            except (json.JSONDecodeError, ValidationError) as exc:
                log.warning("Interview turn %d unparsable: %s", attempt + 1, exc)
        return Turn(done=True)


def next_reply(interviewer: Interviewer, conversation: str, follow_ups_asked: int, language: str,
               patient_name: str = "", answered: bool = True, spoken_name: str = "") -> InterviewReply:
    """What the avatar says next, given the conversation (Assistant:/Patient: lines)."""
    if not conversation.strip():
        return InterviewReply.of(line("opening", language, patient_name, spoken_name))
    if not answered:  # the patient said nothing after the last question
        return InterviewReply.of(line("no_answer", language), follow_ups=follow_ups_asked)
    if follow_ups_asked >= MAX_FOLLOW_UPS:
        return InterviewReply.of(line("closing", language, patient_name, spoken_name), done=True,
                                 follow_ups=follow_ups_asked)
    turn = interviewer.next_turn(conversation, language)
    if turn.urgent:
        return InterviewReply.of(line("urgent", language), done=True, urgent=True, follow_ups=follow_ups_asked)
    ln = None if turn.done else turn.as_line(language)
    if ln is None:
        return InterviewReply.of(line("closing", language, patient_name, spoken_name), done=True,
                                 follow_ups=follow_ups_asked)
    return InterviewReply.of(ln, follow_ups=follow_ups_asked + 1)


class InterviewRequest(BaseModel):
    language: str = Field(default="en", pattern="^(en|hi)$")
    at: float = Field(default=0.0, ge=0, le=24 * 3600)  # recording time the question is asked at, seconds
