"""What the brief says of each player at both ends, from the stored answers to the text the models get: everyone who can play
is in it with his own numbers, and names go out as labels only. The numbers are those of the Thunder's 119-102 win in Houston
on Dec 27, 2026: with five regulars out, the brief had room for three of the nine who could play, and nothing on rim defense."""
import contextlib
import datetime as dt
from unittest.mock import patch

from ballstats import ai_arena, arena_context as ctx, arena_skills as skills, arena_stats, blind_test, catalog
from ballstats.collector import params_hash

DAY = dt.date(2026, 12, 27)
OKC = 1610612760
# name: (minutes a game, status, [made, attempted] inside 6 ft as the nearest defender)
THUNDER = {"Shai Gilgeous-Alexander": (34.6, "Out", [56, 95]), "Jalen Williams": (31.7, "Out", [4, 7]),
           "Chet Holmgren": (30.0, "Out", [3, 10]), "Jared McCain": (29.1, None, [46, 72]), "Ajay Mitchell": (28.9, "Out", [24, 40]),
           "Isaiah Hartenstein": (27.4, "Out", [85, 147]), "Aday Mara": (24.5, None, [61, 129]), "Kenrich Williams": (23.4, None, [27, 41]),
           "Bennett Stirtz": (22.5, None, [29, 41]), "Alex Caruso": (21.9, "Out", [17, 27]), "Micah Peavy": (16.9, "Questionable", [17, 26]),
           "Nikola Topić": (13.5, None, [6, 9])}
IDS = {n: i for i, n in enumerate(THUNDER, 1)} | {"Alperen Sengun": 50}
FIVE = ["Aday Mara", "Jared McCain", "Nikola Topić", "Bennett Stirtz", "Kenrich Williams"]


def answer(rows):
    return {"resultSets": [{"name": "x", "headers": list(rows[0]), "rowSet": [list(r.values()) for r in rows]}]}


def synergy(play, side, rows):
    params = catalog.synergy_job("2026-27", "Regular Season", "P", play, side).params
    return params_hash(params), params, answer([dict(PLAYER_ID=IDS[n], TEAM_ID=t, POSS=p, PPP=ppp) for n, t, p, ppp in rows])


SYNERGY = [synergy("PRBallHandler", "defensive", [("Aday Mara", OKC, 80, .9), ("Aday Mara", 1, 20, 1.4), ("Nikola Topić", OKC, 19, .5)]),
           synergy("Cut", "offensive", [("Aday Mara", OKC, 54, 1.35)])]


class Conn:
    """The queries of cached_context and arena_skills.load."""
    transaction = lambda self: contextlib.nullcontext()

    def execute(self, sql, params=None):
        rows = []
        if "to_regclass" in sql:
            rows = [("raw.raw_response",)]
        elif "live.shot_zones" in sql:
            rows = [(IDS[n], {"rim": [101, 145], "mid_c": [0, 1], "mid_l": [2, 5]} if n == "Aday Mara" else {},
                     {"ft6": rim, "ft10": [11, 30], "two": [4, 9], "three": [32, 118]}) for n, (_, _, rim) in THUNDER.items()]
            rows.append((0, {"rim": [6546, 10000]}, {"ft6": [6277, 10000]}))
        elif "feat.player_stats" in sql:
            rows = [(IDS["Aday Mara"], {"usg_pct": .188, "ast_pct": .132, "oreb_pct": .129, "drives_36": .4914, "uast_fgm_pct": .343,
                                        "contests_36": 14.1972, "deflections_36": 1.1467, "dreb_pct": None})]
        elif "SynergyPlayTypes" in sql:
            rows = [(p, body) for key, p, body in SYNERGY if key in params[0]]
        elif "LeagueDashLineups" in sql:
            rows = [({"group_quantity": "5"}, answer(
                [dict(TEAM_ID=OKC, GROUP_ID="-" + "-".join(str(IDS[n]) for n in FIVE) + "-", MIN=61, NET_RATING=4.2,
                      GROUP_NAME=" - ".join(f"{n[0]}. {n.split(' ', 1)[1]}" for n in FIVE)),
                 dict(TEAM_ID=OKC, GROUP_ID="-2-3-5-6-404-", MIN=40, NET_RATING=1., GROUP_NAME="A. Mara - U. Nknown")]), DAY)]
        return type("Rows", (), dict(fetchone=lambda s: rows[0] if rows else None, fetchall=lambda s: rows, __iter__=lambda s: iter(rows)))()


def box(name, minutes, game):
    return dict(player_id=IDS[name], name=name, mine=True, game_id=game, game_date=DAY-dt.timedelta(days=10-game), team_score=110,
                opp_score=100, plus_minus=1, started=False, dnp_reason=None, min=minutes,
                **dict.fromkeys("pts reb ast stl blk fga fgm fg3a fg3m fta oreb dreb tov".split(), 2))


