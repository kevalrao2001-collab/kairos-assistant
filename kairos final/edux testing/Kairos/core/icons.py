from pathlib import Path

ASSETS_DIR = Path("assets")

KAIROS_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <circle cx="32" cy="32" r="31" fill="#0d1117" stroke="#58a6ff" stroke-width="2"/>
  <path d="M22 16 H42 V20 L34.5 32 L42 44 V48 H22 V44 L29.5 32 L22 20 Z"
        fill="none" stroke="#58a6ff" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>
  <path d="M24 18 H40 V20 L33.5 28 H30.5 Z" fill="#58a6ff" opacity="0.7"/>
  <path d="M30.5 36 H33.5 L40 44 V46 H24 V44 Z" fill="#58a6ff" opacity="0.4"/>
</svg>"""

USER_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <circle cx="32" cy="32" r="31" fill="#0d1117" stroke="#8b949e" stroke-width="2"/>
  <circle cx="32" cy="25" r="9" fill="#e6edf3"/>
  <path d="M15 53 C 15 42, 22 37, 32 37 C 42 37, 49 42, 49 53 Z" fill="#e6edf3"/>
</svg>"""


def ensure_assets():
    ASSETS_DIR.mkdir(exist_ok=True)
    k = ASSETS_DIR / "kairos.svg"
    u = ASSETS_DIR / "user.svg"
    if not k.exists():
        k.write_text(KAIROS_SVG, encoding="utf-8")
    if not u.exists():
        u.write_text(USER_SVG, encoding="utf-8")


def avatar_data_uri(path):
    p = Path(path)
    if not p.exists():
        return None
    import base64
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def user_avatar():
    return avatar_data_uri(ASSETS_DIR / "user.svg")


def kairos_avatar():
    return avatar_data_uri(ASSETS_DIR / "kairos.svg")