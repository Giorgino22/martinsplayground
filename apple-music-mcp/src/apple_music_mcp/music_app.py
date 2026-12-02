"""Steuerung der lokalen Music-App auf macOS über JXA (JavaScript for Automation).

Jede Funktion schickt ein kleines JXA-Skript an `osascript` und bekommt JSON zurück.
Track- und Playlist-IDs sind die `persistentID`s der Music-App (Hex-Strings).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

# Gemeinsamer JXA-Kopf: Argument-Parsing, Hilfsfunktionen.
_PRELUDE = r"""
function run(argv) {
  const args = JSON.parse(argv[0] || '{}');
  const Music = Application('Music');
  Music.includeStandardAdditions = false;

  function libraryPlaylist() { return Music.libraryPlaylists[0]; }

  function ownPlaylists() {
    return Music.userPlaylists().filter(p => {
      try { return p.specialKind() === 'none'; } catch (e) { return false; }
    });
  }

  function findPlaylist(ref) {
    if (!ref) throw new Error('Keine Playlist angegeben');
    let hits = Music.userPlaylists.whose({persistentID: ref})();
    if (hits.length === 0) hits = Music.userPlaylists.whose({name: ref})();
    hits = hits.filter(p => { try { return p.specialKind() === 'none'; } catch (e) { return false; } });
    if (hits.length === 0) throw new Error('Playlist nicht gefunden: ' + ref);
    if (hits.length > 1) throw new Error('Mehrere Playlists heissen "' + ref + '" – bitte persistentID verwenden');
    return hits[0];
  }

  function editablePlaylist(ref) {
    const pl = findPlaylist(ref);
    if (pl.smart()) throw new Error('"' + pl.name() + '" ist eine intelligente Playlist und kann nicht direkt bearbeitet werden');
    return pl;
  }

  function favoritedArray(tracks, n) {
    try { return tracks.favorited(); } catch (e) {}
    try { return tracks.loved(); } catch (e) {}
    return new Array(n).fill(false);
  }

  function safeArr(fn, n, fallback) {
    try { return fn(); } catch (e) { return new Array(n).fill(fallback); }
  }

  const result = (function () {
__BODY__
  })();
  return JSON.stringify(result === undefined ? null : result);
}
"""


class MusicAppError(RuntimeError):
    pass


async def _run_jxa(body: str, args: dict[str, Any] | None = None, timeout: float = 300) -> Any:
    script = _PRELUDE.replace("__BODY__", body)
    proc = await asyncio.create_subprocess_exec(
        "osascript", "-l", "JavaScript", "-e", script, json.dumps(args or {}),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise MusicAppError("Music-App hat nicht rechtzeitig geantwortet")
    if proc.returncode != 0:
        msg = err.decode("utf-8", "replace").strip()
        # osascript-Fehler sehen aus wie "execution error: Error: ... (-2700)"
        raise MusicAppError(msg or f"osascript exit {proc.returncode}")
    text = out.decode("utf-8", "replace").strip()
    return json.loads(text) if text else None


# --------------------------------------------------------------------------- lesen

async def library_snapshot() -> dict[str, Any]:
    """Alle Songs der Mediathek plus alle eigenen Playlists mit ihren Track-IDs."""
    body = r"""
    const t = libraryPlaylist().tracks;
    const ids = t.persistentID();
    const n = ids.length;
    const tracks = {
      id: ids,
      name: t.name(),
      artist: t.artist(),
      album: t.album(),
      genre: safeArr(() => t.genre(), n, ''),
      year: safeArr(() => t.year(), n, 0),
      duration: safeArr(() => t.duration(), n, 0),
      playedCount: safeArr(() => t.playedCount(), n, 0),
      dateAdded: safeArr(() => t.dateAdded(), n, null),
      favorited: favoritedArray(t, n),
      disliked: safeArr(() => t.disliked(), n, false),
    };
    const playlists = ownPlaylists().map(p => {
      let parent = null;
      try { parent = p.parent.name(); } catch (e) {}
      let desc = '';
      try { desc = p.description() || ''; } catch (e) {}
      return {
        id: p.persistentID(),
        name: p.name(),
        smart: p.smart(),
        folder: parent,
        description: desc,
        trackIds: p.tracks.persistentID(),
      };
    });
    return {tracks, playlists};
    """
    raw = await _run_jxa(body)
    cols = raw["tracks"]
    n = len(cols["id"])
    tracks = [
        {
            "id": cols["id"][i],
            "name": cols["name"][i],
            "artist": cols["artist"][i],
            "album": cols["album"][i],
            "genre": cols["genre"][i],
            "year": cols["year"][i] or None,
            "duration_s": round(cols["duration"][i] or 0),
            "plays": cols["playedCount"][i],
            "added": (cols["dateAdded"][i] or "")[:10] or None,
            "favorited": bool(cols["favorited"][i]),
            "disliked": bool(cols["disliked"][i]),
        }
        for i in range(n)
    ]
    return {"tracks": tracks, "playlists": raw["playlists"]}


# -------------------------------------------------------------------- schreiben

async def add_tracks_to_playlist(playlist: str, track_ids: list[str]) -> dict[str, Any]:
    body = r"""
    const pl = editablePlaylist(args.playlist);
    const existing = new Set(pl.tracks.persistentID());
    const lib = libraryPlaylist();
    const added = [], skipped = [], notFound = [];
    for (const id of args.ids) {
      if (existing.has(id)) { skipped.push(id); continue; }
      const hit = lib.tracks.whose({persistentID: id})();
      if (hit.length === 0) { notFound.push(id); continue; }
      Music.duplicate(hit[0], {to: pl});
      existing.add(id);
      added.push(id);
    }
    return {playlist: pl.name(), added, alreadyInPlaylist: skipped, notFound};
    """
    return await _run_jxa(body, {"playlist": playlist, "ids": track_ids})


async def remove_tracks_from_playlist(playlist: str, track_ids: list[str]) -> dict[str, Any]:
    # Löscht nur den Eintrag in der Playlist, nie den Song aus der Mediathek.
    body = r"""
    const pl = editablePlaylist(args.playlist);
    const removed = [], notInPlaylist = [];
    for (const id of args.ids) {
      const hit = pl.tracks.whose({persistentID: id})();
      if (hit.length === 0) { notInPlaylist.push(id); continue; }
      for (let i = hit.length - 1; i >= 0; i--) hit[i].delete();
      removed.push(id);
    }
    return {playlist: pl.name(), removed, notInPlaylist};
    """
    return await _run_jxa(body, {"playlist": playlist, "ids": track_ids})


async def create_playlist(name: str, description: str = "", folder: str | None = None) -> dict[str, Any]:
    body = r"""
    const props = {name: args.name};
    const pl = Music.make({new: 'userPlaylist', withProperties: props});
    if (args.folder) {
      const f = Music.folderPlaylists.whose({name: args.folder})();
      if (f.length === 0) throw new Error('Playlist erstellt, aber Ordner nicht gefunden: ' + args.folder);
      Music.move(pl, {to: f[0]});
    }
    if (args.description) { try { pl.description = args.description; } catch (e) {} }
    return {id: pl.persistentID(), name: pl.name()};
    """
    return await _run_jxa(body, {"name": name, "description": description, "folder": folder})


async def set_favorite(track_ids: list[str], favorited: bool) -> dict[str, Any]:
    body = r"""
    const lib = libraryPlaylist();
    const done = [], notFound = [];
    for (const id of args.ids) {
      const hit = lib.tracks.whose({persistentID: id})();
      if (hit.length === 0) { notFound.push(id); continue; }
      try { hit[0].favorited = args.value; } catch (e) { hit[0].loved = args.value; }
      done.push(id);
    }
    return {updated: done, notFound};
    """
    return await _run_jxa(body, {"ids": track_ids, "value": favorited})


async def play_track(track_id: str) -> dict[str, Any]:
    body = r"""
    const hit = libraryPlaylist().tracks.whose({persistentID: args.id})();
    if (hit.length === 0) throw new Error('Song nicht gefunden');
    Music.play(hit[0]);
    return {playing: hit[0].name() + ' – ' + hit[0].artist()};
    """
    return await _run_jxa(body, {"id": track_id})


async def open_url(url: str) -> None:
    proc = await asyncio.create_subprocess_exec("open", url)
    await proc.wait()
