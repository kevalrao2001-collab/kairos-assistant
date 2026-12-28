"""Kairos user profile — kept for future use, not currently wired into the UI."""

import json
import threading
from pathlib import Path

PROFILE_PATH = Path("data") / "profile.json"
_lock = threading.Lock()

DEFAULT_PROFILE = {
    "name": None,
    "grade": None,
    "goal": None,
    "subjects": [],
    "weak_spots": [],
    "current_focus": None,
    "preferences": [],
    "notes": [],
    "mode": "study"
}


def load():
    with _lock:
        if not PROFILE_PATH.exists():
            return dict(DEFAULT_PROFILE)
        try:
            with open(PROFILE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            merged = dict(DEFAULT_PROFILE)
            merged.update(data)
            return merged
        except Exception as e:
            print(f"[profile] load failed: {e}")
            return dict(DEFAULT_PROFILE)


def save(profile):
    with _lock:
        PROFILE_PATH.parent.mkdir(exist_ok=True)
        with open(PROFILE_PATH, "w", encoding="utf-8") as f:
            json.dump(profile, f, indent=2, ensure_ascii=False)