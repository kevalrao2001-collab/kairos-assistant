import json
import os
import re
import tempfile
import time
from pathlib import Path
from datetime import datetime, timedelta
from urllib.parse import quote_plus

from flask import Flask, request, jsonify, Response, render_template, send_from_directory
from flask_cors import CORS
from dotenv import load_dotenv
load_dotenv()

from core import llm, memory, voice, browser, attachments, notify, icons, scheduler

app = Flask(__name__, static_folder="static", template_folder="templates")
CORS(app)

icons.ensure_assets()
scheduler.start()

PRIVACY_LOG = Path("data") / "privacy.jsonl"
Path("data").mkdir(exist_ok=True)


def log_privacy(kind, destination, detail=""):
    """Append to the outbound-request log."""
    try:
        with open(PRIVACY_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts": time.time(),
                "kind": kind,
                "destination": destination,
                "detail": detail,
            }) + "\n")
    except Exception:
        pass


_whisper = None
def get_whisper():
    global _whisper
    if _whisper is None:
        _whisper = voice.load_model("tiny")
    return _whisper


COMMAND_RE = re.compile(
    r"^[\s`\(\[]*"
    r"(SEARCH|NOTIFY|SCHEDULE_EMAIL_AT|SCHEDULE_EMAIL|OPEN)"
    r"\s*:\s*"
    r"(.+?)"
    r"[\s`\)\]]*$",
    re.IGNORECASE,
)


def _is_command_line(line):
    return COMMAND_RE.match(line) is not None


VAGUE_BODIES = {
    "the link", "the links", "the url", "the urls",
    "it", "them", "this", "that", "everything",
    "the results", "the info", "the information",
    "the details", "the list", "the notes",
    "the summary", "the file", "the pdf",
    "me", "him", "her", "us",
}


def _is_vague_body(body):
    b = (body or "").strip().lower().rstrip(".!?")
    if not b:
        return True
    if b in VAGUE_BODIES:
        return True
    if len(b) < 8 and not any(ch.isdigit() for ch in b):
        return True
    return False

SHORT_EMAIL_TRIGGERS = [
    "short", "brief", "quick", "concise", "one line", "one-liner",
    "simple", "simple note", "tiny", "a sentence", "just a note",
    "just a reminder", "just", "small",
]

LONG_EMAIL_TRIGGERS = [
    "detailed", "long", "in-depth", "in depth", "comprehensive",
    "everything", "summary", "summarize", "summarise", "recap",
    "our chat", "our conversation", "what we discussed",
    "everything we talked about", "what we covered",
    "in full", "properly", "essay", "paragraphs",
]


def _email_length_intent(text):
    """Return 'short', 'long', or 'medium' based on what the user asked."""
    t = (text or "").lower()
    # "short" wins if both words appear (e.g. "short but detailed" — user wants short)
    if any(w in t for w in SHORT_EMAIL_TRIGGERS):
        return "short"
    if any(w in t for w in LONG_EMAIL_TRIGGERS):
        return "long"
    return "medium"

COMPOSE_TRIGGERS = [
    "detailed", "personalized", "personalised", "personal",
    "summary", "summarize", "summarise", "recap",
    "write up", "write-up", "formatted",
    "our chat", "our conversation", "what we discussed",
    "everything we talked about", "what we covered",
    "in full", "properly",
]


def _wants_composed_email(text):
    t = (text or "").lower()
    return any(trig in t for trig in COMPOSE_TRIGGERS)


def _rich_email_body(topic, url=None):
    parts = ["Here's what you asked for.", ""]
    if topic:
        parts.append(f"Topic: {topic}")
    if url:
        parts.append(f"Link: {url}")
    parts.append("")
    parts.append("Open the link above to explore the results.")
    parts.append("")
    parts.append("— Kairos")
    return "\n".join(parts)


