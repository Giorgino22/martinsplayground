# Apple Music MCP

Gibt Claude (Claude Desktop auf dem Mac) Zugriff auf deine **Apple-Music-Mediathek** und den
**ganzen Apple-Music-Katalog**. Die App selbst entscheidet nichts. Sie stellt nur Werkzeuge
bereit. Was in welche Playlist gehört, entscheidet Claude im Chat zusammen mit dir.

Beispiele, was du im Chat sagen kannst:

- *"Welche meiner Favoriten sind noch in keiner Playlist? Mach mir Vorschläge, wohin sie gehören."*
- *"Such mir 20 Songs im Stil von Backflip, die ich noch nicht habe, und pack sie in eine Vorschlags-Playlist."*
- *"Schmeiss aus Chill alles raus, was eigentlich nicht chillig ist."*
- *"Was gibt es von Pitbull, das ich noch nicht kenne und das Backflip-würdig wäre?"*

## Was es kann

| Bereich | Tools |
|---|---|
| Profil | `get_profile`, `set_playlist_rule`, `update_taste_notes`: speichert, was jede Playlist bedeutet und ob sie **kuratiert** ist (nur die besten Songs). Liegt in `~/.apple-music-mcp/profile.json`, so weiss es jeder neue Chat. |
| Mediathek | `list_playlists`, `get_playlist_tracks`, `search_library`, `list_favorites` (auch "nur unsortierte"), `library_stats` |
| Ändern | `add_tracks_to_playlist`, `remove_tracks_from_playlist`, `create_playlist`, `set_favorite`, `play_track` |
| Katalog | `search_catalog`, `get_artist_songs`, `get_album_songs`, `open_in_music`. Treffer zeigen an, ob ein Song schon in deiner Mediathek bzw. in welchen Playlists er ist. |
| Katalog → Playlist | `add_catalog_songs_to_library`, `add_catalog_songs_to_playlist`, `get_personal_recommendations`. Dafür braucht es die Apple Music API (siehe Schritt 4). |

Claude zeigt dir vor jeder Änderung den Vorschlag und wartet auf dein OK.

## Einrichtung (Mac)

### 1. Voraussetzungen

- macOS mit der **Music-App** und aktiver Mediathek-Synchronisierung
- [Claude Desktop](https://claude.ai/download)
- `uv` installieren (Terminal):
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

### 2. Repo holen

```bash
cd ~
git clone https://github.com/giorgino22/martinsplayground.git
cd martinsplayground/apple-music-mcp
uv sync
which uv          # Pfad merken, z. B. /Users/martin/.local/bin/uv
pwd               # Pfad merken
```

### 3. In Claude Desktop eintragen

Claude Desktop → *Einstellungen → Entwickler → Konfiguration bearbeiten*. Die Datei heisst
`~/Library/Application Support/Claude/claude_desktop_config.json`. Dort Folgendes eintragen und
die Pfade aus Schritt 2 einsetzen:

```json
{
  "mcpServers": {
    "apple-music": {
      "command": "/Users/martin/.local/bin/uv",
      "args": ["run", "--directory", "/Users/martin/martinsplayground/apple-music-mcp", "apple-music-mcp"],
      "env": {
        "APPLE_MUSIC_STOREFRONT": "ch"
      }
    }
  }
}
```

Danach Claude Desktop komplett beenden (⌘Q) und neu starten. Beim ersten Zugriff fragt macOS:
*"Claude möchte Music steuern"*. Bitte **erlauben**. Falls du versehentlich abgelehnt hast:
*Systemeinstellungen → Datenschutz & Sicherheit → Automation → Claude → Music* einschalten.

Damit funktioniert bereits alles mit deiner Mediathek sowie die Suche im ganzen Katalog.
Katalog-Songs, die noch nicht in deiner Mediathek sind, kann Claude dann aber nur in der
Music-App **öffnen** (`open_in_music`). Mit "+" fügst du sie selbst hinzu, danach kann Claude
sie einsortieren.

### 4. Optional: Katalog-Songs direkt hinzufügen (Apple Music API)

Damit Claude neue Songs aus dem Katalog **direkt** in Playlists legen kann (z. B. eine ganze
Vorschlags-Playlist füllen), braucht es die offizielle Apple Music API. Das setzt eine
Mitgliedschaft im **Apple Developer Program** voraus (99 $/Jahr).

1. Auf [developer.apple.com](https://developer.apple.com/account) → *Certificates, IDs & Profiles*:
   - *Identifiers* → **+** → *Media IDs* → eine ID anlegen (z. B. `media.ch.odermatts.claude`).
   - *Keys* → **+** → Namen geben, **MusicKit** anhaken, mit der Media ID verbinden, speichern und
     die `.p8`-Datei herunterladen. Die **Key ID** und deine **Team ID** (oben rechts) notieren.
2. Developer Token erzeugen (gültig 6 Monate):
   ```bash
   uv run --extra token python tools/make_developer_token.py \
       --team-id DEINETEAMID --key-id DEINEKEYID --key ~/Downloads/AuthKey_DEINEKEYID.p8
   ```
3. User Token holen:
   ```bash
   cd tools && python3 -m http.server 8765
   ```
   Im Browser `http://localhost:8765/user_token.html` öffnen, den Developer Token einfügen,
   anmelden und den angezeigten User Token kopieren.
4. Beide Tokens in der Claude-Desktop-Konfiguration bei `env` ergänzen:
   ```json
   "env": {
     "APPLE_MUSIC_STOREFRONT": "ch",
     "APPLE_MUSIC_DEVELOPER_TOKEN": "eyJ…",
     "APPLE_MUSIC_USER_TOKEN": "…"
   }
   ```
   Die Tokens sind geheim. Nicht ins Repo committen. Nach ca. 6 Monaten Schritt 2 und 3 wiederholen.

## Erster Chat

Am besten so starten:

> Lies meine Playlists. Ich erkläre dir jetzt, was in jede gehört, speichere dir das.
> Backflip: nur die ultimativen Party-/Hype-Banger (Akon, Pitbull, …), nicht einfach jeder Party-Song. …

Danach z. B.: *"Geh meine unsortierten Favoriten durch und schlag mir vor, was wohin gehört.
Sei bei kuratierten Playlists sehr streng."*

## Hinweise

- Songs werden nur aus **Playlists** entfernt, nie aus der Mediathek.
- Intelligente Playlists können nicht bearbeitet werden.
- Grosse Mediatheken brauchen beim ersten Einlesen ein paar Sekunden. Danach liegt alles 5 Minuten
  im Cache. Wenn du selbst in der Music-App etwas änderst, sag Claude "lies die Mediathek neu ein".
- Claude hört die Songs nicht an. Es kennt aber die meisten Songs und orientiert sich an deinen
  Beschreibungen und an den Songs, die schon in einer Playlist sind.
