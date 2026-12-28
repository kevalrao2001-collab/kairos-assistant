import json
import sqlite3
import time
import uuid
from pathlib import Path

DATA_DIR  = Path("data")
CHATS_DIR = DATA_DIR / "chats"
DB_PATH   = DATA_DIR / "kairos.db"
FEEDBACK_PATH = DATA_DIR / "feedback.jsonl"

DATA_DIR.mkdir(exist_ok=True)
CHATS_DIR.mkdir(exist_ok=True)


def _ensure_column(conn, table, column, decl):
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    if column not in cols:
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
        except Exception:
            pass


def _conn():
    c = sqlite3.connect(DB_PATH)
    c.execute("""CREATE TABLE IF NOT EXISTS chats (
        id TEXT PRIMARY KEY, title TEXT, created_at REAL, updated_at REAL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id TEXT, role TEXT, content TEXT, ts REAL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS folders (
        id TEXT PRIMARY KEY, name TEXT, created_at REAL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS memory_facts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id TEXT DEFAULT NULL, fact TEXT, created_at REAL)""")
    c.commit()

    _ensure_column(c, "messages", "hidden", "INTEGER DEFAULT 0")
    _ensure_column(c, "messages", "reply_time", "REAL DEFAULT NULL")
    _ensure_column(c, "chats", "locked", "INTEGER DEFAULT 0")
    _ensure_column(c, "chats", "settings", "TEXT DEFAULT '{}'")
    _ensure_column(c, "chats", "folder_id", "TEXT DEFAULT NULL")
    c.commit()
    return c


def new_chat_id():
    return uuid.uuid4().hex[:8]


def create_chat(chat_id, title="New chat"):
    c = _conn()
    now = time.time()
    c.execute("INSERT OR IGNORE INTO chats (id, title, created_at, updated_at, settings) VALUES (?,?,?,?,?)",
              (chat_id, title, now, now, "{}"))
    c.commit(); c.close()
    (CHATS_DIR / f"{chat_id}.jsonl").touch(exist_ok=True)


def rename_chat(chat_id, title):
    c = _conn()
    c.execute("UPDATE chats SET title=? WHERE id=?", (title, chat_id))
    c.commit(); c.close()


def delete_chat(chat_id):
    c = _conn()
    c.execute("DELETE FROM messages WHERE chat_id=?", (chat_id,))
    c.execute("DELETE FROM chats WHERE id=?", (chat_id,))
    c.commit(); c.close()
    f = CHATS_DIR / f"{chat_id}.jsonl"
    if f.exists():
        for _ in range(3):
            try:
                f.unlink(); return
            except FileNotFoundError:
                return
            except Exception:
                time.sleep(0.2)


def list_chats():
    c = _conn()
    rows = c.execute(
        "SELECT id, title, updated_at, COALESCE(locked,0), folder_id FROM chats ORDER BY updated_at DESC"
    ).fetchall()
    c.close()
    return rows


