"""Export a short-lived ESPN recovery snapshot. Run with python -m scripts.espn_snapshot."""
import base64
import datetime as dt
import gzip
import json
import time

from ballstats import live


def keep(obj, keys):
    return {k: obj[k] for k in keys.split() if k in obj}


def snapshot():
    now = dt.datetime.now(live.EASTERN)
    day = now.date()
    injuries = live.get_json("injuries")["injuries"]
    for team in injuries:
        for i, injury in enumerate(team["injuries"]):
            athlete = injury["athlete"]
            team["injuries"][i] = dict(keep(injury, "id date status details shortComment longComment"),
                athlete=dict(displayName=athlete["displayName"], team=keep(athlete["team"], "abbreviation")))
    year = int(live.current_season(day)[:4])+1
    conferences = []
    for conf in live.get_standings(year)["children"]:
        entries = [dict(team=keep(e["team"], "abbreviation"),
                        stats=[keep(stat, "name value displayValue") for stat in e["stats"]])
                   for e in conf["standings"]["entries"]]
        conferences.append(dict(name=conf["name"], standings=dict(entries=entries)))
    boards, summaries = {}, {}
    for offset in range(-3, 2):
        date = (day + dt.timedelta(days=offset)).strftime("%Y%m%d")
        events = []
        for event in live.get_json("scoreboard", dates=date)["events"]:
            comp = event["competitions"][0]
            sides = [dict(team=keep(c["team"], "id abbreviation"), **keep(c, "homeAway score"))
                     for c in comp["competitors"]]
            done = comp["status"]["type"]["completed"]
            events.append(dict(id=event["id"], date=event["date"], competitions=[
                dict(status=dict(type=dict(completed=done)), competitors=sides)]))
            if not done or event["status"]["type"]["name"] != "STATUS_FINAL":
                continue
            time.sleep(0.5)
            raw = live.get_json("summary", event=event["id"])
            players = []
            for block in raw["boxscore"]["players"]:
                stats = block["statistics"][0]
                athletes = [dict(athlete=keep(a["athlete"], "displayName"),
                                 **keep(a, "starter didNotPlay reason stats")) for a in stats["athletes"]]
                players.append(dict(team=keep(block["team"], "id"),
                                    statistics=[dict(keys=stats["keys"], athletes=athletes)]))
            summaries[event["id"]] = dict(header=dict(competitions=[dict(date=event["date"],competitors=sides)]),
                                           boxscore=dict(players=players))
        boards[date] = events
    return dict(at=now.isoformat(), injuries=injuries, standings=dict(children=conferences),
                boards=boards, summaries=summaries)


if __name__ == "__main__":
    print(base64.b64encode(gzip.compress(json.dumps(snapshot(), separators=(",", ":")).encode())).decode())
