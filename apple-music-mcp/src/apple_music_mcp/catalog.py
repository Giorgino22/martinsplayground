"""Zugriff auf den ganzen Apple-Music-Katalog.

* Suche/Lookup laufen über die öffentliche iTunes Search API – ohne Login.
  Deren `trackId` ist identisch mit der Apple-Music-Katalog-ID eines Songs.
* Songs zur Mediathek bzw. zu Playlists hinzufügen geht nur über die offizielle
  Apple Music API. Dafür braucht es zwei Tokens (siehe README):
  APPLE_MUSIC_DEVELOPER_TOKEN und APPLE_MUSIC_USER_TOKEN.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

ITUNES = "https://itunes.apple.com"
AM_API = "https://api.music.apple.com/v1"


def storefront() -> str:
    return os.environ.get("APPLE_MUSIC_STOREFRONT", "ch").lower()


def _song(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "catalog_id": str(item.get("trackId")),
        "name": item.get("trackName"),
        "artist": item.get("artistName"),
        "artist_id": item.get("artistId"),
        "album": item.get("collectionName"),
        "genre": item.get("primaryGenreName"),
        "year": (item.get("releaseDate") or "")[:4] or None,
        "duration_s": round((item.get("trackTimeMillis") or 0) / 1000),
        "explicit": item.get("trackExplicitness") == "explicit",
        "url": item.get("trackViewUrl"),
    }


async def _itunes(path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    params = {"country": storefront(), **params}
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{ITUNES}/{path}", params=params)
        r.raise_for_status()
        return r.json().get("results", [])


async def search(term: str, entity: str = "song", limit: int = 25) -> list[dict[str, Any]]:
    entity_map = {"song": "song", "artist": "musicArtist", "album": "album"}
    results = await _itunes("search", {
        "term": term, "media": "music", "entity": entity_map.get(entity, "song"), "limit": min(limit, 200),
    })
    if entity == "artist":
        return [{"artist_id": r.get("artistId"), "name": r.get("artistName"),
                 "genre": r.get("primaryGenreName")} for r in results]
    if entity == "album":
        return [{"album_id": r.get("collectionId"), "name": r.get("collectionName"),
                 "artist": r.get("artistName"), "year": (r.get("releaseDate") or "")[:4],
                 "tracks": r.get("trackCount"), "genre": r.get("primaryGenreName")} for r in results]
    return [_song(r) for r in results if r.get("wrapperType") == "track"]


async def lookup_songs(ids: list[str]) -> list[dict[str, Any]]:
    if not ids:
        return []
    results = await _itunes("lookup", {"id": ",".join(ids)})
    return [_song(r) for r in results if r.get("wrapperType") == "track"]


async def artist_songs(artist_id: str, limit: int = 50) -> list[dict[str, Any]]:
    results = await _itunes("lookup", {"id": artist_id, "entity": "song", "limit": min(limit, 200)})
    return [_song(r) for r in results if r.get("wrapperType") == "track"]


async def album_songs(album_id: str) -> list[dict[str, Any]]:
    results = await _itunes("lookup", {"id": album_id, "entity": "song"})
    return [_song(r) for r in results if r.get("wrapperType") == "track"]


# ----------------------------------------------------------- Apple Music API

def api_configured() -> bool:
    return bool(os.environ.get("APPLE_MUSIC_DEVELOPER_TOKEN") and os.environ.get("APPLE_MUSIC_USER_TOKEN"))


class AppleMusicApiError(RuntimeError):
    pass


def _headers() -> dict[str, str]:
    if not api_configured():
        raise AppleMusicApiError(
            "Apple Music API nicht eingerichtet (APPLE_MUSIC_DEVELOPER_TOKEN / APPLE_MUSIC_USER_TOKEN fehlen). "
            "Ohne Tokens kann ich Katalog-Songs nur in der Music-App öffnen (open_in_music)."
        )
    return {
        "Authorization": f"Bearer {os.environ['APPLE_MUSIC_DEVELOPER_TOKEN']}",
        "Music-User-Token": os.environ["APPLE_MUSIC_USER_TOKEN"],
    }


async def _api(method: str, path: str, **kw: Any) -> Any:
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.request(method, f"{AM_API}{path}", headers=_headers(), **kw)
    if r.status_code >= 400:
        raise AppleMusicApiError(f"Apple Music API {r.status_code}: {r.text[:300]}")
    return r.json() if r.content else None


async def add_to_library(catalog_ids: list[str]) -> None:
    await _api("POST", "/me/library", params={"ids[songs]": ",".join(catalog_ids)})


async def library_playlists() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    path: str | None = "/me/library/playlists?limit=100"
    while path:
        data = await _api("GET", path)
        for p in data.get("data", []):
            attr = p.get("attributes", {})
            out.append({"api_id": p["id"], "name": attr.get("name"), "can_edit": attr.get("canEdit")})
        nxt = data.get("next")
        path = nxt[len("/v1"):] if nxt and nxt.startswith("/v1") else nxt
    return out


async def add_to_playlist(api_playlist_id: str, catalog_ids: list[str]) -> None:
    body = {"data": [{"id": i, "type": "songs"} for i in catalog_ids]}
    await _api("POST", f"/me/library/playlists/{api_playlist_id}/tracks", json=body)


async def recommendations(limit: int = 10) -> list[dict[str, Any]]:
    data = await _api("GET", "/me/recommendations", params={"limit": limit})
    out = []
    for rec in data.get("data", []):
        title = rec.get("attributes", {}).get("title", {}).get("stringForDisplay")
        items = rec.get("relationships", {}).get("contents", {}).get("data", [])
        out.append({
            "title": title,
            "items": [{"type": i.get("type"), "id": i.get("id"),
                       "name": i.get("attributes", {}).get("name"),
                       "artist": i.get("attributes", {}).get("artistName")} for i in items],
        })
    return out
