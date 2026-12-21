"""Refresh static, numeric NBA Combine measurements. Run after each annual combine."""
import argparse
import json
import time
from pathlib import Path

from nba_api.stats.endpoints.draftcombinestats import DraftCombineStats

PATH = Path(__file__).resolve().parents[1] / "ballstats" / "combine.json"
FIELDS = ("HEIGHT_WO_SHOES WEIGHT WINGSPAN STANDING_REACH STANDING_VERTICAL_LEAP MAX_VERTICAL_LEAP "
          "LANE_AGILITY_TIME MODIFIED_LANE_AGILITY_TIME THREE_QUARTER_SPRINT HAND_LENGTH HAND_WIDTH BODY_FAT_PCT").split()


def collect(year):
    body = DraftCombineStats(season_all_time=f"{year}-{(year+1)%100:02}", timeout=12).get_dict()
    rs = body["resultSets"][0]
    if not set(FIELDS) <= set(rs["headers"]):
        raise ValueError("unexpected columns")
    result = {}
    for row in rs["rowSet"]:
        r = dict(zip(rs["headers"], row))
        if int(str(r["SEASON"])[:4]) != year:
            raise ValueError("wrong year")
        if int(r["PLAYER_ID"] or 0) > 0 and any(r[f] for f in FIELDS):
            result[str(r["PLAYER_ID"])] = [float(r[f]) if r[f] else None for f in FIELDS]
    if not result:
        raise ValueError("empty combine")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("years", nargs="+", type=int)
    args = parser.parse_args()
    data = json.loads(PATH.read_text()) if PATH.exists() else {"fields": FIELDS, "years": {}}
    assert data["fields"] == FIELDS
    failed = []
    for year in args.years:
        try:
            rows = collect(year)
        except Exception as exc:
            failed.append(year)
            print(year, str(exc)[:120], flush=True)
        else:
            data["years"][str(year)] = rows
            tmp = PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, sort_keys=True, separators=(",", ":"))+"\n")
            tmp.replace(PATH)
            print(year, len(rows), flush=True)
        time.sleep(1.1)
    if failed:
        raise SystemExit(f"Missing updates: {failed}")
