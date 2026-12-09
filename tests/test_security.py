import pytest
from starlette.websockets import WebSocketDisconnect

from app.security import COOKIE_NAME, RateLimiter, hash_password, verify_password

from .conftest import PASSWORD, build_client, sign_up, silence, tone
from .test_api import record


def login(client, email="doctor@example.com", password=PASSWORD):
    return client.post("/api/login", json={"email": email, "password": password})


def test_api_requires_sign_in(anon_client):
    c = anon_client
    assert c.get("/api/sessions").status_code == 401
    assert c.get("/api/sessions/abc/export.md").status_code == 401
    assert c.get("/api/me").status_code == 401
    assert c.get("/api/audit").status_code == 401
    assert c.get("/openapi.json").status_code == 401
    # The page, its assets and health stay public so the login screen can load.
    assert c.get("/").status_code == 200
    assert c.get("/static/app.js").status_code == 200
    assert c.get("/health").status_code == 200
    auth = c.get("/api/auth").json()
    assert auth["authenticated"] is False and auth["user"] is None and auth["signup_allowed"] is True


def test_signup_sets_httponly_cookie_and_signs_in(anon_client):
    c = anon_client
    r = sign_up(c, email="  Asha@Example.COM ")
    assert r.status_code == 201
    assert r.json()["email"] == "asha@example.com"
    set_cookie = r.headers["set-cookie"].lower()
    assert "httponly" in set_cookie and "samesite=strict" in set_cookie
    assert c.get("/api/me").json()["email"] == "asha@example.com"
    assert "password" not in r.text and "scrypt" not in r.text


def test_signup_validation(anon_client):
    c = anon_client
    assert sign_up(c, password="short").status_code == 422
    assert sign_up(c, email="not-an-email").status_code == 422
    assert sign_up(c).status_code == 201
    c.cookies.clear()
    assert sign_up(c, email="DOCTOR@example.com").status_code == 409  # emails are case-insensitive


def test_login_logout_cycle(anon_client):
    c = anon_client
    sign_up(c)
    c.post("/api/logout")
    assert c.get("/api/sessions").status_code == 401
    assert login(c, password="wrong password!").status_code == 401
    assert login(c, email="nobody@example.com").status_code == 401
    r = login(c, email="Doctor@Example.com")
    assert r.status_code == 200 and r.json()["name"] == "Dr. Test"
    assert c.get("/api/sessions").status_code == 200



def test_remembered_login_survives_reopening_the_account_database(fakes, tmp_path):
    from app.storage import Store

    db = str(tmp_path / "medscribe.db")
    with build_client(fakes, Store(db), session_hours=12, remembered_session_hours=720) as c:
        response = sign_up(c)
        assert "Max-Age=43200" in response.headers["set-cookie"]
        c.post("/api/logout")
        response = c.post("/api/login", json={
            "email": "doctor@example.com", "password": PASSWORD, "remember_me": True,
        })
        assert response.status_code == 200
        assert "Max-Age=2592000" in response.headers["set-cookie"]
        token = c.cookies.get(COOKIE_NAME)

    with build_client(fakes, Store(db)) as reopened:
        reopened.cookies.set(COOKIE_NAME, token)
        assert reopened.get("/api/me").json()["email"] == "doctor@example.com"
        assert reopened.post("/api/logout").status_code == 200
        reopened.cookies.set(COOKIE_NAME, token)
        assert reopened.get("/api/me").status_code == 401
        assert login(reopened).status_code == 200


def test_logout_revokes_the_token_server_side(anon_client):
    c = anon_client
    sign_up(c)
    token = c.cookies.get(COOKIE_NAME)
    c.post("/api/logout")
    c.cookies.set(COOKIE_NAME, token)  # replaying the old cookie must not work
    assert c.get("/api/sessions").status_code == 401


def test_forged_cookie_is_rejected(anon_client):
    anon_client.cookies.set(COOKIE_NAME, "deadbeef")
    assert anon_client.get("/api/sessions").status_code == 401


def test_users_cannot_see_each_others_sessions(fakes, store):
    with build_client(fakes, store) as alice, build_client(fakes, store) as bob:
        sign_up(alice, email="alice@example.com")
        sign_up(bob, email="bob@example.com")
        sid, _ = record(alice, tone(1.0) + silence(1.0))
        assert [s["id"] for s in alice.get("/api/sessions").json()] == [sid]
        assert bob.get("/api/sessions").json() == []
        assert bob.get(f"/api/sessions/{sid}").status_code == 404
        assert bob.get(f"/api/sessions/{sid}/export.md").status_code == 404
        assert bob.post(f"/api/sessions/{sid}/summary").status_code == 404
        assert bob.put(f"/api/sessions/{sid}/summary", json={"summary": {}}).status_code == 404
        assert bob.patch(f"/api/sessions/{sid}", json={"title": "x"}).status_code == 404
        assert bob.delete(f"/api/sessions/{sid}").status_code == 404
        assert alice.get(f"/api/sessions/{sid}").status_code == 200  # still there


