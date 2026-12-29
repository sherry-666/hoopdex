"""Read-only, credential-free handoff from Hoopedia to the offline Tactical Lab."""
import argparse
import json
import re
from pathlib import Path

from ballstats import db


def game_bundle(conn, game_id: str) -> dict:
    if not re.fullmatch(r"[0-9]{10}", game_id):
        raise ValueError("Expected a ten-digit NBA game ID")
    rows = conn.execute("""
        SELECT DISTINCT ON (endpoint) endpoint, body
        FROM raw.raw_response
        WHERE endpoint IN ('PlayByPlayV3', 'BoxScoreTraditionalV3')
          AND status='ok' AND params->>'game_id'=%s AND body IS NOT NULL
        ORDER BY endpoint, fetched_at DESC
    """, (game_id,))
    data = dict(rows)
    if len(data) != 2:
        raise ValueError(f"{game_id}: missing PlayByPlayV3 or BoxScoreTraditionalV3")
    return {"game_id": game_id, "pbp": data["PlayByPlayV3"], "box": data["BoxScoreTraditionalV3"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game_ids", nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with db.connect() as conn:
        for gid in args.game_ids:
            bundle = game_bundle(conn, gid)
            (args.out / f"{gid}.json").write_text(json.dumps(bundle), encoding="utf-8")
