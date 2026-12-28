import os
import subprocess
from dotenv import load_dotenv
load_dotenv()

OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2:3b")
OLLAMA_HOST  = os.getenv("OLLAMA_HOST", "http://localhost:11434")
API_PROVIDER = os.getenv("API_PROVIDER", "").strip()
API_KEY      = os.getenv("API_KEY", "").strip()
API_MODEL    = os.getenv("API_MODEL", "gpt-4o-mini")
API_BASE     = os.getenv("API_BASE", "https://api.openai.com/v1")


def _clean_options(options):
    """Filter None values and normalise keys for Ollama."""
    if not options:
        return None
    clean = {}
    if options.get("temperature") is not None:
        clean["temperature"] = float(options["temperature"])
    if options.get("max_tokens") is not None:
        clean["num_predict"] = int(options["max_tokens"])
    return clean or None


def get_ollama_version():
    try:
        r = subprocess.run(["ollama", "--version"], capture_output=True, text=True, timeout=5)
        return (r.stdout or r.stderr).strip()
    except Exception as e:
        return f"unavailable ({e})"


def list_ollama_models():
    try:
        import ollama
        data = ollama.list()
        return [m.get("name") or m.get("model") for m in data.get("models", [])]
    except Exception:
        return []


def _ollama_chat(messages, model, options=None):
    import ollama
    client = ollama.Client(host=OLLAMA_HOST)
    opts = _clean_options(options)
    if opts:
        resp = client.chat(model=model, messages=messages, options=opts)
    else:
        resp = client.chat(model=model, messages=messages)
    return resp["message"]["content"]


def _api_chat(messages, options=None):
    import requests
    headers = {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}
    payload = {"model": API_MODEL, "messages": messages}
    if options:
        if options.get("temperature") is not None:
            payload["temperature"] = float(options["temperature"])
        if options.get("max_tokens") is not None:
            payload["max_tokens"] = int(options["max_tokens"])
    r = requests.post(f"{API_BASE}/chat/completions", headers=headers, json=payload, timeout=90)
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def chat(messages, model=None, options=None):
    model = model or OLLAMA_MODEL
    if API_PROVIDER and API_KEY:
        try:
            return _api_chat(messages, options=options)
        except Exception as e:
            print(f"[llm] API failed -> Ollama fallback: {e}")
    return _ollama_chat(messages, model, options=options)


def _ollama_stream(messages, model, options=None):
    import ollama
    client = ollama.Client(host=OLLAMA_HOST)
    opts = _clean_options(options)
    kwargs = {"model": model, "messages": messages, "stream": True}
    if opts:
        kwargs["options"] = opts
    for chunk in client.chat(**kwargs):
        piece = chunk.get("message", {}).get("content", "")
        if piece:
            yield piece


def _api_stream(messages, options=None):
    import requests
    import json as _json
    headers = {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}
    payload = {"model": API_MODEL, "messages": messages, "stream": True}
    if options:
        if options.get("temperature") is not None:
            payload["temperature"] = float(options["temperature"])
        if options.get("max_tokens") is not None:
            payload["max_tokens"] = int(options["max_tokens"])
    with requests.post(f"{API_BASE}/chat/completions", headers=headers,
                       json=payload, stream=True, timeout=120) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line:
                continue
            line = line.decode("utf-8", errors="ignore").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                return
            try:
                j = _json.loads(data)
                delta = j["choices"][0]["delta"].get("content", "")
                if delta:
                    yield delta
            except Exception:
                continue


def stream_chat(messages, model=None, options=None):
    model = model or OLLAMA_MODEL
    if API_PROVIDER and API_KEY:
        try:
            yield from _api_stream(messages, options=options)
            return
        except Exception as e:
            print(f"[llm] API stream failed -> Ollama fallback: {e}")
    yield from _ollama_stream(messages, model, options=options)