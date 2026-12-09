import pytest

from app.schemas import ClinicalSummary, Medication, PatientDetails
from app.suggest import DISCLAIMER, OTC, age_years, suggest

from .conftest import FakeChooser, build_client, sign_up, silence, tone
from .test_api import record

ADULT = PatientDetails(name="A", age="32", sex="Male")


def note(**kw):
    base = dict(chief_complaint="Fever and headache for three days")
    return ClinicalSummary(**{**base, **kw})


def test_doses_come_from_the_vetted_table_not_the_model():
    chooser = FakeChooser([{"name": "Paracetamol", "use": "fever and headache", "dose": "5000 mg every hour"}])
    out = suggest(chooser, note(), ADULT)
    assert [m.name for m in out.medicines] == ["Paracetamol"]
    assert out.medicines[0].dose.endswith(OTC["Paracetamol"].dose) and "5000" not in out.medicines[0].dose
    assert out.medicines[0].use == "fever and headache" and out.note == DISCLAIMER


def test_medicines_outside_the_list_are_dropped():
    chooser = FakeChooser([{"name": "Amoxicillin", "use": "infection"}, {"name": "Tramadol", "use": "pain"},
                           {"name": "Cetirizine", "use": "sneezing"}, {"name": "Cetirizine", "use": "again"}])
    assert [m.name for m in suggest(chooser, note(), ADULT).medicines] == ["Cetirizine"]


@pytest.mark.parametrize(
    "summary, patient, reason",
    [
        (note(red_flags=["Chest pain"]), ADULT, "Warning signs"),
        (note(), PatientDetails(age="8"), "children"),
        (note(), PatientDetails(age="10 months"), "children"),
        (note(), PatientDetails(age=""), "age is not recorded"),
        (note(history_of_present_illness="She is 20 weeks pregnant"), PatientDetails(age="28"), "Pregnancy"),
    ],
)
def test_no_suggestions_when_unsafe(summary, patient, reason):
    chooser = FakeChooser()
    out = suggest(chooser, summary, patient)
    assert out.medicines == [] and reason in out.note
    assert chooser.notes == []  # the model is never even asked


def test_allergies_conditions_and_current_medicines_rule_drugs_out():
    picks = [{"name": "Paracetamol"}, {"name": "Ibuprofen"}, {"name": "Cetirizine"}]
    summary = note(allergies=["Allergic to ibuprofen (rash)"],
                   medications=[Medication(name="Cetirizine", dose="10 mg", frequency="daily")])
    chooser = FakeChooser(picks)
    assert [m.name for m in suggest(chooser, summary, ADULT).medicines] == ["Paracetamol"]
    assert "Ibuprofen" not in chooser.notes[0] and "Cetirizine:" not in chooser.notes[0]  # never offered

    on_warfarin = note(medications=[Medication(name="warfarin")])
    assert [m.name for m in suggest(FakeChooser(picks), on_warfarin, ADULT).medicines] == ["Paracetamol", "Cetirizine"]
    liver = note(past_medical_history=["Liver cirrhosis"])
    assert "Paracetamol" not in [m.name for m in suggest(FakeChooser(picks), liver, ADULT).medicines]


def test_failure_or_nothing_suitable_is_explained():
    class Broken:
        def choose(self, note):
            raise RuntimeError("down")

    assert "unavailable" in suggest(Broken(), note(), ADULT).note
    assert "consult a doctor" in suggest(FakeChooser([]), note(), ADULT).note


def test_age_parsing():
    assert age_years("32") == 32 and age_years("32 years") == 32
    assert age_years("8 months") == pytest.approx(0.667, abs=0.01) and age_years("3 weeks") == 0
    assert age_years("") is None


def test_summary_endpoint_adds_suggestions_and_can_be_switched_off(fakes, store):
    # The fake note already lists paracetamol as a current medicine, so it must not be suggested again.
    chooser = FakeChooser([{"name": "Paracetamol"}, {"name": "Cetirizine", "use": "sneezing"}])
    with build_client(fakes, store, chooser=chooser) as c:
        sign_up(c)
        sid, _ = record(c, tone(1.0) + silence(1.0))
        c.patch(f"/api/sessions/{sid}", json={"patient": {"name": "Asha Rao", "age": "40"}})
        s = c.post(f"/api/sessions/{sid}/summary").json()
        assert [m["name"] for m in s["suggested_medicines"]] == ["Cetirizine"] and s["suggestion_note"] == DISCLAIMER
        md = c.get(f"/api/sessions/{sid}/export.md").text
        assert "Suggested Medicines (AI suggestion, not a prescription)" in md and "Consult a doctor" in md
        assert c.get(f"/api/sessions/{sid}/report.pdf").status_code == 200

        c.put("/api/account/profile", json={"medicine_suggestions": False})
        s = c.post(f"/api/sessions/{sid}/summary").json()
        assert s["suggested_medicines"] == [] and s["suggestion_note"] == ""