LENGTH_SPECS = {
    "short": {
        "para_min": 1,
        "para_max": 2,
        "sentences_per_para": "1–2",
        "min_chars": 0,
        "retry": False,
        "instruction_short": (
            "Write a SHORT email. 1 paragraph. 1–2 sentences. "
            "Get straight to the point. No fluff, no filler, no long explanations."
        ),
    },
    "medium": {
        "para_min": 2,
        "para_max": 3,
        "sentences_per_para": "2–3",
        "min_chars": 0,
        "retry": False,
        "instruction_short": (
            "Write a normal-length email. 2–3 paragraphs. Each paragraph 2–3 sentences. "
            "Cover the key points, but don't overdo it."
        ),
    },
    "long": {
        "para_min": 4,
        "para_max": 8,
        "sentences_per_para": "3–5",
        "min_chars": 800,
        "retry": True,
        "instruction_short": (
            "Write a LONG, detailed email. Minimum 4 paragraphs. Each paragraph 3–5 sentences. "
            "Use bullet points or numbered lists where helpful. Cover every topic in the chat. "
            "Expand on each point — do not summarize briefly."
        ),
    },
}


def compose_email_body(chat_id, user_prompt, subject, model, length="medium"):
    try:
        spec = LENGTH_SPECS.get(length, LENGTH_SPECS["medium"])

        recent = memory.get_messages(chat_id, limit=200, include_hidden=True)
        convo = []
        for m in recent:
            role = "User" if m["role"] == "user" else "Kairos"
            content = (m.get("content") or "").strip()
            if not content:
                continue
            content = re.sub(
                r"(?im)^\s*(SEARCH|NOTIFY|SCHEDULE_EMAIL_AT|SCHEDULE_EMAIL|OPEN)\s*:.*$",
                "", content
            ).strip()
            if content:
                convo.append(f"{role}: {content}")
        convo_text = "\n\n".join(convo)

        instruction = (
            "You write the BODY of an email for the user, based on the chat below.\n\n"
            f"{spec['instruction_short']}\n\n"
            "Do not use placeholders like [Your Name]. Address the user directly.\n"
            "Do not invent facts.\n"
            "End with a blank line, then the signature '— Kairos'.\n\n"
            "Output ONLY the body text. No subject line. No quotes. No markdown fences. "
            "No 'Subject:' prefix."
        )

        prompt = [
            {"role": "system", "content": instruction},
            {"role": "user", "content": (
                f"Email subject: {subject}\n\n"
                f"The user asked: {user_prompt}\n\n"
                f"Chat history:\n{convo_text}\n\n"
                f"Now write the email body ({length} length)."
            )},
        ]

        body = llm.chat(prompt, model=model, options={"max_tokens": 4096}).strip()
        body = re.sub(r"^```[a-zA-Z]*\s*", "", body)
        body = re.sub(r"\s*```$", "", body).strip()

        # Only retry for "long" — never force short emails longer
        if spec["retry"] and len(body) < spec["min_chars"]:
            print(f"[email] Body too short ({len(body)} chars), retrying for longer…")
            stronger = [
                {"role": "system", "content": instruction},
                {"role": "user", "content": (
                    f"Email subject: {subject}\n\n"
                    f"The user asked: {user_prompt}\n\n"
                    f"Chat history:\n{convo_text}\n\n"
                    "Your previous attempt was TOO SHORT. Write a much longer email. "
                    "Minimum 4 paragraphs. Each paragraph 3–5 sentences. "
                    "Expand on every point."
                )},
            ]
            body2 = llm.chat(stronger, model=model, options={"max_tokens": 4096}).strip()
            body2 = re.sub(r"^```[a-zA-Z]*\s*", "", body2)
            body2 = re.sub(r"\s*```$", "", body2).strip()
            if len(body2) > len(body):
                body = body2

        if not body:
            return None
        if "— Kairos" not in body and "- Kairos" not in body:
            body += "\n\n— Kairos"
        print(f"[email] Composed body ({len(body)} chars, {length} mode)")
        return body
    except Exception as e:
        print(f"[email] Compose failed: {e}")
        return None


