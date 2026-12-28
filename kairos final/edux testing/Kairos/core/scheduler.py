import threading
import time
import sqlite3
from pathlib import Path
from datetime import datetime

DB_PATH = Path("data") / "kairos.db"
CHECK_INTERVAL = 5

_lock = threading.Lock()
_started = False


def _conn():
    Path("data").mkdir(exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.execute("""
        CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id TEXT NOT NULL,
            fire_at REAL NOT NULL,
            message TEXT NOT NULL,
            fired INTEGER DEFAULT 0,
            created_at REAL NOT NULL
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS scheduled_emails (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id TEXT NOT NULL,
            fire_at REAL NOT NULL,
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            sent INTEGER DEFAULT 0,
            created_at REAL NOT NULL
        )
    """)
    c.commit()
    return c


def ensure_tables():
    _conn().close()


def start():
    global _started
    if _started:
        return
    _started = True
    ensure_tables()
    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    print("[scheduler] started")


def add_reminder(chat_id, seconds, message):
    conn = _conn()
    now = time.time()
    conn.execute(
        "INSERT INTO reminders (chat_id, fire_at, message, fired, created_at) VALUES (?,?,?,0,?)",
        (chat_id, now + float(seconds), message, now),
    )
    conn.commit()
    conn.close()


def _due_reminders():
    conn = _conn()
    now = time.time()
    rows = conn.execute(
        "SELECT id, chat_id, message FROM reminders WHERE fired=0 AND fire_at <= ?",
        (now,),
    ).fetchall()
    conn.close()
    return rows


def _mark_reminder_fired(rid):
    conn = _conn()
    conn.execute("UPDATE reminders SET fired=1 WHERE id=?", (rid,))
    conn.commit()
    conn.close()


def add_scheduled_email(chat_id, seconds, subject, body):
    conn = _conn()
    now = time.time()
    conn.execute(
        "INSERT INTO scheduled_emails (chat_id, fire_at, subject, body, sent, created_at) VALUES (?,?,?,?,0,?)",
        (chat_id, now + float(seconds), subject, body, now),
    )
    conn.commit()
    conn.close()


def _due_emails():
    conn = _conn()
    now = time.time()
    rows = conn.execute(
        "SELECT id, chat_id, subject, body FROM scheduled_emails WHERE sent=0 AND fire_at <= ?",
        (now,),
    ).fetchall()
    conn.close()
    return rows


def _mark_email_sent(eid):
    conn = _conn()
    conn.execute("UPDATE scheduled_emails SET sent=1 WHERE id=?", (eid,))
    conn.commit()
    conn.close()


def _worker():
    from core import memory, notify

    while True:
        try:
            with _lock:
                due_r = _due_reminders()
                for rid, _, _ in due_r:
                    _mark_reminder_fired(rid)
                due_e = _due_emails()
                for eid, _, _, _ in due_e:
                    _mark_email_sent(eid)

            for rid, chat_id, message in due_r:
                stamp = datetime.now().strftime("%H:%M")
                text = f"**Reminder — {stamp}**\n\n{message}"
                try:
                    memory.add_message(chat_id, "assistant", text)
                except Exception as e:
                    print(f"[scheduler] reminder inject failed: {e}")

            for eid, chat_id, subject, body in due_e:
                try:
                    ok, info = notify.send_email(subject, body)
                    stamp = datetime.now().strftime("%H:%M")
                    note = f"**Scheduled email sent — {stamp}**\n\nSubject: {subject}\n\nStatus: {info}"
                    memory.add_message(chat_id, "assistant", note)
                    print(f"[scheduler] email sent: {info}")
                except Exception as e:
                    print(f"[scheduler] email send failed: {e}")

        except Exception as e:
            print(f"[scheduler] worker error: {e}")

        time.sleep(CHECK_INTERVAL)