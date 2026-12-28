from pathlib import Path


def extract_pdf_text(path, max_chars=8000):
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    chunks = []
    for page in reader.pages:
        try:
            chunks.append(page.extract_text() or "")
        except Exception:
            chunks.append("")
    text = "\n".join(chunks)
    return text[:max_chars] if max_chars else text


def fetch_url_text(url, max_chars=8000):
    import requests
    from bs4 import BeautifulSoup
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
        tag.decompose()
    text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
    return text[:max_chars]


def _find_vision_model():
    try:
        import ollama
        data = ollama.list()
        models = [m.get("name") or m.get("model") or "" for m in data.get("models", [])]
        for m in models:
            low = m.lower()
            if any(k in low for k in ("llava", "vision", "qwen-vl", "minicpm-v", "bakllava", "moondream")):
                return m
        return None
    except Exception:
        return None


def _shrink_image(path, max_dim=512):
    try:
        from PIL import Image
        import tempfile
        img = Image.open(path)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        w, h = img.size
        if max(w, h) > max_dim:
            ratio = max_dim / max(w, h)
            img = img.resize((int(w * ratio), int(h * ratio)), Image.LANCZOS)
        out = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
        img.save(out.name, "JPEG", quality=85)
        return out.name
    except Exception:
        return path


def describe_image(path):
    path = str(path)
    try:
        import ollama
        from pathlib import Path as _P

        p = _P(path)
        if not p.exists():
            return f"[Image: {p.name}] - file not found"

        vision = _find_vision_model()
        if not vision:
            return f"[Image attached: {p.name}. No vision model installed - run `ollama pull llava`.]"

        shrunk = _shrink_image(path)
        with open(shrunk, "rb") as f:
            img_bytes = f.read()

        resp = ollama.chat(
            model=vision,
            messages=[{
                "role": "user",
                "content": "Describe this image in 2-3 short sentences. Focus on what's visible.",
                "images": [img_bytes],
            }],
        )
        text = resp.get("message", {}).get("content", "").strip()
        return text or f"[Image: {p.name}] - empty description"
    except Exception as e:
        return f"[Image: {p.name}] - could not process: {type(e).__name__}: {e}"