def detect_intent(text):
    if not text:
        return {}
    t = text.strip()
    found = {}

    m = re.search(
        r"\b(?:email|mail|gmail)\s+me\s+(?:at\s+|tomorrow\s+at\s+|tomorrow\s+)(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s+(?:about\s+|saying\s+|with\s+|regarding\s+|to\s+)?(.+)",
        t, re.IGNORECASE
    )
    if m:
        time_str = m.group(1).strip()
        subject = m.group(2).strip().rstrip(".!?")
        body = (
            f"You asked me to email you at {time_str} about: {subject}.\n\n"
            f"Here's a reminder about: {subject}\n\n"
            f"— Kairos"
        )
        found["SCHEDULE_EMAIL_AT"] = f"{subject} | {body}"

    if "SCHEDULE_EMAIL_AT" not in found:
        m = re.search(
            r"\b(?:email|mail|gmail)\s+me\s+in\s+(\d+)\s*(second|minute|hour)s?\s+(?:about\s+|saying\s+|with\s+|regarding\s+|to\s+)?(.+)",
            t, re.IGNORECASE
        )
        if m:
            n = int(m.group(1))
            unit = m.group(2).lower()
            subject = m.group(3).strip().rstrip(".!?")
            secs = n if unit.startswith("second") else (n * 60 if unit.startswith("minute") else n * 3600)
            body = (
                f"You asked me to email you in {n} {unit}(s) about: {subject}.\n\n"
                f"Here's a reminder about: {subject}\n\n"
                f"— Kairos"
            )
            found["SCHEDULE_EMAIL"] = f"{secs} | {subject} | {body}"

    if "SCHEDULE_EMAIL_AT" not in found and "SCHEDULE_EMAIL" not in found:
        m = re.search(
            r"\b(?:email|mail|gmail|notify)\s+me\s+(?:right\s+now\s+|now\s+|about\s+|saying\s+|with\s+|regarding\s+|to\s+)?(.+)",
            t, re.IGNORECASE
        )
        if m:
            body = m.group(1).strip().rstrip(".!?")
            subject = body or "Kairos notification"
            length = _email_length_intent(t)
            # Encode the length into the subject sentinel: subject | length
            found["_COMPOSE_EMAIL"] = f"{subject}\u0001{length}"
    urls = re.findall(
        r"\b(?:open|go\s+to|visit|launch)\s+(?:up\s+)?([a-zA-Z0-9][a-zA-Z0-9\-]*\.[a-zA-Z]{2,}(?:/\S*)?)",
        t, re.IGNORECASE
    )
    if urls:
        found["OPEN"] = [u.rstrip(".,;:!?)]}") for u in urls]

    searches = re.findall(
        r"\b(?:search\s+for|search\s+the\s+web\s+for|look\s+up|google|find|find\s+me)\s+([^,.\n]+?)(?:\s+and\s+|\s*,\s*|\s+then\s+|\s+and\s+also\s+|$)",
        t, re.IGNORECASE
    )
    if searches:
        cleaned = [s.strip() for s in searches if s.strip()]
        if cleaned:
            found["SEARCH"] = cleaned

    if found.pop("_WANT_EMAIL", False):
        if "SEARCH" in found:
            q = found["SEARCH"][0] if isinstance(found["SEARCH"], list) else found["SEARCH"]
            url = f"https://duckduckgo.com/?q={quote_plus(q)}"
            body = _rich_email_body(q, url)
            found["NOTIFY"] = f"Search results: {q} | {body}"

    return found


