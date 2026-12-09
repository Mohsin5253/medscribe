import re

from app.interview import MAX_FOLLOW_UPS, Turn, closing, first_name, line, next_reply, opening
from app.report import build_report, report_filename
from app.schemas import ClinicalSummary, ClinicProfile, PatientDetails, SessionOut

from .conftest import FakeInterviewer, build_client, sign_up, silence, tone


class Scripted:
    def __init__(self, turn):
        self.turn = turn

    def next_turn(self, conversation, language):
        return self.turn


# ---------------------------------------------------------------------- interview logic
def test_opening_asks_what_is_happening_and_greets_by_first_name():
    q = opening("en", "Mr. Mohsin Ismail Sidhpurwala")
    assert q.startswith("Hello Mohsin.") and "What is happening to you?" in q
    hi = line("opening", "hi", "Mohsin")
    assert "क्या परेशानी" in hi.speak  # the Hindi voice reads Devanagari
    assert "Aapko kya pareshani ho rahi hai?" in hi.text  # the screen shows English letters
    assert "What problem are you having?" in hi.english  # with the English meaning
    assert first_name("Dr. Asha Rao") == "Asha"


def test_follow_up_then_done():
    asked = Scripted(Turn(question="  How long   have you had the fever? "))
    r = next_reply(asked, "Assistant: q\nPatient: fever", 0, "en")
    assert r.question == "How long have you had the fever?" and not r.done and r.follow_ups == 1
    r = next_reply(Scripted(Turn(done=True)), "Assistant: q\nPatient: a", 2, "en", "Asha")
    assert r.done and r.question == closing("en", "Asha")


def test_urgent_symptoms_stop_the_interview_with_safety_advice():
    r = next_reply(Scripted(Turn(urgent=True, question="ignored")), "Patient: crushing chest pain", 1, "en")
    assert r.done and r.urgent and "urgent" in r.question and "112" in r.question


def test_interview_is_bounded_and_handles_silence():
    r = next_reply(Scripted(Turn(question="more?")), "Assistant: q\nPatient: a", MAX_FOLLOW_UPS, "en")
    assert r.done
    last = next_reply(Scripted(Turn(urgent=True)), "Patient: I cannot breathe", MAX_FOLLOW_UPS, "en")
    assert last.done and last.urgent
    r = next_reply(Scripted(Turn(question="more?")), "Assistant: q", 1, "hi", answered=False)
    assert not r.done and "phir se" in r.question and "फिर से" in r.speak and "again" in r.translation



def test_premature_close_fills_a_missing_report_topic_but_respects_patient_stop():
    conversation = "Assistant: When did this problem start?\nPatient: Four days ago and worse at night"
    covered = ["timing", "symptom_detail", "medications", "medical_history"]
    prematurely_done = Scripted(Turn(done=True, covered_topics=covered))
    reply = next_reply(prematurely_done, conversation, 3, "hi")
    assert not reply.done and reply.follow_ups == 4
    assert "एलर्जी" in reply.speak
    completed = Scripted(Turn(done=True, covered_topics=[*covered, "allergies"]))
    assert next_reply(completed, conversation, 4, "hi").done
    declined = Scripted(Turn(done=True, declined=True, covered_topics=[]))
    assert next_reply(declined, conversation, 1, "en").done


def test_hindi_follow_up_has_all_three_forms():
    turn = Turn(question_hi="आपको बुखार कब से है?", question_roman="Aapko bukhar kab se hai?",
                question_en="Since when have you had the fever?")
    r = next_reply(Scripted(turn), "Assistant: q\nPatient: a", 0, "hi")
    assert (r.speak, r.question, r.translation) == (turn.question_hi, turn.question_roman, turn.question_en)
    empty = next_reply(Scripted(Turn(question_roman="only roman")), "Assistant: q\nPatient: a", 0, "hi")
    assert empty.done  # no Devanagari to speak: wrap up rather than say something broken


