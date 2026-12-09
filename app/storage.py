"""SQLite persistence: user accounts, sign-in sessions, consultations, transcript segments, notes, audit log.

Every consultation belongs to one user, and every read or write of one takes the user's id, so one
clinician can never see another's patients (another user's session simply does not exist: 404).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .schemas import (
    AuditEvent,
    ClinicalSummary,
    ClinicProfile,
    PatientDetails,
    SessionListItem,
    SessionOut,
    TranscriptSegment,
    User,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    vocabulary TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    summary_json TEXT,
    title TEXT NOT NULL DEFAULT '',
    summary_reviewed INTEGER NOT NULL DEFAULT 0,
    user_id TEXT REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    start REAL NOT NULL,
    end REAL NOT NULL,
    text TEXT NOT NULL,
    raw_text TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    user_id TEXT,
    action TEXT NOT NULL,
    session_id TEXT,
    ip TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_segments_session ON segments(session_id, start);
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_log(user_id, id);
CREATE INDEX IF NOT EXISTS idx_auth_user ON auth_sessions(user_id);
"""

# Columns added after the first release; databases created earlier are migrated on open.
MIGRATIONS = {
    ("sessions", "title"): "ALTER TABLE sessions ADD COLUMN title TEXT NOT NULL DEFAULT ''",
    ("sessions", "summary_reviewed"): "ALTER TABLE sessions ADD COLUMN summary_reviewed INTEGER NOT NULL DEFAULT 0",
    ("sessions", "user_id"): "ALTER TABLE sessions ADD COLUMN user_id TEXT REFERENCES users(id) ON DELETE CASCADE",
    ("segments", "raw_text"): "ALTER TABLE segments ADD COLUMN raw_text TEXT NOT NULL DEFAULT ''",
    ("segments", "edited"): "ALTER TABLE segments ADD COLUMN edited INTEGER NOT NULL DEFAULT 0",
    ("users", "vocabulary"): "ALTER TABLE users ADD COLUMN vocabulary TEXT NOT NULL DEFAULT '[]'",
    ("users", "profile"): "ALTER TABLE users ADD COLUMN profile TEXT NOT NULL DEFAULT '{}'",
    ("sessions", "patient"): "ALTER TABLE sessions ADD COLUMN patient TEXT NOT NULL DEFAULT '{}'",
    ("sessions", "follow_up_of"): (
        "ALTER TABLE sessions ADD COLUMN follow_up_of TEXT REFERENCES sessions(id) ON DELETE SET NULL"
    ),
    ("sessions", "kind"): "ALTER TABLE sessions ADD COLUMN kind TEXT NOT NULL DEFAULT 'consultation'",
    ("segments", "speaker"): "ALTER TABLE segments ADD COLUMN speaker TEXT NOT NULL DEFAULT ''",
    ("segments", "translation"): "ALTER TABLE segments ADD COLUMN translation TEXT NOT NULL DEFAULT ''",
    ("segments", "dictated_at"): "ALTER TABLE segments ADD COLUMN dictated_at TEXT",
}
POST_MIGRATION = "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id, created_at)"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")  # safe concurrent reads, crash-resilient writes
            self._conn.execute("PRAGMA busy_timeout = 5000")
        self._conn.executescript(SCHEMA)
        columns: dict[str, set[str]] = {}
        for (table, column), ddl in MIGRATIONS.items():
            if table not in columns:
                columns[table] = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
            if column not in columns[table]:
                self._conn.execute(ddl)
        self._conn.execute(POST_MIGRATION)
        self._conn.commit()
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ users
    @staticmethod
    def _user(row: sqlite3.Row) -> User:
        return User(id=row["id"], email=row["email"], name=row["name"], created_at=row["created_at"])

    def create_user(self, email: str, name: str, password_hash: str) -> User | None:
        """Create an account; None if the email is taken. The first account adopts pre-account sessions."""
        uid = uuid.uuid4().hex
        try:
            with self._lock, self._conn:
                first = self._conn.execute("SELECT count(*) FROM users").fetchone()[0] == 0
                self._conn.execute(
                    "INSERT INTO users (id, email, name, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                    (uid, email.strip().lower(), name.strip(), password_hash, now_iso()),
                )
                if first:  # sessions recorded before accounts existed belong to whoever set the app up
                    self._conn.execute("UPDATE sessions SET user_id = ? WHERE user_id IS NULL", (uid,))
        except sqlite3.IntegrityError:
            return None
        return self.get_user(uid)

    def get_user(self, user_id: str) -> User | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return self._user(row) if row else None

    def user_credentials(self, email: str) -> tuple[User, str] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
        return (self._user(row), row["password_hash"]) if row else None

    def password_hash(self, user_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
        return row["password_hash"] if row else None

    def set_password(self, user_id: str, password_hash: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))

    def get_vocabulary(self, user_id: str) -> list[str]:
        with self._lock:
            row = self._conn.execute("SELECT vocabulary FROM users WHERE id = ?", (user_id,)).fetchone()
        return json.loads(row["vocabulary"]) if row else []

    def set_vocabulary(self, user_id: str, terms: list[str]) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE users SET vocabulary = ? WHERE id = ?", (json.dumps(terms, ensure_ascii=False), user_id)
            )

    def get_profile(self, user_id: str) -> ClinicProfile:
        with self._lock:
            row = self._conn.execute("SELECT profile FROM users WHERE id = ?", (user_id,)).fetchone()
        return ClinicProfile.model_validate(json.loads(row["profile"] or "{}")) if row else ClinicProfile()

    def set_profile(self, user_id: str, profile: ClinicProfile) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE users SET profile = ? WHERE id = ?", (profile.model_dump_json(), user_id))

    def delete_user(self, user_id: str) -> None:
        """Erase the account and, by cascade, every session, segment, note and sign-in it owns."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM users WHERE id = ?", (user_id,))

    # ------------------------------------------------------------------ sign-in sessions
    def create_auth_session(self, token_hash: str, user_id: str, hours: int) -> None:
        now = datetime.now(timezone.utc)
        expires = (now + timedelta(hours=hours)).isoformat(timespec="seconds")
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (now_iso(),))
            self._conn.execute(
                "INSERT INTO auth_sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token_hash, user_id, now_iso(), expires),
            )

    def user_for_token(self, token_hash: str) -> User | None:
        with self._lock:
            row = self._conn.execute(
                """SELECT u.* FROM auth_sessions a JOIN users u ON u.id = a.user_id
                   WHERE a.token_hash = ? AND a.expires_at > ?""",
                (token_hash, now_iso()),
            ).fetchone()
        return self._user(row) if row else None

    def delete_auth_session(self, token_hash: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,))

    def delete_other_auth_sessions(self, user_id: str, keep_token_hash: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "DELETE FROM auth_sessions WHERE user_id = ? AND token_hash != ?", (user_id, keep_token_hash)
            )

    # ------------------------------------------------------------------ audit log
    def audit(self, user_id: str | None, action: str, session_id: str | None = None, ip: str = "",
              detail: str = "") -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO audit_log (at, user_id, action, session_id, ip, detail) VALUES (?, ?, ?, ?, ?, ?)",
                (now_iso(), user_id, action, session_id, ip, detail[:500]),
            )

    def audit_events(self, user_id: str, limit: int = 200) -> list[AuditEvent]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT at, action, session_id, ip, detail FROM audit_log WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [AuditEvent(**dict(r)) for r in rows]

    # ------------------------------------------------------------------ consultations
    def create_session(self, user_id: str | None = None, kind: str = "consultation",
                       patient: PatientDetails | None = None, follow_up_of: str | None = None) -> str:
        sid = uuid.uuid4().hex[:16]
        patient = patient or PatientDetails()
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO sessions (id, created_at, user_id, kind, patient, title, follow_up_of) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (sid, now_iso(), user_id, kind, patient.model_dump_json(), patient.name, follow_up_of),
            )
        return sid

    def set_patient(self, session_id: str, user_id: str | None, patient: PatientDetails) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE sessions SET patient = ? WHERE id = ? AND user_id IS ?",
                (patient.model_dump_json(), session_id, user_id),
            )
        return cur.rowcount > 0

    def add_segment(self, session_id: str, seg: TranscriptSegment) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute(
                """INSERT INTO segments (session_id, start, end, text, raw_text, speaker, translation, dictated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (session_id, seg.start, seg.end, seg.text, seg.raw_text or seg.text, seg.speaker, seg.translation,
                 now_iso() if seg.speaker == "clinician" else None),
            )
            if seg.speaker == "clinician":
                self._conn.execute("UPDATE sessions SET summary_reviewed = 0 WHERE id = ?", (session_id,))
        return int(cur.lastrowid)

    def update_segment_text(self, segment_id: int, text: str, expected: str | None = None) -> bool:
        """Set a segment's polished text; with ``expected``, only if nobody edited it in the meantime."""
        with self._lock, self._conn:
            if expected is None:
                cur = self._conn.execute("UPDATE segments SET text = ? WHERE id = ?", (text, segment_id))
            else:
                cur = self._conn.execute(
                    "UPDATE segments SET text = ? WHERE id = ? AND text = ? AND edited = 0",
                    (text, segment_id, expected),
                )
        return cur.rowcount > 0

    def edit_segment(self, session_id: str, user_id: str | None, segment_id: int, text: str) -> str | None:
        """A clinician's correction of one segment. Returns the previous text, or None if not theirs."""
        with self._lock, self._conn:
            row = self._conn.execute(
                """SELECT g.text FROM segments g JOIN sessions s ON s.id = g.session_id
                   WHERE g.id = ? AND g.session_id = ? AND s.user_id IS ?""",
                (segment_id, session_id, user_id),
            ).fetchone()
            if row is None:
                return None
            self._conn.execute("UPDATE segments SET text = ?, edited = 1 WHERE id = ?", (text, segment_id))
        return row["text"]

    def save_summary(self, session_id: str, user_id: str | None, summary: ClinicalSummary,
                     reviewed: bool = False) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE sessions SET summary_json = ?, summary_reviewed = ? WHERE id = ? AND user_id IS ?",
                (summary.model_dump_json(), int(reviewed), session_id, user_id),
            )
        return cur.rowcount > 0

    def set_title(self, session_id: str, user_id: str | None, title: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE sessions SET title = ? WHERE id = ? AND user_id IS ?", (title.strip(), session_id, user_id)
            )
        return cur.rowcount > 0

    def segment_count(self, session_id: str, speaker: str | None = None) -> int:
        """Segments in a session; ``speaker="patient"`` etc. counts only that speaker's."""
        with self._lock:
            if speaker is None:
                q, args = "SELECT count(*) FROM segments WHERE session_id = ?", (session_id,)
            else:
                q, args = "SELECT count(*) FROM segments WHERE session_id = ? AND speaker = ?", (session_id, speaker)
            return self._conn.execute(q, args).fetchone()[0]

    def get_session(self, session_id: str, user_id: str | None) -> SessionOut | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE id = ? AND user_id IS ?", (session_id, user_id)
            ).fetchone()
            if row is None:
                return None
            segs = self._conn.execute(
                # Insertion order is chronological (one worker saves segments in order, and interview
                # questions are saved when asked), and unlike timestamps it never puts an answer before
                # its question.
                """SELECT id, start, end, text, raw_text, edited, speaker, translation FROM segments
                   WHERE session_id = ? ORDER BY id""",
                (session_id,),
            ).fetchall()
        summary = ClinicalSummary.model_validate(json.loads(row["summary_json"])) if row["summary_json"] else None
        return SessionOut(
            id=row["id"],
            created_at=row["created_at"],
            title=row["title"],
            segments=[
                TranscriptSegment(id=s["id"], start=s["start"], end=s["end"], text=s["text"],
                                  raw_text=s["raw_text"] or s["text"], edited=bool(s["edited"]),
                                  speaker=s["speaker"], translation=s["translation"])
                for s in segs
            ],
            summary=summary,
            summary_reviewed=bool(row["summary_reviewed"]),
            kind=row["kind"],
            follow_up_of=row["follow_up_of"],
            patient=PatientDetails.model_validate(json.loads(row["patient"] or "{}")),
        )

    def list_sessions(self, user_id: str | None, limit: int = 500) -> list[SessionListItem]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT s.id, s.created_at, s.title, s.summary_reviewed, s.kind, s.patient,
                       s.summary_json IS NOT NULL AS has_summary,
                       (SELECT group_concat(text, ' ') FROM
                           (SELECT text FROM segments WHERE session_id = s.id AND speaker != 'assistant'
                            ORDER BY id LIMIT 3)) AS preview
                FROM sessions s WHERE s.user_id IS ? ORDER BY s.created_at DESC, s.rowid DESC LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        return [
            SessionListItem(
                id=r["id"],
                created_at=r["created_at"],
                title=r["title"],
                preview=(r["preview"] or "")[:120],
                has_summary=bool(r["has_summary"]),
                summary_reviewed=bool(r["summary_reviewed"]),
                kind=r["kind"],
                patient_name=json.loads(r["patient"] or "{}").get("name", ""),
            )
            for r in rows
        ]

    def delete_session(self, session_id: str, user_id: str | None) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM sessions WHERE id = ? AND user_id IS ?", (session_id, user_id))
        return cur.rowcount > 0

    def recorded_seconds_since(self, user_id: str | None, since: datetime) -> float:
        """Speech recorded by a user since a time; used for the daily speech-to-text quota."""
        with self._lock:
            row = self._conn.execute(
                """SELECT coalesce(sum(g.end - g.start), 0) FROM segments g JOIN sessions s ON s.id = g.session_id
                   WHERE s.user_id IS ? AND coalesce(g.dictated_at, s.created_at) >= ? AND g.speaker != 'assistant'""",
                (user_id, since.isoformat(timespec="seconds")),
            ).fetchone()
        return float(row[0])

    def backup(self, target: str) -> None:
        """Consistent online copy of the database (safe while the app is serving requests)."""
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        dest = sqlite3.connect(target)
        try:
            with self._lock:
                self._conn.backup(dest)
        finally:
            dest.close()
