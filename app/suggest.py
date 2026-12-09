# ruff: noqa: E501  (the vetted medicine table reads best one drug per line)
"""Suggested over-the-counter medicines for the symptoms in a report, with a "consult a doctor" disclaimer.

Safety design:
- The LLM only *chooses* from a vetted list of common, low-risk, non-prescription generic medicines.
  Every dose, maximum and warning printed on a report comes from the table below, never from the model.
- Deterministic rules then remove anything the patient is allergic to, already takes, or that clashes
  with a condition or medicine they mentioned.
- No suggestions at all for children, pregnancy or breastfeeding, or when warning signs were reported:
  the report says why and tells the patient to see a doctor.
- The clinician can edit or delete suggestions before the report is shared, or switch them off.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Protocol

from pydantic import ValidationError

from .schemas import ClinicalSummary, PatientDetails, SuggestedMedicine

log = logging.getLogger(__name__)

DISCLAIMER = (
    "These are common over-the-counter medicines that may relieve the symptoms described. They are AI "
    "suggestions, not a prescription. Consult a doctor or pharmacist before taking any medicine, especially if "
    "you are pregnant, breastfeeding, have other illnesses or take other medicines. Follow the pack label, and "
    "get medical help if symptoms get worse or do not improve in 2-3 days."
)
MAX_SUGGESTIONS = 4


@dataclass(frozen=True)
class OTCDrug:
    name: str
    form: str
    dose: str  # typical adult dose and daily maximum
    uses: str  # what it relieves (given to the model to choose from)
    avoid: str  # printed warning
    allergy_terms: tuple[str, ...] = ()  # allergies that rule it out
    exclude_terms: tuple[str, ...] = ()  # conditions / medicines in the history that rule it out
    already: tuple[str, ...] = field(default=())  # names that mean the patient already takes it


# Typical adult doses (age 18+), consistent with standard OTC labelling.
OTC: dict[str, OTCDrug] = {d.name: d for d in [
    OTCDrug("Paracetamol", "tablet 500 mg", "500-1000 mg every 4-6 hours if needed; no more than 4 g (8 x 500 mg) in 24 hours",
            "fever, headache, body ache, toothache, mild to moderate pain",
            "Liver disease or regular heavy alcohol use; do not take with other paracetamol-containing products",
            ("paracetamol", "acetaminophen", "crocin", "dolo", "calpol"), ("liver", "cirrhosis", "hepatitis"),
            ("paracetamol", "acetaminophen", "dolo", "crocin", "calpol")),
    OTCDrug("Ibuprofen", "tablet 200/400 mg", "200-400 mg every 6-8 hours with food; no more than 1200 mg in 24 hours",
            "pain with inflammation, muscle or joint pain, period pain, dental pain, fever",
            "Stomach ulcer or bleeding, kidney disease, heart failure, asthma made worse by painkillers, blood thinners, "
            "pregnancy",
            ("ibuprofen", "nsaid", "aspirin", "diclofenac", "naproxen", "brufen", "painkiller"),
            ("ulcer", "gastritis", "bleeding", "kidney", "renal", "heart failure", "asthma", "warfarin", "clopidogrel",
             "aspirin", "apixaban", "rivaroxaban", "dabigatran", "heparin", "ticagrelor", "prasugrel"),
            ("ibuprofen", "brufen", "combiflam")),
    OTCDrug("Cetirizine", "tablet 10 mg", "10 mg once a day", "sneezing, runny nose, itchy eyes, hay fever, hives, itching",
            "Can cause drowsiness: do not drive if affected; kidney disease (lower dose)", ("cetirizine", "levocetirizine"),
            (), ("cetirizine", "levocetirizine", "okacet", "cetzine")),
    OTCDrug("Loratadine", "tablet 10 mg", "10 mg once a day", "sneezing, runny nose, itchy eyes, hives (less drowsy)",
            "Liver disease (lower dose)", ("loratadine", "desloratadine"), ("liver",), ("loratadine",)),
    OTCDrug("Oral rehydration salts (ORS, WHO formula)", "sachet",
            "Dissolve 1 sachet in 1 litre of clean drinking water; sip 200-400 ml after each loose stool or vomit",
            "loose motions, diarrhoea, vomiting, dehydration, heat exhaustion",
            "Kidney failure or a fluid-restricted diet; see a doctor if there is blood in the stool or no urine for 8 hours",
            (), ("kidney failure", "dialysis"), ("ors", "electral")),
    OTCDrug("Antacid (aluminium hydroxide + magnesium hydroxide)", "suspension",
            "10-20 ml after meals and at bedtime when needed; no more than 4 doses a day",
            "acidity, heartburn, indigestion, sour burps",
            "Kidney disease; take 2 hours apart from other medicines", (), ("kidney", "renal"), ("gelusil", "digene")),
    OTCDrug("Simethicone", "chewable tablet 40-125 mg", "40-125 mg after meals and at bedtime when needed; no more than 500 mg a day",
            "gas, bloating, wind", "Persistent abdominal pain needs a doctor", (), (), ("simethicone",)),
    OTCDrug("Dextromethorphan", "syrup / tablet", "10-20 mg every 4 hours or 30 mg every 6-8 hours; no more than 120 mg in 24 hours",
            "dry, tickly cough (not a cough with phlegm)",
            "Cough with phlegm, asthma; do not combine with antidepressants (SSRIs/MAOIs); may cause drowsiness",
            ("dextromethorphan",),
            ("asthma", "copd", "fluoxetine", "sertraline", "escitalopram", "citalopram", "paroxetine", "venlafaxine",
             "duloxetine", "moclobemide", "selegiline", "linezolid"), ("dextromethorphan",)),
    OTCDrug("Saline nasal drops / spray (0.65% sodium chloride)", "nasal drops", "2-3 drops or sprays in each nostril as often as needed",
            "blocked or dry nose, cold, sinus congestion", "None common", (), (), ("saline",)),
    OTCDrug("Oxymetazoline nasal spray 0.05%", "nasal spray", "2-3 sprays in each nostril every 12 hours; use for 3 days at most",
            "blocked nose from a cold or sinusitis", "High blood pressure, heart disease, glaucoma; longer use causes rebound blockage",
            ("oxymetazoline", "xylometazoline"), ("hypertension", "high blood pressure", "heart disease", "glaucoma"),
            ("oxymetazoline", "otrivin", "nasivion")),
    OTCDrug("Loperamide", "capsule 2 mg", "4 mg at first, then 2 mg after each loose stool; no more than 8 mg in 24 hours, for up to 2 days",
            "loose motions in adults without fever or blood",
            "Do not use with fever, blood or mucus in the stool, or after antibiotics; see a doctor instead",
            ("loperamide",), ("blood in stool", "bloody", "dysentery", "colitis"), ("loperamide", "imodium")),
    OTCDrug("Psyllium husk (isabgol)", "powder", "1-2 teaspoons (5-10 g) in a glass of water once or twice a day; drink plenty of fluids",
            "constipation", "Difficulty swallowing or bowel blockage", ("psyllium", "isabgol"), ("obstruction",),
            ("isabgol", "psyllium")),
    OTCDrug("Clotrimazole 1% cream", "cream", "Apply thinly twice a day; continue for 2 weeks after the rash clears",
            "fungal skin infection, ringworm, athlete's foot, jock itch", "Broken or infected skin; see a doctor if no better in 2 weeks",
            ("clotrimazole", "azole"), (), ("clotrimazole", "candid")),
    OTCDrug("Calamine lotion", "lotion", "Apply to the itchy skin 2-3 times a day", "itching, insect bites, mild skin rash, heat rash",
            "Broken skin", (), (), ("calamine",)),
]}

SYSTEM_PROMPT = """You help a clinic suggest common over-the-counter medicines for the symptoms in a patient's note.
Choose at most {max_n} medicines, ONLY from this list, that directly relieve the patient's current symptoms:
{options}