# ---------------------------------------------------------------------- through the app
def interview(client, answers):
    """Run an interview like the browser: ask, let the patient answer, flush, ask again until done."""
    replies = []
    with client.websocket_connect("/ws/transcribe?mode=interview") as ws:
        sid = ws.receive_json()["session_id"]
        assert client.patch(f"/api/sessions/{sid}", json={"patient": {"name": "Mohsin Ismail Sidhpurwala",
                                                                      "age": "32", "sex": "male"}}).status_code == 200
        t = 0.0
        while True:
            reply = client.post(f"/api/sessions/{sid}/interview", json={"language": "en", "at": t}).json()
            replies.append(reply)
            if reply["done"]:
                break
            ws.send_bytes(answers.pop(0) if answers else silence(0.5))
            ws.send_json({"type": "flush"})
            while ws.receive_json()["type"] != "flushed":
                pass
            t += 3
        ws.send_json({"type": "stop"})
        while ws.receive_json()["type"] != "done":
            pass
    return sid, replies


def test_full_interview_flow(fakes, store):
    interviewer = FakeInterviewer()
    with build_client(fakes, store, interviewer=interviewer) as c:
        sign_up(c)
        sid, replies = interview(c, [tone(1.5), tone(1.5), tone(1.5)])
        assert [r["done"] for r in replies] == [False, False, False, True]
        assert "What is happening to you?" in replies[0]["question"] and "Hello Mohsin." in replies[0]["question"]
        assert replies[1]["question"] == "How long have you had it?"
        assert replies[3]["question"].startswith("Thank you Mohsin")

        session = c.get(f"/api/sessions/{sid}").json()
        assert session["kind"] == "interview" and session["patient"]["sex"] == "Male"
        speakers = [s["speaker"] for s in session["segments"]]
        assert speakers == ["assistant", "patient", "assistant", "patient", "assistant", "patient", "assistant"]
        # The interviewer saw the labelled conversation, including the patient's answer.
        assert "Patient: segment 1" in interviewer.conversations[0]

        _, summarizer = fakes
        summary = c.post(f"/api/sessions/{sid}/summary")
        assert summary.status_code == 200
        assert summary.json()["assessment"] == "Pending clinician assessment"
        assert summary.json()["prescribed_medications"] == [] and summary.json()["plan"] == []
        assert summarizer.last_transcript.startswith("[This is a patient interview")
        assert "Assistant: Hello Mohsin." in summarizer.last_transcript and "age 32, Male" in summarizer.last_transcript

        listed = c.get("/api/sessions").json()[0]
        assert listed["kind"] == "interview" and listed["patient_name"] == "Mohsin Ismail Sidhpurwala"
        assert listed["preview"].startswith("segment 1")  # the avatar's lines are not the preview


def test_unanswered_questions_wrap_up(fakes, store):
    with build_client(fakes, store) as c:
        sign_up(c)
        with c.websocket_connect("/ws/transcribe?mode=interview") as ws:
            sid = ws.receive_json()["session_id"]
            first = c.post(f"/api/sessions/{sid}/interview", json={}).json()
            again = c.post(f"/api/sessions/{sid}/interview", json={}).json()  # "I did not hear an answer"
            last = c.post(f"/api/sessions/{sid}/interview", json={}).json()
            assert not first["done"] and not again["done"] and "did not hear" in again["question"]
            assert last["done"]
            ws.send_json({"type": "stop"})
            assert ws.receive_json() == {"type": "done", "session_id": None}  # patient never spoke


def test_report_pdf_is_named_after_the_patient(fakes, store):
    with build_client(fakes, store) as c:
        sign_up(c)
        sid, _ = interview(c, [tone(1.5)])
        assert c.get(f"/api/sessions/{sid}/report.pdf").status_code == 400  # no summary yet
        c.post(f"/api/sessions/{sid}/summary")
        c.put("/api/account/profile", json={"clinic_name": "Sidhpurwala Family Clinic",
                                            "registration_number": "MMC 2018/04/1234"})
        r = c.get(f"/api/sessions/{sid}/report.pdf")
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
        assert r.content.startswith(b"%PDF")
        day = c.get(f"/api/sessions/{sid}").json()["created_at"][:10]
        assert f'filename="Mohsin_Ismail_Sidhpurwala_{day}.pdf"' in r.headers["content-disposition"]
        assert "report_download" in [e["action"] for e in c.get("/api/audit").json()]