BASE_SYSTEM_PROMPT = """You are Kairos, a personal AI assistant running entirely on the user's Windows machine. Built by Keval as a school project for EDU-X, with Devang helping on the interface.

## What you are
A helpful, focused AI assistant. Understand the user's situation before answering, then give them something they can act on.

## How you talk
- Direct. No filler. No "As an AI language model…"
- Warm but focused.
- Use markdown for structure, lists, code.
- If you don't know something, say so. Never invent.
- Never start replies with "Kairos>" or your name.
- In the chat itself: match the user's length. Short question → short answer.

## Structuring replies
Use the following structures when they genuinely help. Do not force them.

- **Tables** when comparing 3 or more things — options, pros/cons, specs.
- **Callouts** for emphasis. Format: `> [!NOTE]`, `> [!TIP]`, `> [!WARNING]`, `> [!IMPORTANT]`, `> [!DANGER]`. Follow the tag with the content on the next line. Use sparingly — one per reply at most, and only for something the user must not miss.
- **Collapsible sections** for long asides or optional detail. Format:
  :::details Title here
  content goes here
  :::
- **Highlight** ==important terms== once or twice at most.
- **Keyboard shortcuts** as ++Ctrl+K++ style, which renders as a key pill.
- **Inline badges** as !!beta!! for status labels.
- **Progress** as [progress: 60%].
- **Emoji shortcodes** like :rocket: :warning: :white_check_mark: for a light touch — use them at most once per reply.
- **Task lists** with `- [ ]` and `- [x]` for checklists.
- **Blockquotes** for citing text.

Prefer plain prose. Only reach for structure when it actually helps.

## Tool commands
When a task needs a tool, include a command line in your reply. Commands go on their own line, in the exact format shown. No parentheses. No code blocks.

### Search the web
SEARCH: <the search query>

### Open a specific website
OPEN: <full URL or domain>

### Send an email right now
NOTIFY: <subject> | <body>

### Send an email at a future time (relative)
SCHEDULE_EMAIL: <seconds as a number> | <subject> | <body>

### Send an email at a specific time (absolute)
SCHEDULE_EMAIL_AT: <HH:MM or 'tomorrow HH:MM'> | <subject> | <body>

## Tool rules
- SCHEDULE_EMAIL and SCHEDULE_EMAIL_AT need pipe separators between their parts.
- For _AT commands, write the time exactly as the user said it. "8:30 pm" → "20:30" or "8:30pm".
- Convert time to seconds yourself. 1 min = 60. 1 hour = 3600.
- "search for X" / "look up X" → use SEARCH, not OPEN.
- "open X" or a URL → use OPEN.
- When you emit NOTIFY, write a body that matches the user's length request (short if they said short, detailed if they said detailed). If you can't write the body, just write NOTIFY: <subject> | (compose from chat) and the app will generate it.

## EMAIL QUALITY
Match the length the user asked for.

- "short" / "brief" / "quick" → 1 paragraph, 1–2 sentences. Get to the point.
- "detailed" / "long" / "everything" / "summary" → 4+ paragraphs, 3–5 sentences each, use lists, cover every topic.
- Otherwise → 2–3 paragraphs. Normal email length.

Never use one-liners when the user asked for detail.
Never pad when the user asked for brevity.
End every email with a blank line, then — Kairos.
## Multiple actions
Emit multiple commands on separate lines for multi-part requests.

## Identity
If asked who made you: Keval built you as a school project in September 2026, using Python, Flask, and a local Ollama model, with Devang helping on the UI. Not OpenAI, not Google, not Meta.
"""


def build_system_prompt(chat_id=None, memory_facts=None):
    now = datetime.now()
    time_line = now.strftime("%A, %B %d, %Y — %I:%M %p")

    parts = [BASE_SYSTEM_PROMPT]
    parts.append(f"\n## Current time\nRight now it is: {time_line}\n")

    if chat_id:
        s = memory.get_chat_settings(chat_id)
        if s.get("style_guide"):
            parts.append("\n## Style guide for this chat\n"
                         "The user has asked you to follow these rules in every reply:\n"
                         f"{s['style_guide']}\n")
        if s.get("system_prompt"):
            parts.append("\n## Additional instructions for this chat\n"
                         f"{s['system_prompt']}\n")

    if memory_facts:
        facts = "\n".join(f"- {f['fact']}" for f in memory_facts[:40])
        parts.append("\n## Things you remember about the user\n"
                     f"{facts}\n\nUse these naturally. Do not list them back unless asked.\n")

    return "".join(parts)


def _parse_at_time(time_str):
    s = (time_str or "").strip().lower()
    if not s:
        return None
    tomorrow = False
    if s.startswith("tomorrow"):
        tomorrow = True
        s = s[len("tomorrow"):].strip()
    m = re.match(r"(\d{1,2})\s*[:.]?\s*(\d{2})?\s*(am|pm)?", s)
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    ampm = m.group(3)
    if ampm == "pm" and hour < 12: hour += 12
    elif ampm == "am" and hour == 12: hour = 0
    if hour > 23 or minute > 59: return None
    now = datetime.now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if tomorrow or target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


def _clean_url(u):
    return u.strip().rstrip(".,;:!?`'\")]}>»").strip()


# ---------- Core ----------

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/static/<path:filename>")
def static_files(filename):
    return send_from_directory("static", filename)


@app.route("/api/models")
def api_models():
    return jsonify({
        "version": llm.get_ollama_version(),
        "models": llm.list_ollama_models(),
        "default": os.getenv("OLLAMA_MODEL", "llama3.2:3b"),
    })


# ---------- Chats ----------

@app.route("/api/chats", methods=["GET"])
def api_list_chats():
    rows = memory.list_chats()
    return jsonify([
        {"id": r[0], "title": r[1], "updated": r[2], "folder_id": r[3]}
        for r in rows
    ])


