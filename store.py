"""SQLite proposal store. The proposal key is a fingerprint of (kind, target, changes),
so a re-run inserts nothing new for anything already proposed or decided."""
import json
import sqlite3
from datetime import datetime, timezone

from config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    key          TEXT PRIMARY KEY,
    kind         TEXT NOT NULL,
    title        TEXT NOT NULL,
    priority     TEXT NOT NULL,
    confidence   INTEGER,
    body         TEXT NOT NULL,          -- full proposal JSON (account, location, changes, evidence)
    status       TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected | failed
    reviewer_note TEXT DEFAULT '',
    result       TEXT DEFAULT '',        -- API responses once applied
    first_seen   TEXT NOT NULL,
    last_seen    TEXT NOT NULL,
    decided_at   TEXT
);
CREATE TABLE IF NOT EXISTS account_presence (
    account_id     TEXT PRIMARY KEY,
    ever_matched   INTEGER NOT NULL DEFAULT 0,   -- seen on the website in some earlier run
    missing_streak INTEGER NOT NULL DEFAULT 0    -- consecutive runs missing since then
);
CREATE TABLE IF NOT EXISTS runs (
    run_at         TEXT NOT NULL,
    location_count INTEGER NOT NULL,
    new_proposals  INTEGER NOT NULL
);
"""

MISSING_RUNS_REQUIRED = 3


def update_missing_streaks(bellhaven_account_ids, matched_ids):
    """Grace period for 'no longer on the website'. An account that was on the website in an
    earlier run must be missing for MISSING_RUNS_REQUIRED runs in a row before it is flagged,
    so one bad scrape can't flag it. An account never seen on the website since tracking began
    is flagged straight away (nothing to wait for). Returns a function account_id -> confirmed."""
    conn = connect()
    confirmed = set()
    with conn:
        for acct_id in bellhaven_account_ids:
            row = conn.execute("SELECT ever_matched, missing_streak FROM account_presence WHERE account_id = ?",
                               (acct_id,)).fetchone()
            ever, streak = (row["ever_matched"], row["missing_streak"]) if row else (0, 0)
            if acct_id in matched_ids:
                ever, streak = 1, 0
            else:
                streak += 1
                if not ever or streak >= MISSING_RUNS_REQUIRED:
                    confirmed.add(acct_id)
            conn.execute("INSERT OR REPLACE INTO account_presence VALUES (?, ?, ?)", (acct_id, ever, streak))
    return lambda acct_id: acct_id in confirmed


def last_location_count():
    row = connect().execute("SELECT location_count FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()
    return row["location_count"] if row else None


def record_run(location_count, new_proposals):
    conn = connect()
    with conn:
        conn.execute("INSERT INTO runs VALUES (?, ?, ?)", (now(), location_count, new_proposals))


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def upsert_proposals(proposals):
    """Insert new proposals; for known keys only bump last_seen. Returns count of new ones."""
    conn, ts, new = connect(), now(), 0
    with conn:
        for p in proposals:
            cur = conn.execute(
                "INSERT OR IGNORE INTO proposals (key, kind, title, priority, confidence, body, first_seen, last_seen)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (p["key"], p["kind"], p["title"], p["priority"], p["confidence"], json.dumps(p), ts, ts))
            if cur.rowcount:
                new += 1
            else:
                conn.execute("UPDATE proposals SET last_seen = ? WHERE key = ?", (ts, p["key"]))
    return new


def list_proposals(status=None):
    sql, args = "SELECT * FROM proposals", ()
    if status:
        sql, args = sql + " WHERE status = ?", (status,)
    rows = connect().execute(sql + " ORDER BY status, priority DESC, kind, title", args).fetchall()
    return [{**dict(r), "body": json.loads(r["body"])} for r in rows]


def get_proposal(key):
    r = connect().execute("SELECT * FROM proposals WHERE key = ?", (key,)).fetchone()
    return {**dict(r), "body": json.loads(r["body"])} if r else None


def decide(key, status, note="", result=""):
    conn = connect()
    with conn:
        conn.execute("UPDATE proposals SET status = ?, reviewer_note = ?, result = ?, decided_at = ? WHERE key = ?",
                     (status, note, result, now(), key))


def reset(key, body):
    """Undo: put a decided proposal back in the pending queue with a refreshed snapshot."""
    conn = connect()
    with conn:
        conn.execute("UPDATE proposals SET status = 'pending', reviewer_note = '', result = '', decided_at = NULL,"
                     " body = ? WHERE key = ?", (json.dumps(body), key))