def test_report_is_private(fakes, store):
    with build_client(fakes, store) as alice, build_client(fakes, store) as bob:
        sign_up(alice, email="alice@example.com")
        sign_up(bob, email="bob@example.com")
        sid, _ = interview(alice, [tone(1.5)])
        alice.post(f"/api/sessions/{sid}/summary")
        assert bob.get(f"/api/sessions/{sid}/report.pdf").status_code == 404
        assert bob.post(f"/api/sessions/{sid}/interview", json={}).status_code == 404
        assert bob.patch(f"/api/sessions/{sid}", json={"patient": {"name": "x"}}).status_code == 404


def test_clinic_profile_defaults_to_account_name(client):
    assert client.get("/api/account/profile").json()["doctor_name"] == "Dr. Test"
    body = {"clinic_name": "City Clinic", "qualifications": "MBBS", "registration_number": "DMC/123"}
    assert client.put("/api/account/profile", json=body).json()["clinic_name"] == "City Clinic"
    assert client.get("/api/account/profile").json()["registration_number"] == "DMC/123"


def test_patient_details_validation(client):
    sid, _ = __import__("tests.test_api", fromlist=["record"]).record(client, tone(1.0) + silence(1.0))
    assert client.patch(f"/api/sessions/{sid}", json={"patient": {"sex": "unknown"}}).status_code == 422
    r = client.patch(f"/api/sessions/{sid}", json={"patient": {"name": "  Asha   Rao ", "sex": "female"}})
    assert r.json()["patient"] == {"name": "Asha Rao", "age": "", "sex": "Female", "phone": ""}


def test_tts_falls_back_when_unavailable(client):
    assert client.post("/api/tts", json={"text": "नमस्ते", "language": "hi"}).status_code == 503  # browser voice


# ---------------------------------------------------------------------- PDF
def session(**kw):
    base = dict(id="abcdef1234567890", created_at="2026-11-23T08:39:31+00:00", segments=[],
                summary=ClinicalSummary(chief_complaint="Cough"))
    return SessionOut(**{**base, **kw})


def test_report_filename_is_safe():
    name = PatientDetails(name="José  O'Brien / Jr.")
    assert report_filename(session(patient=name)) == "Jose_O_Brien_Jr_2026-11-23.pdf"
    assert report_filename(session()) == "MedScribe_report_2026-11-23_abcdef12.pdf"
    assert report_filename(session(patient=PatientDetails(name="मोहसिन"))).startswith("MedScribe_report_")


def test_visit_time_in_clinic_timezone():
    from app.report import _visit_time

    assert _visit_time("2026-11-23T05:19:00+00:00", "Asia/Kolkata") == "23 Nov 2026, 10:49 IST"
    assert _visit_time("2026-11-23T05:19:00+00:00", "Not/AZone").endswith("05:19 UTC")



def test_intake_report_distinguishes_no_medicines_from_pending_clinical_work():
    from app.report import report_markdown

    patient = PatientDetails(name="Asha", date_of_birth="01/02/1981", occupation="Teacher", requested_by="City Clinic")
    note = ClinicalSummary(history_status={"medications": "none_reported", "investigations": "unknown"})
    draft = session(kind="interview", patient=patient, summary=note)
    report = report_markdown(draft, ClinicProfile(), "Dr. A")
    assert "01/02/1981" in report and "Teacher" in report and "City Clinic" in report
    assert "Patient reports taking no current medications" in report
    assert "Patient unsure of prior investigations" in report
    assert "Not measured during intake" in report and "Pending clinician assessment" in report
    assert "Pre-consultation patient intake for clinician review." in report


def test_report_contents():
    pdf = build_report(session(summary_reviewed=True, patient=PatientDetails(name="Asha Rao")),
                       ClinicProfile(clinic_name="City Clinic", registration_number="DMC/123"), "Dr. A")
    assert pdf.startswith(b"%PDF") and len(re.findall(rb"/Type /Page[^s]", pdf)) == 2
    empty = build_report(session(summary=None), ClinicProfile(), "Dr. A")  # no letterhead set: still renders
    assert empty.startswith(b"%PDF")
