"""SQLite layer: schema, connection, helpers."""
import os
import sqlite3
import json
import hashlib
import secrets
from datetime import datetime as _dt, timedelta, timezone


class datetime(_dt):
    @classmethod
    def utcnow(cls):
        return _dt.now(timezone.utc).replace(tzinfo=None)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def db_path():
    return os.environ.get("KB_DB", os.path.join(ROOT, "data", "kb.sqlite3"))


def now():
    return datetime.utcnow().replace(microsecond=0).isoformat()


def days_ago(n):
    return (datetime.utcnow() - timedelta(days=n)).replace(microsecond=0).isoformat()


def age_days(iso):
    try:
        return max(0, (datetime.utcnow() - _dt.fromisoformat(iso)).days)
    except Exception:
        return 0


def connect():
    p = db_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    c = sqlite3.connect(p, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c


SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, full_name TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('support_agent','manager','sme','admin')),
  pw_salt TEXT NOT NULL, pw_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS articles(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, category TEXT NOT NULL, body TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'published', version INTEGER NOT NULL DEFAULT 1,
  last_reviewed TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS article_versions(
  id INTEGER PRIMARY KEY, article_id INTEGER NOT NULL REFERENCES articles(id), version INTEGER NOT NULL,
  title TEXT NOT NULL, body TEXT NOT NULL, changed_by INTEGER, note TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tickets(
  id INTEGER PRIMARY KEY, subject TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', resolution TEXT NOT NULL DEFAULT '',
  created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS search_logs(
  id INTEGER PRIMARY KEY, query TEXT NOT NULL, results_count INTEGER NOT NULL, helpful INTEGER,
  user_id INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS drafts(
  id INTEGER PRIMARY KEY, article_id INTEGER NOT NULL REFERENCES articles(id), base_version INTEGER NOT NULL,
  proposed_title TEXT NOT NULL, proposed_body TEXT NOT NULL, rationale TEXT NOT NULL, evidence TEXT NOT NULL,
  priority REAL NOT NULL DEFAULT 0, generator TEXT NOT NULL DEFAULT 'rules',
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
  run_id INTEGER, created_at TEXT NOT NULL, reviewed_by INTEGER, review_comment TEXT, reviewed_at TEXT);
CREATE TABLE IF NOT EXISTS agent_runs(
  id INTEGER PRIMARY KEY, started_by INTEGER, params TEXT NOT NULL, steps TEXT NOT NULL,
  summary TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS activity_log(
  id INTEGER PRIMARY KEY, user_id INTEGER, actor TEXT NOT NULL, action TEXT NOT NULL,
  entity TEXT, entity_id INTEGER, detail TEXT, created_at TEXT NOT NULL);
"""


def init_db():
    c = connect()
    c.executescript(SCHEMA)
    c.commit()
    c.close()


def hash_pw(password, salt=None):
    salt = salt or secrets.token_hex(8)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 60000).hex()
    return salt, h


def log(conn, user, action, entity=None, entity_id=None, detail=""):
    conn.execute(
        "INSERT INTO activity_log(user_id,actor,action,entity,entity_id,detail,created_at) VALUES(?,?,?,?,?,?,?)",
        (user["id"] if user else None, user["username"] if user else "system", action, entity, entity_id, detail, now()))


def jloads(s, default=None):
    try:
        return json.loads(s)
    except Exception:
        return default
