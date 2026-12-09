import sqlite3

from app.schemas import ClinicalSummary, TranscriptSegment
from app.storage import Store


def make_v1_db(path):
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE sessions (id TEXT PRIMARY KEY, created_at TEXT NOT NULL, summary_json TEXT);
        CREATE TABLE segments (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                               start REAL NOT NULL, end REAL NOT NULL, text TEXT NOT NULL);
        INSERT INTO sessions VALUES ('abc', '2026-01-01T00:00:00+00:00', NULL);
        INSERT INTO segments (session_id, start, end, text) VALUES ('abc', 0, 1, 'hello');
        """
    )
    conn.commit()
    conn.close()


def test_old_database_is_migrated_and_adopted_by_first_account(tmp_path):
    path = tmp_path / "old.db"
    make_v1_db(path)

    store = Store(str(path))
    owner = store.create_user("first@example.com", "First", "hash")
    session = store.get_session("abc", owner.id)  # pre-account sessions belong to the first account
    assert session.title == "" and session.summary_reviewed is False
    assert session.segments[0].text == "hello" and session.segments[0].raw_text == "hello"
    assert store.set_title("abc", owner.id, "Visit")
    store.save_summary("abc", owner.id, ClinicalSummary(chief_complaint="Cough"), reviewed=True)

    second = store.create_user("second@example.com", "", "hash")
    assert store.list_sessions(second.id) == []  # later accounts adopt nothing
    reopened = Store(str(path)).get_session("abc", owner.id)
    assert reopened.title == "Visit" and reopened.summary_reviewed is True


def test_segment_count_and_cascade_delete():
    store = Store(":memory:")
    user = store.create_user("a@example.com", "", "hash")
    sid = store.create_session(user.id)
    seg_id = store.add_segment(sid, TranscriptSegment(start=0, end=1, text="a", raw_text="a"))
    store.update_segment_text(seg_id, "A.")
    assert store.get_session(sid, user.id).segments[0].text == "A."
    assert store.segment_count(sid) == 1
    assert store.delete_session(sid, user.id)
    assert store.segment_count(sid) == 0


def test_deleting_a_user_erases_their_data():
    store = Store(":memory:")
    user = store.create_user("a@example.com", "", "hash")
    sid = store.create_session(user.id)
    store.add_segment(sid, TranscriptSegment(start=0, end=1, text="a"))
    store.create_auth_session("tokenhash", user.id, hours=1)
    store.audit(user.id, "login")
    store.delete_user(user.id)
    assert store.segment_count(sid) == 0
    assert store.user_for_token("tokenhash") is None
    assert store.audit_events(user.id)[0].action == "login"  # the audit trail is retained


def test_expired_sign_in_is_rejected():
    store = Store(":memory:")
    user = store.create_user("a@example.com", "", "hash")
    store.create_auth_session("old", user.id, hours=-1)
    store.create_auth_session("new", user.id, hours=1)
    assert store.user_for_token("old") is None
    assert store.user_for_token("new").id == user.id


def test_recorded_seconds_quota():
    from datetime import datetime, timedelta, timezone

    store = Store(":memory:")
    user = store.create_user("a@example.com", "", "hash")
    sid = store.create_session(user.id)
    store.add_segment(sid, TranscriptSegment(start=0, end=4.5, text="a"))
    store.add_segment(sid, TranscriptSegment(start=5, end=7, text="b"))
    since = datetime.now(timezone.utc) - timedelta(hours=1)
    assert store.recorded_seconds_since(user.id, since) == 6.5
    assert store.recorded_seconds_since("someone-else", since) == 0


def test_backup(tmp_path):
    store = Store(str(tmp_path / "live.db"))
    user = store.create_user("a@example.com", "", "hash")
    store.create_session(user.id)
    store.backup(str(tmp_path / "copy" / "backup.db"))
    assert len(Store(str(tmp_path / "copy" / "backup.db")).list_sessions(user.id)) == 1


def test_admin_cli_creates_and_resets(tmp_path, monkeypatch):
    from app import admin
    from app.config import get_settings
    from app.security import verify_password

    db = tmp_path / "admin.db"
    monkeypatch.setenv("DATABASE_PATH", str(db))
    get_settings.cache_clear()
    passwords = iter(["first passphrase", "first passphrase", "second passphrase", "second passphrase"])
    monkeypatch.setattr(admin.getpass, "getpass", lambda prompt="": next(passwords))
    try:
        assert admin.main(["create-user", "Admin@Clinic.com", "--name", "Admin"]) == 0
        assert admin.main(["create-user", "admin@clinic.com"]) == 1  # duplicate
        store = Store(str(db))
        user, stored = store.user_credentials("admin@clinic.com")
        assert verify_password("first passphrase", stored)
        store.create_auth_session("live", user.id, hours=1)
        assert admin.main(["reset-password", "admin@clinic.com"]) == 0
        assert verify_password("second passphrase", store.password_hash(user.id))
        assert store.user_for_token("live") is None  # signed out everywhere
        assert admin.main(["reset-password", "nobody@clinic.com"]) == 1
    finally:
        get_settings.cache_clear()