def brief():
    listed = [dict(name=n, status=s, reason=None, return_date=None, note=None) for n, (_, s, _) in THUNDER.items() if s]
    def stats(conn, season, team, day, injuries, tipoff):
        rows = [box(n, m, g) for g in range(1, 5) for n, (m, *_) in THUNDER.items()] if team == "OKC" else []
        return dict(arena_stats.rotation(rows, injuries), context=[], efficiency=None)
    facts = lambda conn, season, team, day: dict(
        team=team, name={"OKC": "Oklahoma City Thunder", "HOU": "Houston Rockets"}[team], record="1-0", home_record="1-0",
        road_record="0-0", last10="1-0", streak=None, back_to_back=False, rest=1, games7=2, sos=.5)
    game = dict(game_id=401910195, season="2026-27", game_date=DAY, season_type=2, home="HOU", away="OKC",
                tipoff=dt.datetime(2026, 12, 28, 0, tzinfo=dt.timezone.utc))
    known = {i: n for n, i in IDS.items()}
    with patch.object(ctx.shots, "season_chart", return_value=None), \
            patch.object(ctx.names, "lookup", side_effect=lambda conn, ids: {i: known[i] for i in ids if i in known}), \
            patch.object(ai_arena.arena_stats, "team_stats", side_effect=stats), patch.object(ai_arena, "_team_facts", side_effect=facts), \
            patch.object(ai_arena, "_injuries_now", side_effect=lambda conn, team, day: (listed if team == "OKC" else [], dict(official=False, at=None))), \
            patch.object(ai_arena, "_head_to_head", return_value=[]), patch.object(ai_arena, "_lineup_changes"), \
            patch.object(ai_arena.arena_stats, "matchups", return_value=[]), \
            patch.object(ai_arena.arena_profiles, "load", side_effect=lambda conn, players, *_: {p["player_id"]: {} for p in players}), \
            patch.object(ai_arena.arena_stats, "uncertain_record", return_value=None), \
            patch.object(ai_arena.guarding, "load", return_value=None), patch.object(ai_arena.arena_tactics, "load", return_value={}):
        return ai_arena.build_brief(Conn(), game, **ai_arena.slate(Conn(), [game]))


def test_everyone_who_can_play_is_there_and_the_regulars_who_are_out():
    names = [p["name"] for p in brief()["away"]["rotation"]]
    assert names == [n for n in THUNDER if n != "Alex Caruso"]      # out, and not among the eight with the most minutes


def test_models_get_both_ends_of_a_player_under_his_label():
    _, sent, labels = blind_test.prompts(brief())
    label = {n: tag for tag, n in labels.items()}
    lines = sent.splitlines()
    at = next(i for i, x in enumerate(lines) if x.startswith(label["Aday Mara"]+": "))
    assert lines[at+1:at+3] == [
        " Offense: rim 70%/145 | cut 1.35/54 | usage 19 AST% 13 OREB% 13 drives 0.5 self-created% 34",     # 6 mid-range shots say nothing
        " Defense: <6ft 47%/129 6-10ft 37%/30 3s 27%/118 | PnR-handler 1.00/100 | contests 14.2 deflections 1.1"]
    assert "League FG%: rim 65%; defended <6ft 63%." in sent
    for name, (_, status, (made, n)) in THUNDER.items():
        if name != "Alex Caruso" and n >= skills.MIN_SHOTS:
            assert f"<6ft {100*made/n:.0f}%/{n}" in sent
    assert f"Five as of 2026-12-27: {', '.join(label[n] for n in FIVE)} 61 min net/100 +4.2" in sent
    assert blind_test.restore(f"{label['Aday Mara']} protects the rim", labels) == "Aday Mara protects the rim"


def test_no_name_reaches_the_models_in_full_or_shortened():
    _, sent, _ = blind_test.prompts(brief())
    for name in THUNDER:
        assert name not in sent and name.split(" ", 1)[1] not in sent
    assert "Nknown" not in sent and "404" not in sent      # a five with an unknown player is left out: he could not be hidden


def test_only_totals_of_the_last_two_weeks_are_asked_for():
    asked = []
    class Empty:
        def execute(self, sql, params):
            asked.append((sql, params))
            return []
    assert skills.load(Empty(), "2026-27", DAY) == {}
    assert len(asked) == 2 and all(p[-2:] == (dt.date(2026, 12, 13), DAY) for _, p in asked)    # and none of undated player_stats


def test_older_briefs_still_lose_the_lines_whose_names_are_unknown():
    b = brief()
    for side in ("home", "away"):
        del b[side]["context_names"]
        b[side]["context"] = ["Inside 6 ft defended by Isaiah Hartenstein: 57.8% FG on 147 shots (2026-12-27)", "net rating 2"]
    _, sent, _ = blind_test.prompts(b)
    assert "Inside 6 ft" not in sent and "net rating 2" in sent