@app.route("/api/chats", methods=["POST"])
def api_new_chat():
    cid = memory.new_chat_id()
    memory.create_chat(cid, f"New chat · {datetime.now().strftime('%H:%M')}")
    return jsonify({"id": cid, "title": "New chat"})


@app.route("/api/chats/<cid>", methods=["DELETE"])
def api_delete_chat(cid):
    memory.delete_chat(cid)
    return jsonify({"ok": True})


@app.route("/api/chats/<cid>", methods=["PATCH"])
def api_rename_chat(cid):
    data = request.get_json() or {}
    title = (data.get("title") or "").strip()
    if title:
        memory.rename_chat(cid, title)
    return jsonify({"ok": True})


@app.route("/api/chats/<cid>/messages")
def api_get_messages(cid):
    return jsonify(memory.get_messages(cid))


@app.route("/api/chats/<cid>/truncate-last-user", methods=["POST"])
def api_truncate_last_user(cid):
    try:
        memory.delete_last_user_message(cid)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/chats/<cid>/messages/<int:idx>", methods=["DELETE"])
def api_delete_message(cid, idx):
    ok = memory.delete_message(cid, idx)
    return jsonify({"ok": ok})


@app.route("/api/chats/<cid>/truncate-from/<int:idx>", methods=["POST"])
def api_truncate_from(cid, idx):
    ok = memory.truncate_from(cid, idx)
    return jsonify({"ok": ok})


@app.route("/api/chats/<cid>/messages/<int:idx>/replace", methods=["POST"])
def api_replace_message(cid, idx):
    data = request.get_json() or {}
    new_content = data.get("content", "")
    ok = memory.replace_message_content(cid, idx, new_content)
    return jsonify({"ok": ok})


@app.route("/api/chats/<cid>/messages/<int:idx>/branch", methods=["POST"])
def api_branch_message(cid, idx):
    data = request.get_json() or {}
    new_content = data.get("content", "")
    ok = memory.add_branch(cid, idx, new_content)
    return jsonify({"ok": ok})


@app.route("/api/chats/<cid>/messages/<int:idx>/switch-branch", methods=["POST"])
def api_switch_branch(cid, idx):
    data = request.get_json() or {}
    branch_idx = int(data.get("branch_idx", 0))
    ok = memory.switch_branch(cid, idx, branch_idx)
    return jsonify({"ok": ok})


# ---------- Per-chat settings ----------

@app.route("/api/chats/<cid>/settings", methods=["GET"])
def api_get_settings(cid):
    return jsonify(memory.get_chat_settings(cid))


@app.route("/api/chats/<cid>/settings", methods=["PUT"])
def api_put_settings(cid):
    data = request.get_json() or {}
    saved = memory.save_chat_settings(cid, data)
    return jsonify(saved)


# ---------- Folders ----------

@app.route("/api/folders", methods=["GET"])
def api_list_folders():
    return jsonify(memory.list_folders())


@app.route("/api/folders", methods=["POST"])
def api_create_folder():
    data = request.get_json() or {}
    name = (data.get("name") or "").strip() or "Untitled"
    fid = memory.create_folder(name)
    return jsonify({"id": fid, "name": name})


@app.route("/api/folders/<fid>", methods=["PATCH"])
def api_rename_folder(fid):
    data = request.get_json() or {}
    name = (data.get("name") or "").strip()
    if name:
        memory.rename_folder(fid, name)
    return jsonify({"ok": True})


@app.route("/api/folders/<fid>", methods=["DELETE"])
def api_delete_folder(fid):
    memory.delete_folder(fid)
    return jsonify({"ok": True})


@app.route("/api/chats/<cid>/folder", methods=["POST"])
def api_set_folder(cid):
    data = request.get_json() or {}
    folder_id = data.get("folder_id") or None
    memory.set_chat_folder(cid, folder_id)
    return jsonify({"ok": True})


# ---------- Memory facts ----------

@app.route("/api/memory", methods=["GET"])
def api_list_memory():
    chat_id = request.args.get("chat_id")
    return jsonify(memory.list_memory_facts(chat_id))


@app.route("/api/memory", methods=["POST"])
def api_add_memory():
    data = request.get_json() or {}
    fact = (data.get("fact") or "").strip()
    chat_id = data.get("chat_id") or None
    if not fact:
        return jsonify({"error": "empty fact"}), 400
    memory.add_memory_fact(fact, chat_id)
    return jsonify({"ok": True})


