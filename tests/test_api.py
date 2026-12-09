from .conftest import silence, tone


def record(client, audio: bytes, chunk: int = 3200):
    """Stream audio over the WebSocket like the browser does; return all server messages."""
    messages = []
    with client.websocket_connect("/ws/transcribe") as ws:
        first = ws.receive_json()
        assert first["type"] == "session"
        for i in range(0, len(audio), chunk):
            ws.send_bytes(audio[i : i + chunk])
        ws.send_json({"type": "stop"})
        while True:
            msg = ws.receive_json()
            messages.append(msg)
            if msg["type"] == "done":
                break
    return first["session_id"], messages


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["llm_configured"] is True
    assert body["stt_ready"] is True and body["transcript_cleanup"] is True


def test_index_served(client):
    r = client.get("/")
    assert r.status_code == 200 and 'href="/app"' in r.text
    workspace = client.get("/app")
    assert workspace.status_code == 200 and 'id="loginForm"' in workspace.text


def test_websocket_streams_segments_in_order(client):
    audio = silence(0.5) + tone(1.0) + silence(1.0) + tone(1.0) + silence(1.0)
    sid, msgs = record(client, audio)
    segs = [m for m in msgs if m["type"] == "segment"]
    assert [s["text"] for s in segs] == ["segment 1", "segment 2"]  # as Whisper heard it, immediately
    assert segs[0]["end"] <= segs[1]["start"]
    updates = [m for m in msgs if m["type"] == "segment_update"]
    assert [(u["id"], u["text"]) for u in updates] == [(segs[0]["id"], "Segment 1."), (segs[1]["id"], "Segment 2.")]
    assert msgs[-1] == {"type": "done", "session_id": sid}


def test_previous_text_is_passed_as_context(client, fakes, cleaner):
    transcriber, _ = fakes
    record(client, tone(1.0) + silence(1.0) + tone(1.0) + silence(1.0))
    assert transcriber.contexts == ["", "Segment 1."]
    assert cleaner.calls == [("segment 1", ""), ("segment 2", "Segment 1.")]


def test_open_segment_is_flushed_on_stop(client):
    sid, msgs = record(client, tone(1.5))  # no trailing pause before stop
    assert [m["text"] for m in msgs if m["type"] == "segment"] == ["segment 1"]


def test_session_is_persisted_and_listed(client):
    sid, _ = record(client, tone(1.0) + silence(1.0))
    session = client.get(f"/api/sessions/{sid}").json()
    seg = session["segments"][0]
    assert seg["text"] == "Segment 1." and seg["raw_text"] == "segment 1"  # raw Whisper output is kept
    assert session["summary"] is None
    listed = client.get("/api/sessions").json()
    assert listed[0]["id"] == sid and listed[0]["preview"] == "Segment 1."


def test_summary_flow_and_export(client, fakes):
    _, summarizer = fakes
    sid, _ = record(client, tone(1.0) + silence(1.0))
    r = client.post(f"/api/sessions/{sid}/summary")
    assert r.status_code == 200
    assert r.json()["chief_complaint"] == "Headache for 3 days"
    assert summarizer.last_transcript == "Segment 1."
    assert client.get(f"/api/sessions/{sid}").json()["summary"]["plan"] == ["Hydration", "Review in 1 week"]
    assert client.get("/api/sessions").json()[0]["has_summary"] is True

    note = r.json()
    note["vital_signs"] = {"heart_rate": {"reading": "84 bpm", "flagged": "No"}}
    note["investigations"] = [{"name": "Chest radiograph", "result": "Pending",
                               "expected_date": "10/12/2026", "follow_up_owner": "Clinic nurse"}]
    saved = client.put(f"/api/sessions/{sid}/summary", json={"summary": note}).json()["summary"]
    assert saved["vital_signs"]["heart_rate"]["reading"] == "84 bpm"
    assert saved["investigations"][0]["follow_up_owner"] == "Clinic nurse"

    md = client.get(f"/api/sessions/{sid}/export.md")
    assert md.status_code == 200
    assert "attachment" in md.headers["content-disposition"]
    assert "Paracetamol — 500 mg, twice daily" in md.text
    assert "] Segment 1." in md.text
    assert "by Dr. Test" in md.text
    assert "### 1. Reason for Report" in md.text
    assert "### 8. Clinician Declaration and Signature" in md.text
    assert "| Heart Rate | 84 bpm | 60–100 bpm | No |" in md.text
    assert "Expected 10/12/2026 · Follow-up: Clinic nurse" in md.text


def test_silent_recording_is_discarded(client):
    sid, msgs = record(client, silence(1.0))
    assert msgs[-1] == {"type": "done", "session_id": None}
    assert client.get(f"/api/sessions/{sid}").status_code == 404
    assert client.get("/api/sessions").json() == []


