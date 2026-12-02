"""MCP-Server: gibt Claude Zugriff auf die eigene Apple-Music-Mediathek (über die
Music-App auf dem Mac) und auf den ganzen Apple-Music-Katalog.

Der Server trifft keine Musik-Entscheidungen – er stellt nur Werkzeuge bereit.
Was wohin gehört, entscheidet Claude im Chat zusammen mit dir.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from mcp.server.fastmcp import FastMCP

from . import catalog, music_app, profile

INSTRUCTIONS = """
Du hilfst dem Nutzer, seine Apple-Music-Mediathek zu kuratieren. Antworte in der Sprache des Nutzers.

Grundsätze:
- Die eigenen, kuratierten Playlists (curated=true im Profil) sind heilig: Dort gehören nur die
  absolut besten Songs rein, die exakt zur Beschreibung passen – lieber zu streng als zu locker.
  Beispiel: "Backflip" = ultimative Party-/Hype-Banger (Akon, Pitbull, …), nicht einfach jeder Party-Song.
  Ein Song, der nur "ganz okay" passt, kommt nicht rein. Wenn unsicher: nachfragen statt hinzufügen.
- Lies zu Beginn mit get_profile, was jede Playlist bedeuten soll. Fehlt eine Beschreibung,
  frag den Nutzer und speichere sie mit set_playlist_rule.
- Vor jeder Änderung (hinzufügen, entfernen, neue Playlist) zeigst du dem Nutzer den Vorschlag
  (Song – Artist → Playlist, kurz begründet) und wartest auf sein OK. Ausnahme: der Nutzer sagt
  ausdrücklich, dass du direkt machen sollst.
- Neue Songs aus dem Katalog: Für Vorschläge lieber eine eigene Vorschlags-Playlist anlegen
  (z. B. "Vorschläge – Backflip"), aus der der Nutzer die guten Songs selbst übernimmt – ausser
  er will es anders.