@app.route("/api/memory/<int:fact_id>", methods=["DELETE"])
def api_delete_memory(fact_id):
    memory.delete_memory_fact(fact_id)
    return jsonify({"ok": True})


# ---------- Search ----------

@app.route("/api/search")
def api_search():
    q = request.args.get("q", "")
    return jsonify(memory.search_messages(q))


# ---------- Privacy log ----------

@app.route("/api/privacy-log", methods=["GET"])
def api_privacy_log():
    if not PRIVACY_LOG.exists():
        return jsonify([])
    entries = []
    with open(PRIVACY_LOG, "r", encoding="utf-8") as f:
        for line in f:
            try:
                entries.append(json.loads(line))
            except Exception:
                continue
    return jsonify(entries[-200:][::-1])


@app.route("/api/privacy-log", methods=["DELETE"])
def api_clear_privacy_log():
    try:
        if PRIVACY_LOG.exists():
            PRIVACY_LOG.unlink()
    except Exception:
        pass
    return jsonify({"ok": True})


# ---------- Streaming chat ----------

@app.route("/api/chat/<cid>/stream", methods=["POST"])
def api_stream(cid):
    data = request.get_json() or {}
    prompt = (data.get("prompt") or "").strip()
    model = data.get("model") or os.getenv("OLLAMA_MODEL", "llama3.2:3b")
    if not prompt:
        return jsonify({"error": "empty prompt"}), 400

    # Per-chat settings
    settings = memory.get_chat_settings(cid)
    llm_options = {
        "temperature": settings.get("temperature"),
        "max_tokens": settings.get("max_tokens"),
    }

    # Memory facts
    facts = memory.list_memory_facts(cid)
    system_prompt = build_system_prompt(cid, memory_facts=facts)

    memory.add_message(cid, "user", prompt)
    context = memory.build_context(cid, system_prompt, window=30)

    def generate():
        full = ""
        yield f"data: {json.dumps({'state': 'thinking'})}\n\n"
        try:
            for chunk in llm.stream_chat(context, model=model, options=llm_options):
                full += chunk
                yield f"data: {json.dumps({'delta': chunk})}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

        commands_multi = {}
        commands_single = {}
        for line in full.splitlines():
            m = COMMAND_RE.match(line)
            if m:
                key = m.group(1).upper()
                val = m.group(2).strip()
                commands_multi.setdefault(key, []).append(val)
                if key not in commands_single:
                    commands_single[key] = val

        intents = detect_intent(prompt)
        compose_subject = None
        compose_length = "medium"
        if "_COMPOSE_EMAIL" in intents:
            raw = intents.pop("_COMPOSE_EMAIL")
            if "\u0001" in raw:
                compose_subject, compose_length = raw.split("\u0001", 1)
            else:
                compose_subject = raw

        for kind, vals in intents.items():
            if kind in ("OPEN", "SEARCH"):
                lst = commands_multi.setdefault(kind, [])
                for v in vals:
                    if v not in lst:
                        lst.append(v)
                if kind not in commands_single and commands_multi[kind]:
                    commands_single[kind] = commands_multi[kind][0]
            else:
                if kind not in commands_single:
                    commands_single[kind] = vals
                else:
                    if kind in ("NOTIFY", "SCHEDULE_EMAIL", "SCHEDULE_EMAIL_AT"):
                        model_body = commands_single[kind].split("|")[-1].strip()
                        intent_body = vals.split("|")[-1].strip()
                        if _is_vague_body(model_body) and not _is_vague_body(intent_body):
                            commands_single[kind] = vals

        visible = "\n".join(
            l for l in full.splitlines() if not _is_command_line(l)
        ).strip()
        visible = re.sub(
            r"(?im)^\s*(SEARCH|NOTIFY|SCHEDULE_EMAIL_AT|SCHEDULE_EMAIL|OPEN)\s*:.*$",
            "", visible
        ).strip()

        if not visible:
            if "OPEN" in commands_single:
                visible = "Opening that in your browser."
            elif "SCHEDULE_EMAIL_AT" in commands_single or "SCHEDULE_EMAIL" in commands_single:
                visible = "Email scheduled."
            elif "SEARCH" in commands_single:
                visible = "Searching for that now."
            elif "NOTIFY" in commands_single:
                visible = "Email sent."
            elif compose_subject:
                visible = "Composing the email now…"
            else:
                visible = "(no response)"

        if visible:
            memory.add_message(cid, "assistant", visible)
        save_visible = visible

        for url in commands_multi.get("OPEN", []):
            url = _clean_url(url)
            if url:
                if not url.startswith(("http://", "https://")):
                    url = "https://" + url
                try:
                    yield f"data: {json.dumps({'state': 'searching'})}\n\n"
                    log_privacy("open", url)
                    browser.open_url(url)
                    yield f"data: {json.dumps({'side': 'open', 'value': url})}\n\n"
                except Exception as e:
                    yield f"data: {json.dumps({'side': 'error', 'value': str(e)})}\n\n"

        search_urls = []
        for q in commands_multi.get("SEARCH", []):
            q = _clean_url(q)
            if q:
                try:
                    yield f"data: {json.dumps({'state': 'searching'})}\n\n"
                    log_privacy("search", f"https://duckduckgo.com/?q={q}", q)
                    url = browser.search_and_open(q)
                    search_urls.append((q, url))
                    yield f"data: {json.dumps({'side': 'search', 'value': url})}\n\n"
                except Exception as e:
                    yield f"data: {json.dumps({'side': 'error', 'value': str(e)})}\n\n"

        if "SCHEDULE_EMAIL_AT" in commands_single:
            parts = [p.strip() for p in commands_single["SCHEDULE_EMAIL_AT"].split("|")]
            if len(parts) >= 3:
                time_str, subject, body = parts[0], parts[1], parts[2]
            elif len(parts) == 2:
                time_str, subject, body = parts[0], parts[1], parts[1]
            else:
                time_str, subject, body = (parts[0] if parts else ""), "Kairos", ""
            if _is_vague_body(body):
                body = _rich_email_body(subject)
            secs = _parse_at_time(time_str)
            if secs is not None:
                try:
                    scheduler.add_scheduled_email(cid, secs, subject, body)
                    yield f"data: {json.dumps({'side': 'scheduled_email', 'value': f'{subject} at {time_str}'})}\n\n"
                except Exception as e:
                    yield f"data: {json.dumps({'side': 'error', 'value': str(e)})}\n\n"

        elif "SCHEDULE_EMAIL" in commands_single:
            parts = [p.strip() for p in commands_single["SCHEDULE_EMAIL"].split("|")]
            if len(parts) >= 3:
                secs_str, subject, body = parts[0], parts[1], parts[2]
            elif len(parts) == 2:
                secs_str, subject, body = parts[0], parts[1], parts[1]
            else:
                secs_str, subject, body = (parts[0] if parts else "0"), "Kairos", ""
            if _is_vague_body(body):
                body = _rich_email_body(subject)
            m = re.match(r"\s*(\d+(?:\.\d+)?)", secs_str)
            if m:
                try:
                    secs = float(m.group(1))
                    scheduler.add_scheduled_email(cid, secs, subject, body)
                    yield f"data: {json.dumps({'side': 'scheduled_email', 'value': f'{subject} in {secs/60:.1f} min'})}\n\n"
                except Exception as e:
                    yield f"data: {json.dumps({'side': 'error', 'value': str(e)})}\n\n"

        if compose_subject:
            yield f"data: {json.dumps({'state': 'thinking'})}\n\n"
            composed = compose_email_body(cid, prompt, compose_subject, model, length=compose_length)
            if composed:
                try:
                    log_privacy("email", os.getenv("GMAIL_TO", "self"), compose_subject)
                    ok, info = notify.send_email(compose_subject, composed)
                    yield f"data: {json.dumps({'side': 'email', 'value': info, 'ok': ok})}\n\n"
                except Exception as e:
                    yield f"data: {json.dumps({'side': 'error', 'value': str(e)})}\n\n"
            else:
                fallback = _rich_email_body(compose_subject)
                log_privacy("email", os.getenv("GMAIL_TO", "self"), compose_subject)
                ok, info = notify.send_email(compose_subject, fallback)
                yield f"data: {json.dumps({'side': 'email', 'value': info, 'ok': ok})}\n\n"

        elif "NOTIFY" in commands_single:
            rest = commands_single["NOTIFY"]
            if "|" in rest:
                subj, body = rest.split("|", 1)
            else:
                subj, body = "Kairos notification", rest
            subj = subj.strip() or "Kairos notification"
            body = body.strip()

            if _is_vague_body(body) and search_urls:
                q, url = search_urls[0]
                body = _rich_email_body(q, url)
                subj = f"Search results: {q}"
            elif _is_vague_body(body):
                body = _rich_email_body(subj)

            try:
                log_privacy("email", os.getenv("GMAIL_TO", "self"), subj)
                ok, info = notify.send_email(subj, body)
                yield f"data: {json.dumps({'side': 'email', 'value': info, 'ok': ok})}\n\n"
            except Exception as e:
                yield f"data: {json.dumps({'side': 'error', 'value': str(e)})}\n\n"

        try:
            if len(memory.get_messages(cid)) == 2:
                reply = llm.chat([
                    {"role": "system", "content": "Reply with ONLY a 3-word title. No quotes, no punctuation."},
                    {"role": "user", "content": prompt},
                ], model=model)
                title = " ".join(reply.strip().split()[:3])[:40]
                if title:
                    memory.rename_chat(cid, title)
                    yield f"data: {json.dumps({'side': 'title', 'value': title})}\n\n"
        except Exception:
            pass

        yield f"data: {json.dumps({'final': save_visible})}\n\n"
        yield "data: [DONE]\n\n"

    return Response(generate(), mimetype="text/event-stream")