def add_message(chat_id, role, content, reply_time=None):
    c = _conn()
    c.execute("INSERT INTO messages (chat_id, role, content, ts, reply_time) VALUES (?,?,?,?,?)",
              (chat_id, role, content, time.time(), reply_time))
    c.execute("UPDATE chats SET updated_at=? WHERE id=?", (time.time(), chat_id))
    c.commit(); c.close()
    with open(CHATS_DIR / f"{chat_id}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"role": role, "content": content, "ts": time.time()}) + "\n")


def get_messages(chat_id, limit=None, include_hidden=False):
    c = _conn()
    if include_hidden:
        rows = c.execute(
            "SELECT role, content, ts, reply_time FROM messages WHERE chat_id=? ORDER BY id ASC",
            (chat_id,)
        ).fetchall()
    else:
        rows = c.execute(
            "SELECT role, content, ts, reply_time FROM messages WHERE chat_id=? AND COALESCE(hidden,0)=0 ORDER BY id ASC",
            (chat_id,)
        ).fetchall()
    c.close()
    msgs = []
    for role, content, ts, reply_time in rows:
        m = {"role": role, "content": content, "ts": ts}
        if reply_time is not None:
            m["reply_time"] = reply_time
        msgs.append(m)
    if limit:
        msgs = msgs[-limit:]
    return msgs


def build_context(chat_id, system_prompt=None, window=30):
    msgs = get_messages(chat_id, limit=window, include_hidden=True)
    clean = [{"role": m["role"], "content": m["content"]} for m in msgs]
    if system_prompt:
        return [{"role": "system", "content": system_prompt}] + clean
    return clean


def delete_last_user_message(chat_id):
    c = _conn()
    row = c.execute(
        "SELECT id FROM messages WHERE chat_id=? AND role='user' ORDER BY id DESC LIMIT 1",
        (chat_id,)
    ).fetchone()
    if row:
        c.execute("DELETE FROM messages WHERE chat_id=? AND id>=?", (chat_id, row[0]))
        c.commit()
    c.close()
    _rewrite_jsonl(chat_id)


def delete_message(chat_id, idx):
    c = _conn()
    rows = c.execute("SELECT id FROM messages WHERE chat_id=? ORDER BY id ASC", (chat_id,)).fetchall()
    if idx < 0 or idx >= len(rows):
        c.close(); return False
    c.execute("DELETE FROM messages WHERE id=?", (rows[idx][0],))
    c.commit(); c.close()
    _rewrite_jsonl(chat_id)
    return True


def truncate_from(chat_id, idx):
    c = _conn()
    rows = c.execute("SELECT id FROM messages WHERE chat_id=? ORDER BY id ASC", (chat_id,)).fetchall()
    if idx < 0 or idx >= len(rows):
        c.close(); return False
    c.execute("DELETE FROM messages WHERE chat_id=? AND id>=?", (chat_id, rows[idx][0]))
    c.commit(); c.close()
    _rewrite_jsonl(chat_id)
    return True


def replace_message_content(chat_id, idx, new_content):
    c = _conn()
    rows = c.execute("SELECT id FROM messages WHERE chat_id=? ORDER BY id ASC", (chat_id,)).fetchall()
    if idx < 0 or idx >= len(rows):
        c.close(); return False
    c.execute("UPDATE messages SET content=? WHERE id=?", (new_content, rows[idx][0]))
    c.commit(); c.close()
    _rewrite_jsonl(chat_id)
    return True


def _rewrite_jsonl(chat_id):
    c = _conn()
    rows = c.execute(
        "SELECT role, content, ts FROM messages WHERE chat_id=? ORDER BY id ASC", (chat_id,)
    ).fetchall()
    c.close()
    path = CHATS_DIR / f"{chat_id}.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for role, content, ts in rows:
            f.write(json.dumps({"role": role, "content": content, "ts": ts}) + "\n")


# ---------- Hide / Unhide ----------

def hide_message_pair(chat_id, kairos_idx):
    c = _conn()
    rows = c.execute("SELECT id, role FROM messages WHERE chat_id=? ORDER BY id ASC", (chat_id,)).fetchall()
    if kairos_idx < 0 or kairos_idx >= len(rows):
        c.close(); return False
    db_id, role = rows[kairos_idx]
    if role != "assistant":
        c.close(); return False
    c.execute("UPDATE messages SET hidden=1 WHERE id=?", (db_id,))
    for j in range(kairos_idx - 1, -1, -1):
        prev_id, prev_role = rows[j]
        if prev_role == "user":
            c.execute("UPDATE messages SET hidden=1 WHERE id=?", (prev_id,))
            break
    c.commit(); c.close()
    _rewrite_jsonl(chat_id)
    return True


def unhide_message(chat_id, idx):
    c = _conn()
    rows = c.execute("SELECT id FROM messages WHERE chat_id=? ORDER BY id ASC", (chat_id,)).fetchall()
    if idx < 0 or idx >= len(rows):
        c.close(); return False
    c.execute("UPDATE messages SET hidden=0 WHERE id=?", (rows[idx][0],))
    c.commit(); c.close()
    _rewrite_jsonl(chat_id)
    return True


def list_hidden_messages(chat_id):
    c = _conn()
    rows = c.execute(
        "SELECT id, role, content, ts FROM messages WHERE chat_id=? AND COALESCE(hidden,0)=1 ORDER BY id ASC",
        (chat_id,)
    ).fetchall()
    c.close()
    return [{"id": r[0], "role": r[1], "content": r[2], "ts": r[3]} for r in rows]


# ---------- Lock ----------

def set_chat_locked(chat_id, locked):
    c = _conn()
    c.execute("UPDATE chats SET locked=? WHERE id=?", (1 if locked else 0, chat_id))
    c.commit(); c.close()


def is_chat_locked(chat_id):
    c = _conn()
    row = c.execute("SELECT COALESCE(locked,0) FROM chats WHERE id=?", (chat_id,)).fetchone()
    c.close()
    return bool(row and row[0])


# ---------- Branch ----------

def branch_chat(source_chat_id, from_idx):
    src = get_messages(source_chat_id, include_hidden=True)
    if from_idx < 0 or from_idx >= len(src):
        return None
    new_id = new_chat_id()
    c = _conn()
    row = c.execute("SELECT title FROM chats WHERE id=?", (source_chat_id,)).fetchone()
    c.close()
    src_title = (row and row[0]) or "chat"
    create_chat(new_id, f'Branch of "{src_title}"'[:60])
    c = _conn()
    now = time.time()
    for m in src[:from_idx + 1]:
        c.execute(
            "INSERT INTO messages (chat_id, role, content, ts) VALUES (?,?,?,?)",
            (new_id, m["role"], m["content"], m.get("ts") or now)
        )
    c.commit(); c.close()
    return new_id


# ---------- Per-chat settings ----------

DEFAULT_SETTINGS = {
    "system_prompt": "",
    "style_guide": "",
    "temperature": None,
    "max_tokens": None,
}


def get_chat_settings(chat_id):
    c = _conn()
    row = c.execute("SELECT settings FROM chats WHERE id=?", (chat_id,)).fetchone()
    c.close()
    if not row or not row[0]:
        return dict(DEFAULT_SETTINGS)
    try:
        merged = dict(DEFAULT_SETTINGS)
        merged.update(json.loads(row[0]))
        return merged
    except Exception:
        return dict(DEFAULT_SETTINGS)


def save_chat_settings(chat_id, settings):
    merged = dict(DEFAULT_SETTINGS)
    merged.update(settings or {})
    c = _conn()
    c.execute("UPDATE chats SET settings=? WHERE id=?", (json.dumps(merged), chat_id))
    c.commit(); c.close()
    return merged


# ---------- Folders ----------

def list_folders():
    c = _conn()
    rows = c.execute("SELECT id, name, created_at FROM folders ORDER BY name ASC").fetchall()
    c.close()
    return [{"id": r[0], "name": r[1], "created_at": r[2]} for r in rows]


def create_folder(name):
    fid = uuid.uuid4().hex[:8]
    c = _conn()
    c.execute("INSERT INTO folders (id, name, created_at) VALUES (?,?,?)", (fid, name, time.time()))
    c.commit(); c.close()
    return fid


def rename_folder(fid, name):
    c = _conn()
    c.execute("UPDATE folders SET name=? WHERE id=?", (name, fid))
    c.commit(); c.close()


def delete_folder(fid):
    c = _conn()
    c.execute("UPDATE chats SET folder_id=NULL WHERE folder_id=?", (fid,))
    c.execute("DELETE FROM folders WHERE id=?", (fid,))
    c.commit(); c.close()


def set_chat_folder(chat_id, folder_id):
    c = _conn()
    if folder_id:
        c.execute("UPDATE chats SET folder_id=? WHERE id=?", (folder_id, chat_id))
    else:
        c.execute("UPDATE chats SET folder_id=NULL WHERE id=?", (chat_id,))
    c.commit(); c.close()


# ---------- Memory facts ----------

def list_memory_facts(chat_id=None):
    c = _conn()
    if chat_id:
        rows = c.execute(
            "SELECT id, chat_id, fact, created_at FROM memory_facts WHERE chat_id=? OR chat_id IS NULL ORDER BY id DESC",
            (chat_id,)
        ).fetchall()
    else:
        rows = c.execute(
            "SELECT id, chat_id, fact, created_at FROM memory_facts ORDER BY id DESC"
        ).fetchall()
    c.close()
    return [{"id": r[0], "chat_id": r[1], "fact": r[2], "created_at": r[3]} for r in rows]


def add_memory_fact(fact, chat_id=None):
    c = _conn()
    c.execute("INSERT INTO memory_facts (chat_id, fact, created_at) VALUES (?,?,?)", (chat_id, fact, time.time()))
    c.commit(); c.close()


def delete_memory_fact(fact_id):
    c = _conn()
    c.execute("DELETE FROM memory_facts WHERE id=?", (fact_id,))
    c.commit(); c.close()


# ---------- Search ----------

def search_messages(query, limit=40):
    if not query or not query.strip():
        return []
    q = f"%{query.strip()}%"
    c = _conn()
    rows = c.execute("""
        SELECT m.chat_id, c.title, m.role, m.content, m.ts
        FROM messages m JOIN chats c ON c.id = m.chat_id
        WHERE m.content LIKE ? ORDER BY m.ts DESC LIMIT ?
    """, (q, limit)).fetchall()
    c.close()
    results = []
    for chat_id, title, role, content, ts in rows:
        snippet = content or ""
        low = snippet.lower()
        i = low.find(query.lower())
        if i > 60: snippet = "…" + snippet[i - 40:i + 120] + "…"
        elif len(snippet) > 180: snippet = snippet[:180] + "…"
        results.append({"chat_id": chat_id, "title": title, "role": role, "snippet": snippet, "ts": ts})
    return results


# ---------- Feedback ----------

def add_feedback(chat_id, content, rating):
    try:
        with open(FEEDBACK_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "chat_id": chat_id, "content": content, "rating": rating}) + "\n")
    except Exception as e:
        print(f"[memory] feedback write failed: {e}")