def test_websocket_requires_sign_in(anon_client):
    with pytest.raises(WebSocketDisconnect) as exc:
        with anon_client.websocket_connect("/ws/transcribe") as ws:
            ws.receive_json()
    assert exc.value.code == 4401

    sign_up(anon_client)
    with anon_client.websocket_connect("/ws/transcribe") as ws:
        assert ws.receive_json()["type"] == "session"
        ws.send_json({"type": "stop"})
        assert ws.receive_json()["type"] == "done"


def test_one_recording_per_account(client):
    with client.websocket_connect("/ws/transcribe") as first:
        assert first.receive_json()["type"] == "session"
        with client.websocket_connect("/ws/transcribe") as second:
            msg = second.receive_json()
            assert msg["type"] == "error" and "another tab" in msg["message"]
        first.send_json({"type": "stop"})
        assert first.receive_json()["type"] == "done"
    with client.websocket_connect("/ws/transcribe") as again:  # the slot is released afterwards
        assert again.receive_json()["type"] == "session"


def test_repeated_failed_logins_are_throttled(anon_client):
    sign_up(anon_client)
    anon_client.post("/api/logout")
    for _ in range(10):
        assert login(anon_client, password="wrong password!").status_code == 401
    assert login(anon_client).status_code == 429


def test_cross_site_post_is_blocked(client):
    r = client.post("/api/logout", headers={"origin": "https://evil.example"})
    assert r.status_code == 403
    assert client.post("/api/logout", headers={"origin": "http://testserver"}).status_code == 200


def test_cross_site_websocket_is_rejected(client):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/transcribe", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_json()
    assert exc.value.code == 1008


def test_signup_can_be_closed(fakes, store):
    with build_client(fakes, store, allow_signup=False) as c:
        assert c.get("/api/auth").json()["signup_allowed"] is False
        assert sign_up(c).status_code == 403


def test_change_password_signs_out_other_devices(fakes, store):
    with build_client(fakes, store) as laptop, build_client(fakes, store) as phone:
        sign_up(laptop)
        login(phone)
        bad = {"current_password": "nope", "new_password": "a much better passphrase"}
        assert laptop.post("/api/account/password", json=bad).status_code == 403
        good = {"current_password": PASSWORD, "new_password": "a much better passphrase"}
        assert laptop.post("/api/account/password", json=good).status_code == 200
        assert laptop.get("/api/me").status_code == 200  # this device stays signed in
        assert phone.get("/api/me").status_code == 401  # the other one is signed out
        assert login(phone).status_code == 401
        assert login(phone, password="a much better passphrase").status_code == 200


def test_delete_account_erases_data(client, store):
    sid, _ = record(client, tone(1.0) + silence(1.0))
    uid = client.get("/api/me").json()["id"]
    r = client.request("DELETE", "/api/account", json={"password": "wrong"})
    assert r.status_code == 403
    assert client.request("DELETE", "/api/account", json={"password": PASSWORD}).status_code == 204
    assert store.get_user(uid) is None
    assert store.get_session(sid, uid) is None
    assert store.segment_count(sid) == 0
    assert client.get("/api/me").status_code == 401
    assert login(client).status_code == 401


def test_static_assets_are_revalidated(anon_client):
    # A deploy must reach returning visitors: scripts are revalidated each load (ETag keeps it cheap).
    r = anon_client.get("/static/model-avatar.js")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers.get("etag")


def test_security_headers(client):
    r = client.get("/")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "strict-transport-security" not in r.headers  # only when served over HTTPS
    assert client.get("/api/sessions").headers["cache-control"] == "no-store"
    assert "content-security-policy" not in client.get("/docs").headers  # Swagger UI needs its CDN


def test_hsts_when_secure(fakes, store):
    with build_client(fakes, store, cookie_secure=True) as c:
        assert "max-age" in c.get("/").headers["strict-transport-security"]


def test_password_hashing():
    stored = hash_password("s3cret passphrase")
    assert stored.startswith("scrypt$") and "s3cret" not in stored
    assert verify_password("s3cret passphrase", stored)
    assert not verify_password("s3cret passphrasE", stored)
    assert not verify_password("x", "garbage")
    assert hash_password("same") != hash_password("same")  # salted


def test_rate_limiter_window_expires():
    t = RateLimiter(max_events=2, window_s=0.0)
    t.hit("a")
    t.hit("a")
    assert not t.blocked("a")  # events older than the window are forgotten
    assert t._events == {}  # and their keys are dropped
