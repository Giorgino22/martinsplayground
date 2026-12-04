"""Erzeugt einen Apple Music Developer Token (gültig max. ~6 Monate).

Aufruf:
  uv run --extra token python tools/make_developer_token.py \
      --team-id ABCDE12345 --key-id XYZ987ABCD --key ~/Downloads/AuthKey_XYZ987ABCD.p8
"""

import argparse
import time
from pathlib import Path

import jwt

ap = argparse.ArgumentParser()
ap.add_argument("--team-id", required=True)
ap.add_argument("--key-id", required=True)
ap.add_argument("--key", required=True, help="Pfad zur .p8-Datei")
ap.add_argument("--days", type=int, default=180)
a = ap.parse_args()

now = int(time.time())
token = jwt.encode(
    {"iss": a.team_id, "iat": now, "exp": now + min(a.days, 180) * 86400},
    Path(a.key).expanduser().read_text(),
    algorithm="ES256",
    headers={"kid": a.key_id},
)
print(token)