def test_unknown_session_404(client):
    assert client.get("/api/sessions/nope").status_code == 404
    assert client.post("/api/sessions/nope/summary").status_code == 404
    assert client.delete("/api/sessions/nope").status_code == 404


def test_delete_session(client):
    sid, _ = record(client, tone(1.0) + silence(1.0))
    assert client.delete(f"/api/sessions/{sid}").status_code == 204
    assert client.get(f"/api/sessions/{sid}").status_code == 404


def test_odd_byte_chunk_reports_error_but_keeps_session(client):
    with client.websocket_connect("/ws/transcribe") as ws:
        ws.receive_json()
        ws.send_bytes(b"\x00\x01\x02")
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "stop"})
        assert ws.receive_json()["type"] == "done"


def test_summary_rejects_empty_transcript(client, store):
    sid = store.create_session(client.get("/api/me").json()["id"])  # empty sessions exist only while recording
    assert client.post(f"/api/sessions/{sid}/summary").status_code == 400


def test_clinician_can_edit_and_review_note(client):
    sid, _ = record(client, tone(1.0) + silence(1.0))
    client.post(f"/api/sessions/{sid}/summary")
    assert client.get(f"/api/sessions/{sid}").json()["summary_reviewed"] is False

    edited = client.get(f"/api/sessions/{sid}").json()["summary"]
    edited["assessment"] = "Tension-type headache"
    r = client.put(f"/api/sessions/{sid}/summary", json={"summary": edited, "reviewed": True})
    assert r.status_code == 200
    body = r.json()
    assert body["summary"]["assessment"] == "Tension-type headache" and body["summary_reviewed"] is True
    assert client.get("/api/sessions").json()[0]["summary_reviewed"] is True
    assert "reviewed by clinician" in client.get(f"/api/sessions/{sid}/export.md").text

    # Regenerating replaces the note with a fresh, unreviewed AI draft.
    client.post(f"/api/sessions/{sid}/summary")
    assert client.get(f"/api/sessions/{sid}").json()["summary_reviewed"] is False


def test_edit_note_validates_and_404s(client):
    assert client.put("/api/sessions/nope/summary", json={"summary": {}}).status_code == 404
    sid, _ = record(client, tone(1.0) + silence(1.0))
    bad = {"summary": {"medications": [{"dose": "5 mg"}]}}  # medication without a name
    assert client.put(f"/api/sessions/{sid}/summary", json=bad).status_code == 422


def test_rename_session(client):
    sid, _ = record(client, tone(1.0) + silence(1.0))
    r = client.patch(f"/api/sessions/{sid}", json={"title": "  J.D. — follow-up  "})
    assert r.status_code == 200 and r.json()["title"] == "J.D. — follow-up"
    assert client.get("/api/sessions").json()[0]["title"] == "J.D. — follow-up"
    assert client.get(f"/api/sessions/{sid}/export.md").text.startswith("# J.D. — follow-up")
    assert client.patch("/api/sessions/nope", json={"title": "x"}).status_code == 404
    assert client.patch(f"/api/sessions/{sid}", json={"title": "x" * 500}).status_code == 422


def test_security_headers(client):
    r = client.get("/")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/sessions").headers["cache-control"] == "no-store"
    assert "content-security-policy" not in client.get("/docs").headers  # Swagger UI needs its CDN


def test_cross_site_websocket_is_rejected(client):
    import pytest
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/transcribe", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_json()
    assert exc.value.code == 1008
    with client.websocket_connect("/ws/transcribe", headers={"origin": "http://testserver"}) as ws:
        assert ws.receive_json()["type"] == "session"


def test_summary_rate_limit(fakes, store):
    from .conftest import build_client, sign_up

    with build_client(fakes, store, summaries_per_hour=2) as c:
        sign_up(c)
        sid, _ = record(c, tone(1.0) + silence(1.0))
        assert [c.post(f"/api/sessions/{sid}/summary").status_code for _ in range(3)] == [200, 200, 429]


def test_daily_recording_quota(fakes, store):
    from .conftest import build_client, sign_up

    with build_client(fakes, store, daily_recording_minutes=0) as c:
        sign_up(c)
        with c.websocket_connect("/ws/transcribe") as ws:
            msg = ws.receive_json()
            assert msg["type"] == "error" and "Daily limit" in msg["message"]


def test_audit_log_records_access(client):
    sid, _ = record(client, tone(1.0) + silence(1.0))
    client.get(f"/api/sessions/{sid}")
    client.get(f"/api/sessions/{sid}/export.md")
    actions = [e["action"] for e in client.get("/api/audit").json()]
    assert actions[:4] == ["session_export", "session_view", "recording_end", "recording_start"]
    assert actions[-1] == "signup"


def test_oversized_body_rejected(client):
    r = client.post("/api/login", content=b"x" * (1024 * 1024 + 1), headers={"content-type": "application/json"})
    assert r.status_code == 413
