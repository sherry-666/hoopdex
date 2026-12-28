"""Lines of the brief that name players - rim defenders, fives, defenders by play type - from the NBA's answers to the text the
models get: the numbers arrive, the names only as labels. The numbers are those of the Thunder's 119-102 win in Houston on
Dec 27, 2026, when the brief hid that Aday Mara protects the rim."""
import contextlib
import datetime as dt
from unittest.mock import patch

from ballstats import ai_arena, arena_context as ctx, blind_test

DAY, AS_OF = dt.date(2026, 12, 27), dt.date(2026, 12, 27)
OKC, HOU = 1610612760, 1610612745
IDS = {"Isaiah Hartenstein": 1, "Aday Mara": 2, "Jared McCain": 3, "Shai Gilgeous-Alexander": 4, "Nikola Topić": 5,
       "Bennett Stirtz": 6, "Kenrich Williams": 7, "Alperen Sengun": 11, "Jabari Smith Jr.": 12}
DEFENDED = {"Isaiah Hartenstein": (147, 85), "Aday Mara": (129, 61), "Jared McCain": (72, 46), "Shai Gilgeous-Alexander": (95, 56),
            "Nikola Topić": (9, 6), "Alperen Sengun": (190, 110), "Jabari Smith Jr.": (131, 79)}
FIVE = ["Aday Mara", "Jared McCain", "Nikola Topić", "Bennett Stirtz", "Kenrich Williams"]


def answer(rows):
    return {"resultSets": [{"name": "x", "headers": list(rows[0]), "rowSet": [list(r.values()) for r in rows]}]}


class Conn:
    """Answers the queries of cached_context: the table exists, no list of games, then the NBA's answers."""
    transaction = lambda self: contextlib.nullcontext()

    def execute(self, sql, params=None):
        rows = [("raw.raw_response",)] if "to_regclass" in sql else []
        if "LeagueDashLineups" in sql:
            rows = [
                ({"defense_category": "Less Than 6Ft"}, answer(
                    [dict(CLOSE_DEF_PERSON_ID=IDS[n], PLAYER_NAME=n, FGA_LT_06=a, FGM_LT_06=m) for n, (a, m) in DEFENDED.items()]
                    + [dict(CLOSE_DEF_PERSON_ID=99, PLAYER_NAME="The Rest", FGA_LT_06=10000, FGM_LT_06=6300)]), AS_OF),
                ({"group_quantity": "5"}, answer(
                    [dict(TEAM_ID=OKC, GROUP_ID="-" + "-".join(str(IDS[n]) for n in FIVE) + "-", MIN=61, NET_RATING=4.2,
                          GROUP_NAME=" - ".join(f"{n[0]}. {n.split(' ', 1)[1]}" for n in FIVE)),
                     dict(TEAM_ID=OKC, GROUP_ID="-2-3-5-6-404-", MIN=40, NET_RATING=1., GROUP_NAME="A. Mara - U. Nknown")]), AS_OF),
                ({"type_grouping_nullable": "defensive", "play_type_nullable": "Postup"}, answer(
                    [dict(TEAM_ID=OKC, PLAYER_NAME="Kenrich Williams", POSS=44, PPP=.91)]), AS_OF)]
        return type("Rows", (), dict(fetchone=lambda s: rows[0] if rows else None, fetchall=lambda s: rows, __iter__=lambda s: iter(rows)))()


def brief(out=("Isaiah Hartenstein", "Shai Gilgeous-Alexander")):
    status = lambda n: "Out" if n in out else None
    def stats(conn, season, team, day, injuries, tipoff):
        mine = [n for n, i in IDS.items() if (i < 11) == (team == "OKC")]
        return dict(rotation=[], projected=[], context=[], efficiency=None,
                    roster=[dict(player_id=IDS[n], name=n, status=status(n)) for n in mine])
    facts = lambda conn, season, team, day: dict(
        team=team, name={"OKC": "Oklahoma City Thunder", "HOU": "Houston Rockets"}[team], record="1-0", home_record="1-0",
        road_record="0-0", last10="1-0", streak=None, back_to_back=False, rest=1, games7=2, sos=.5)
    injuries = lambda conn, team, day: ([dict(name=n, status="Out", reason=None, return_date=None, note=None) for n in out]
                                        if team == "OKC" else [], dict(official=False, at=None))
    game = dict(game_id=401910195, season="2026-27", game_date=DAY, season_type=2, home="HOU", away="OKC",
                tipoff=dt.datetime(2026, 12, 28, 0, tzinfo=dt.timezone.utc))
    known = {i: n for n, i in IDS.items()}
    with patch.object(ctx.shots, "season_chart", return_value=None), \
            patch.object(ctx.names, "lookup", side_effect=lambda conn, ids: {i: known[i] for i in ids if i in known}), \
            patch.object(ai_arena.arena_stats, "team_stats", side_effect=stats), patch.object(ai_arena, "_team_facts", side_effect=facts), \
            patch.object(ai_arena, "_injuries_now", side_effect=injuries), patch.object(ai_arena, "_head_to_head", return_value=[]), \
            patch.object(ai_arena, "_lineup_changes"), patch.object(ai_arena.arena_stats, "matchups", return_value=[]), \
            patch.object(ai_arena.arena_profiles, "load", return_value={}), \
            patch.object(ai_arena.arena_stats, "uncertain_record", return_value=None):
        return ai_arena.build_brief(Conn(), game, context=ctx.cached_context(Conn(), "2026-27", DAY, {"OKC", "HOU"}))


def test_models_get_who_protects_the_rim_under_labels():
    b = brief()
    _, sent, labels = blind_test.prompts(b)
    label = {n: tag for tag, n in labels.items()}
    line = next(x for x in sent.splitlines() if x.startswith("Rim defense"))
    assert line == ("Rim defense, opponents' FG% inside 6 ft with him as the nearest defender (lower is better, league 62.6%, "
                    f"as of 2026-12-27): can play: {label['Aday Mara']} 47.3% on 129 shots, {label['Jared McCain']} 63.9% on 72 shots; "
                    f"missing: {label['Isaiah Hartenstein']} [Out] 57.8% on 147 shots")
    assert f"{label['Isaiah Hartenstein']} (Out)" in sent       # the same label as on the injury list
    assert "Five as of 2026-12-27: " + ", ".join(label[n] for n in FIVE) + " 61 min net/100 +4.2" in sent
    assert f"{label['Kenrich Williams']} Postup 0.91/44 poss" in sent
    assert blind_test.restore(f"{label['Aday Mara']} protects the rim", labels) == "Aday Mara protects the rim"


def test_no_name_reaches_the_models_in_full_or_shortened():
    _, sent, _ = blind_test.prompts(brief())
    for name in IDS:
        assert name not in sent and name.split(" ", 1)[1] not in sent
    assert "Nknown" not in sent and "404" not in sent      # a five with an unknown player is left out: he could not be hidden


def test_a_defender_who_is_back_can_play():
    line = next(x for x in brief(out=())["away"]["context"] if x.startswith("Rim defense"))
    assert "can play: Isaiah Hartenstein 57.8% on 147 shots, Aday Mara 47.3%" in line and "missing" not in line


def test_older_briefs_still_lose_the_lines_whose_names_are_unknown():
    b = brief()
    for side in ("home", "away"):
        del b[side]["context_names"]
        b[side]["context"] = ["Inside 6 ft defended by Isaiah Hartenstein: 57.8% FG on 147 shots (2026-12-27)", "net rating 2"]
    _, sent, _ = blind_test.prompts(b)
    assert "Inside 6 ft" not in sent and "net rating 2" in sent