- Songs, die der Nutzer nicht mag (disliked) oder schon abgelehnt hat, schlägst du nicht vor.
- Neue Erkenntnisse über den Geschmack des Nutzers hältst du mit update_taste_notes fest.
""".strip()

mcp = FastMCP("apple-music", instructions=INSTRUCTIONS)

# --------------------------------------------------------------- Snapshot-Cache

_CACHE_TTL = 300
_cache: dict[str, Any] = {"at": 0.0, "data": None}
_lock = asyncio.Lock()


async def _snapshot(force: bool = False) -> dict[str, Any]:
    async with _lock:
        if force or _cache["data"] is None or time.time() - _cache["at"] > _CACHE_TTL:
            _cache["data"] = await music_app.library_snapshot()
            _cache["at"] = time.time()
        return _cache["data"]


def _invalidate() -> None:
    _cache["data"] = None


def _membership(snap: dict[str, Any]) -> dict[str, list[str]]:
    m: dict[str, list[str]] = {}
    for p in snap["playlists"]:
        for tid in p["trackIds"]:
            m.setdefault(tid, []).append(p["name"])
    return m


def _curated_names(snap: dict[str, Any]) -> set[str]:
    rules = profile.load()["playlists"]
    return {p["name"] for p in snap["playlists"] if rules.get(p["name"], {}).get("curated")}


def _track_view(t: dict[str, Any], playlists: list[str] | None = None) -> dict[str, Any]:
    out = {k: t[k] for k in ("id", "name", "artist", "album", "genre", "year", "plays", "added") if t.get(k)}
    if t.get("favorited"):
        out["favorited"] = True
    if t.get("disliked"):
        out["disliked"] = True
    if playlists is not None:
        out["playlists"] = playlists
    return out


def _norm(s: str | None) -> str:
    s = (s or "").lower()
    s = re.sub(r"[\(\[].*?[\)\]]", "", s)          # (feat. …), [Remastered] …
    s = re.sub(r"\s-\s.*$", "", s)                  # " - Radio Edit"
    return re.sub(r"[^a-z0-9]+", "", s)


def _same_song(a_name: str, a_artist: str, b_name: str, b_artist: str) -> bool:
    if _norm(a_name) != _norm(b_name):
        return False
    aa, ba = _norm(a_artist), _norm(b_artist)
    return bool(aa and ba and (aa in ba or ba in aa))


def _find_playlist(snap: dict[str, Any], ref: str) -> dict[str, Any]:
    hits = [p for p in snap["playlists"] if p["id"] == ref] or [p for p in snap["playlists"] if p["name"] == ref]
    if not hits:
        lower = [p for p in snap["playlists"] if p["name"].lower() == ref.lower()]
        hits = lower
    if not hits:
        raise ValueError(f"Playlist nicht gefunden: {ref}")
    if len(hits) > 1:
        raise ValueError(f"Mehrere Playlists heissen '{ref}', bitte die ID verwenden: {[p['id'] for p in hits]}")
    return hits[0]


# ================================================================ Profil / Regeln

@mcp.tool()
async def get_profile() -> dict[str, Any]:
    """Gespeicherte Geschmacks-Notizen und die Regeln/Beschreibungen jeder Playlist
    (was gehört rein, ist sie kuratiert). Zu Beginn jedes Gesprächs lesen."""
    return profile.load()


@mcp.tool()
async def set_playlist_rule(playlist: str, description: str, curated: bool = True) -> dict[str, Any]:
    """Speichert, was in eine Playlist gehört.

    description: Was rein gehört und was nicht, möglichst konkret (Stimmung, Beispiele, Ausschlüsse).
    curated: True = eigene, streng kuratierte Playlist (nur die besten Songs). False = allgemeine
             Sammel-Playlist / nicht vom Nutzer gepflegt.
    """
    data = profile.load()
    data["playlists"][playlist] = {"description": description, "curated": curated}
    profile.save(data)
    return {"saved": playlist}


@mcp.tool()
async def delete_playlist_rule(playlist: str) -> dict[str, Any]:
    """Entfernt die gespeicherte Regel einer Playlist."""
    data = profile.load()
    removed = data["playlists"].pop(playlist, None) is not None
    profile.save(data)
    return {"removed": removed}


@mcp.tool()
async def update_taste_notes(notes: str) -> dict[str, Any]:
    """Überschreibt die allgemeinen Notizen zum Musikgeschmack des Nutzers (Lieblings-Artists,
    No-Gos, abgelehnte Vorschläge …). Vorher get_profile lesen und bestehende Notizen übernehmen."""
    data = profile.load()
    data["taste_notes"] = notes
    profile.save(data)
    return {"saved": True}


# ================================================================== Mediathek

@mcp.tool()
async def refresh_library() -> dict[str, Any]:
    """Liest die Mediathek neu ein (z. B. nachdem der Nutzer selbst etwas geändert hat)."""
    snap = await _snapshot(force=True)
    return {"tracks": len(snap["tracks"]), "playlists": len(snap["playlists"])}


@mcp.tool()
async def list_playlists() -> list[dict[str, Any]]:
    """Alle eigenen Playlists mit Anzahl Songs, Ordner und gespeicherter Regel."""
    snap = await _snapshot()
    rules = profile.load()["playlists"]
    out = []
    for p in snap["playlists"]:
        item = {"id": p["id"], "name": p["name"], "tracks": len(p["trackIds"])}
        if p["smart"]:
            item["smart"] = True
        if p["folder"]:
            item["folder"] = p["folder"]
        if p["description"]:
            item["apple_description"] = p["description"]
        if p["name"] in rules:
            item["rule"] = rules[p["name"]]
        out.append(item)
    return out


@mcp.tool()
async def get_playlist_tracks(playlist: str, offset: int = 0, limit: int = 300) -> dict[str, Any]:
    """Songs einer Playlist (Name oder ID). Nützlich, um den Charakter einer Playlist zu verstehen."""
    snap = await _snapshot()
    p = _find_playlist(snap, playlist)
    by_id = {t["id"]: t for t in snap["tracks"]}
    ids = p["trackIds"]
    tracks = [_track_view(by_id[i]) for i in ids[offset:offset + limit] if i in by_id]
    return {"playlist": p["name"], "total": len(ids), "offset": offset, "tracks": tracks}


@mcp.tool()
async def search_library(query: str, limit: int = 50) -> list[dict[str, Any]]:
    """Sucht in der eigenen Mediathek (Titel, Artist, Album, Genre). Mehrere Wörter = alle müssen passen."""
    snap = await _snapshot()
    member = _membership(snap)
    words = [w.lower() for w in query.split()]
    hits = []
    for t in snap["tracks"]:
        hay = f"{t['name']} {t['artist']} {t['album']} {t['genre']}".lower()
        if all(w in hay for w in words):
            hits.append(_track_view(t, member.get(t["id"], [])))
            if len(hits) >= limit:
                break
    return hits


@mcp.tool()
async def list_favorites(
    only_unsorted: bool = False,
    unsorted_means: str = "curated",
    sort: str = "added_desc",
    offset: int = 0,
    limit: int = 200,
) -> dict[str, Any]:
    """Favoriten (♥) der Mediathek, jeweils mit den Playlists, in denen sie schon sind.

    only_unsorted: nur Favoriten, die noch in keiner Playlist sind.
    unsorted_means: "curated" = in keiner kuratierten Playlist (laut Profil; falls keine definiert,
                    wie "any"), "any" = in überhaupt keiner eigenen Playlist.
    sort: "added_desc" (neueste zuerst), "plays_desc", "artist".
    """
    snap = await _snapshot()
    member = _membership(snap)
    curated = _curated_names(snap) if unsorted_means == "curated" else set()
    favs = [t for t in snap["tracks"] if t["favorited"]]
    if only_unsorted:
        if curated:
            favs = [t for t in favs if not (set(member.get(t["id"], [])) & curated)]
        else:
            favs = [t for t in favs if not member.get(t["id"])]
    if sort == "plays_desc":
        favs.sort(key=lambda t: t["plays"] or 0, reverse=True)
    elif sort == "artist":
        favs.sort(key=lambda t: ((t["artist"] or "").lower(), (t["name"] or "").lower()))
    else:
        favs.sort(key=lambda t: t["added"] or "", reverse=True)
    page = favs[offset:offset + limit]
    return {"total": len(favs), "offset": offset,
            "tracks": [_track_view(t, member.get(t["id"], [])) for t in page]}


@mcp.tool()
async def library_stats() -> dict[str, Any]:
    """Überblick: Anzahl Songs, Favoriten, unsortierte Favoriten, Top-Artists und -Genres."""
    snap = await _snapshot()
    member = _membership(snap)
    curated = _curated_names(snap)
    favs = [t for t in snap["tracks"] if t["favorited"]]
    unsorted = [t for t in favs if not (set(member.get(t["id"], [])) & curated if curated else member.get(t["id"]))]

    def top(key: str, items: list[dict[str, Any]], n: int = 15) -> list[tuple[str, int]]:
        counts: dict[str, int] = {}
        for t in items:
            if t.get(key):
                counts[t[key]] = counts.get(t[key], 0) + 1
        return sorted(counts.items(), key=lambda kv: -kv[1])[:n]

    return {
        "songs": len(snap["tracks"]),
        "favorites": len(favs),
        "favorites_unsorted": len(unsorted),
        "curated_playlists": sorted(curated),
        "playlists": len(snap["playlists"]),
        "top_artists_in_favorites": top("artist", favs),
        "top_genres_in_favorites": top("genre", favs),
    }


@mcp.tool()
async def add_tracks_to_playlist(playlist: str, track_ids: list[str]) -> dict[str, Any]:
    """Fügt Songs aus der Mediathek (IDs aus list_favorites/search_library) zu einer Playlist hinzu.
    Songs, die schon drin sind, werden übersprungen. Nur nach OK des Nutzers verwenden."""
    try:
        res = await music_app.add_tracks_to_playlist(playlist, track_ids)
    finally:
        _invalidate()
    return res


@mcp.tool()
async def remove_tracks_from_playlist(playlist: str, track_ids: list[str]) -> dict[str, Any]:
    """Entfernt Songs aus einer Playlist (nicht aus der Mediathek). Nur nach OK des Nutzers."""
    try:
        res = await music_app.remove_tracks_from_playlist(playlist, track_ids)
    finally:
        _invalidate()
    return res


@mcp.tool()
async def create_playlist(name: str, description: str = "", folder: str | None = None) -> dict[str, Any]:
    """Erstellt eine neue, leere Playlist (optional in einem bestehenden Playlist-Ordner)."""
    try:
        res = await music_app.create_playlist(name, description, folder)
    finally:
        _invalidate()
    return res


@mcp.tool()
async def set_favorite(track_ids: list[str], favorited: bool = True) -> dict[str, Any]:
    """Setzt oder entfernt das Favoriten-Herz bei Songs der Mediathek."""
    try:
        res = await music_app.set_favorite(track_ids, favorited)
    finally:
        _invalidate()
    return res


@mcp.tool()
async def play_track(track_id: str) -> dict[str, Any]:
    """Spielt einen Song aus der Mediathek in der Music-App ab."""
    return await music_app.play_track(track_id)


# ================================================================= Katalog

@mcp.tool()
async def search_catalog(term: str, entity: str = "song", limit: int = 25) -> list[dict[str, Any]]:
    """Sucht im ganzen Apple-Music-Katalog. entity: "song", "artist" oder "album".
    Gefundene Songs werden markiert, wenn sie schon in der Mediathek sind."""
    results = await catalog.search(term, entity, limit)
    if entity == "song":
        await _mark_in_library(results)
    return results


@mcp.tool()
async def get_artist_songs(artist_id: str, limit: int = 50) -> list[dict[str, Any]]:
    """Songs eines Artists aus dem Katalog (artist_id aus search_catalog)."""
    results = await catalog.artist_songs(artist_id, limit)
    await _mark_in_library(results)
    return results


@mcp.tool()
async def get_album_songs(album_id: str) -> list[dict[str, Any]]:
    """Alle Songs eines Albums aus dem Katalog."""
    results = await catalog.album_songs(album_id)
    await _mark_in_library(results)
    return results


async def _mark_in_library(songs: list[dict[str, Any]]) -> None:
    try:
        snap = await _snapshot()
    except Exception:
        return
    member = _membership(snap)
    index: dict[str, list[dict[str, Any]]] = {}
    for t in snap["tracks"]:
        index.setdefault(_norm(t["name"]), []).append(t)
    for s in songs:
        for t in index.get(_norm(s["name"]), []):
            if _same_song(s["name"], s["artist"], t["name"], t["artist"]):
                s["in_library"] = {"id": t["id"], "favorited": t["favorited"],
                                   "playlists": member.get(t["id"], [])}
                break


@mcp.tool()
async def open_in_music(catalog_id: str) -> dict[str, Any]:
    """Öffnet einen Katalog-Song in der Music-App (zum Anhören / manuell Hinzufügen)."""
    songs = await catalog.lookup_songs([catalog_id])
    if not songs or not songs[0].get("url"):
        raise ValueError("Song nicht gefunden")
    url = songs[0]["url"].replace("https://", "music://", 1)
    await music_app.open_url(url)
    return {"opened": f"{songs[0]['name']} – {songs[0]['artist']}"}


@mcp.tool()
async def catalog_write_status() -> dict[str, Any]:
    """Zeigt, ob Katalog-Songs direkt hinzugefügt werden können (Apple Music API eingerichtet)."""
    return {"apple_music_api": catalog.api_configured(), "storefront": catalog.storefront()}


@mcp.tool()
async def add_catalog_songs_to_library(catalog_ids: list[str]) -> dict[str, Any]:
    """Fügt Katalog-Songs zur Mediathek hinzu (braucht Apple Music API Tokens)."""
    await catalog.add_to_library(catalog_ids)
    _invalidate()
    return {"added_to_library": catalog_ids,
            "note": "Bis die Songs in der Music-App auftauchen, kann es einige Sekunden dauern."}


@mcp.tool()
async def add_catalog_songs_to_playlist(playlist: str, catalog_ids: list[str]) -> dict[str, Any]:
    """Fügt Songs aus dem Katalog direkt zu einer Playlist hinzu (und damit zur Mediathek).
    Songs, die schon in der Playlist sind, werden übersprungen. Braucht Apple Music API Tokens.
    Nur nach OK des Nutzers verwenden."""
    snap = await _snapshot(force=True)
    target = _find_playlist(snap, playlist)
    by_id = {t["id"]: t for t in snap["tracks"]}
    in_pl = [by_id[i] for i in target["trackIds"] if i in by_id]

    songs = {s["catalog_id"]: s for s in await catalog.lookup_songs(catalog_ids)}
    todo, skipped, unknown = [], [], []
    for cid in catalog_ids:
        s = songs.get(cid)
        if not s:
            unknown.append(cid)
        elif any(_same_song(s["name"], s["artist"], t["name"], t["artist"]) for t in in_pl):
            skipped.append(f"{s['name']} – {s['artist']}")
        else:
            todo.append(cid)
    result: dict[str, Any] = {"playlist": target["name"], "already_in_playlist": skipped, "unknown_ids": unknown}
    if not todo:
        result["added"] = []
        return result

    # 1. Versuch: direkt über die API in die Playlist.
    try:
        api_pls = [p for p in await catalog.library_playlists() if p["name"] == target["name"]]
        if len(api_pls) == 1 and api_pls[0].get("can_edit") is not False:
            await catalog.add_to_playlist(api_pls[0]["api_id"], todo)
            _invalidate()
            result["added"] = [f"{songs[c]['name']} – {songs[c]['artist']}" for c in todo]
            result["via"] = "apple_music_api"
            return result
    except catalog.AppleMusicApiError as e:
        if not catalog.api_configured():
            raise
        result["api_playlist_error"] = str(e)

    # 2. Fallback: in die Mediathek, warten bis die Music-App sie kennt, dann lokal einfügen.
    await catalog.add_to_library(todo)
    pending = {c: songs[c] for c in todo}
    found: dict[str, str] = {}
    for _ in range(12):
        await asyncio.sleep(5)
        snap = await _snapshot(force=True)
        for c, s in list(pending.items()):
            for t in snap["tracks"]:
                if _same_song(s["name"], s["artist"], t["name"], t["artist"]):
                    found[c] = t["id"]
                    pending.pop(c)
                    break
        if not pending:
            break
    if found:
        await music_app.add_tracks_to_playlist(target["id"], list(found.values()))
    _invalidate()
    result["added"] = [f"{songs[c]['name']} – {songs[c]['artist']}" for c in found]
    result["via"] = "library_then_music_app"
    if pending:
        result["added_to_library_but_not_yet_synced"] = [f"{s['name']} – {s['artist']}" for s in pending.values()]
        result["hint"] = "Etwas später nochmals versuchen – iCloud-Sync dauert manchmal."
    return result


@mcp.tool()
async def get_personal_recommendations(limit: int = 10) -> list[dict[str, Any]]:
    """Persönliche Empfehlungen von Apple Music ("Für dich"). Braucht Apple Music API Tokens."""
    return await catalog.recommendations(limit)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