Rules:
- Pick none if nothing fits, or if the problem needs a doctor's treatment rather than symptom relief.
- Never pick two medicines for the same purpose (for example two painkillers).
- "use" is one short plain-English phrase saying which of the patient's symptoms it is for.
Return JSON only: {{"medicines": [{{"name": "<exact name from the list>", "use": string}}]}}"""

PREGNANCY = re.compile(r"\b(pregnan\w*|breast-?feed\w*|lactat\w*|garbh\w*|expecting a baby)\b", re.I)


class Chooser(Protocol):
    def choose(self, note: str) -> list[dict]: ...


@dataclass
class Suggestions:
    medicines: list[SuggestedMedicine]
    note: str  # why there are none, or the disclaimer


def age_years(age: str) -> float | None:
    text = age.lower().strip()
    m = re.search(r"\d+(?:\.\d+)?", text)
    if not m:
        return None
    value = float(m.group())
    if "month" in text or re.search(r"\d\s*m\b", text):
        return value / 12
    if "week" in text or "day" in text:
        return 0.0
    return value


def _blob(summary: ClinicalSummary) -> str:
    meds = " ".join(f"{m.name} {m.dose} {m.frequency}" for m in [*summary.medications, *summary.prescribed_medications])
    return " ".join([summary.chief_complaint, summary.history_of_present_illness, *summary.past_medical_history,
                     meds, *summary.vitals_and_findings, *summary.physical_examination, summary.assessment]).lower()


def gate(summary: ClinicalSummary, patient: PatientDetails, transcript: str = "") -> str | None:
    """A reason no medicine may be suggested at all, or None."""
    if summary.red_flags or summary.reported_warning_signs:
        return ("Warning signs were reported, so no medicines are suggested. Please see a doctor urgently, or call "
                "112 in an emergency.")
    years = age_years(patient.age)
    if years is None:
        return "No medicines are suggested because the patient's age is not recorded. Please consult a doctor."
    if years < 18:
        return "Medicines and doses for children and teenagers must be chosen by a doctor, so none are suggested."
    if PREGNANCY.search(_blob(summary) + " " + transcript):
        return "Pregnancy or breastfeeding was mentioned, so no medicines are suggested. Please consult a doctor."
    return None


def allowed(drug: OTCDrug, summary: ClinicalSummary) -> bool:
    """Rule out allergies, clashing conditions or medicines, and medicines the patient already takes."""
    allergies = " ".join(summary.allergies).lower()
    history = _blob(summary)
    current = " ".join(m.name for m in [*summary.medications, *summary.prescribed_medications]).lower()
    if any(t in allergies for t in drug.allergy_terms):
        return False
    if any(re.search(rf"\b{re.escape(t)}", history) for t in drug.exclude_terms):
        return False
    return not any(t in current for t in drug.already)


def to_suggestion(drug: OTCDrug, use: str) -> SuggestedMedicine:
    return SuggestedMedicine(name=drug.name, dose=f"{drug.form}: {drug.dose}", use=use or drug.uses, avoid=drug.avoid)


def suggest(chooser: Chooser, summary: ClinicalSummary, patient: PatientDetails, transcript: str = "") -> Suggestions:
    reason = gate(summary, patient, transcript)
    if reason:
        return Suggestions([], reason)
    candidates = {name: d for name, d in OTC.items() if allowed(d, summary)}
    if not candidates:
        return Suggestions([], "No suitable over-the-counter medicine was found. Please consult a doctor.")
    note = "\n".join(
        f"{label}: {value}" for label, value in [
            ("Reason for visit", summary.chief_complaint), ("History", summary.history_of_present_illness),
            ("Allergies", ", ".join(summary.allergies) or "none mentioned"),
            ("Current medicines", ", ".join(m.name for m in summary.medications) or "none mentioned"),
            ("Conditions", ", ".join(summary.past_medical_history) or "none mentioned"),
        ]
    )
    try:
        picked = chooser.choose(note + "\n\nAllowed medicines:\n" + "\n".join(
            f"- {d.name}: {d.uses}" for d in candidates.values()))
    except Exception as exc:  # suggestions are optional; the report still works without them
        log.warning("Medicine suggestion failed: %s", exc)
        return Suggestions([], "Medicine suggestions are unavailable right now. Please consult a doctor.")
    out: list[SuggestedMedicine] = []
    for item in picked:
        drug = candidates.get(str(item.get("name", "")).strip())
        if drug is None or any(s.name == drug.name for s in out):
            continue  # not on the vetted list (or a repeat): never shown
        out.append(to_suggestion(drug, " ".join(str(item.get("use", "")).split())[:120]))
        if len(out) == MAX_SUGGESTIONS:
            break
    if not out:
        return Suggestions([], "No over-the-counter medicine fits these symptoms. Please consult a doctor.")
    return Suggestions(out, DISCLAIMER)


class GroqChooser:
    def __init__(self, api_key: str, model: str = "openai/gpt-oss-120b", client: object | None = None) -> None:
        if client is None:
            from groq import Groq

            client = Groq(api_key=api_key, timeout=30.0, max_retries=2)
        self.client = client
        self.model = model

    def choose(self, note: str) -> list[dict]:
        options = "\n".join(f"- {d.name}" for d in OTC.values())
        response = self.client.chat.completions.create(
            model=self.model,
            temperature=0,
            reasoning_effort="low",
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT.format(max_n=MAX_SUGGESTIONS, options=options)},
                {"role": "user", "content": note},
            ],
        )
        try:
            data = json.loads(response.choices[0].message.content or "{}")
        except (json.JSONDecodeError, ValidationError):
            return []
        meds = data.get("medicines", []) if isinstance(data, dict) else []
        return [m for m in meds if isinstance(m, dict)]
