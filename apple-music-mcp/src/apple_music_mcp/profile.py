"""Speichert, was in welche Playlist gehört – damit jeder neue Chat das weiss.

Datei: ~/.apple-music-mcp/profile.json (überschreibbar mit APPLE_MUSIC_MCP_PROFILE).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def _path() -> Path:
    p = os.environ.get("APPLE_MUSIC_MCP_PROFILE")
    return Path(p).expanduser() if p else Path.home() / ".apple-music-mcp" / "profile.json"


def load() -> dict[str, Any]:
    path = _path()
    if not path.exists():
        return {"taste_notes": "", "playlists": {}}
    data = json.loads(path.read_text("utf-8"))
    data.setdefault("taste_notes", "")
    data.setdefault("playlists", {})
    return data


def save(data: dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(path)