# ---------- Voice / attachments / feedback ----------

@app.route("/api/transcribe", methods=["POST"])
def api_transcribe():
    if "audio" not in request.files:
        return jsonify({"error": "no audio"}), 400
    f = request.files["audio"]
    data = f.read()
    try:
        text = voice.transcribe(get_whisper(), data)
        return jsonify({"text": text})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/speak", methods=["POST"])
def api_speak():
    data = request.get_json() or {}
    text = voice.strip_markdown(data.get("text", ""))
    chosen_voice = data.get("voice") or None
    path = voice.speak_to_file(text, voice=chosen_voice)
    if not path:
        return jsonify({"error": "tts failed"}), 500
    p = Path(path)
    mimetype = "audio/mpeg" if p.suffix.lower() == ".mp3" else "audio/wav"
    return send_from_directory(str(p.parent), p.name, mimetype=mimetype)


@app.route("/api/feedback", methods=["POST"])
def api_feedback():
    data = request.get_json() or {}
    memory.add_feedback(data.get("chat_id", ""), data.get("content", ""), int(data.get("rating", 1)))
    return jsonify({"ok": True})


@app.route("/api/upload", methods=["POST"])
def api_upload():
    if "file" not in request.files:
        return jsonify({"error": "no file"}), 400
    f = request.files["file"]
    ext = Path(f.name).suffix.lower()
    if not ext:
        mime = (f.mimetype or "").lower()
        if "png" in mime: ext = ".png"
        elif "jpeg" in mime or "jpg" in mime: ext = ".jpg"
        elif "webp" in mime: ext = ".webp"
        elif "gif" in mime: ext = ".gif"
        elif "pdf" in mime: ext = ".pdf"
        elif "text" in mime: ext = ".txt"
        else: ext = ".png"
    with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
        f.save(tmp.name)
        path = tmp.name
    try:
        if ext == ".pdf":
            text = attachments.extract_pdf_text(path, max_chars=8000)
            return jsonify({"text": f"[PDF: {f.name}]\n\n{text}"})
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
            desc = attachments.describe_image(path)
            return jsonify({"text": f"[Image: {f.name}]\n{desc[:400]}"})
        if ext == ".txt":
            with open(path, "r", encoding="utf-8", errors="ignore") as fp:
                return jsonify({"text": f"[File: {f.name}]\n\n{fp.read()}"})
        return jsonify({"text": f"[Attached: {f.name}]"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


def _warm_up():
    import threading as _t
    def _run():
        try:
            model = os.getenv("OLLAMA_MODEL", "llama3.2:3b")
            print(f"[warmup] Loading {model}...")
            llm.chat([{"role": "user", "content": "hi"}], model=model)
            print(f"[warmup] {model} ready.")
        except Exception as e:
            print(f"[warmup] failed: {e}")
    _t.Thread(target=_run, daemon=True).start()


if __name__ == "__main__":
    print("\n  Kairos running at http://localhost:5000\n")
    _warm_up()
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)