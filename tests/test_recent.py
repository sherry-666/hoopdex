"""Form going into a game (recent.py)."""
import datetime as dt

from ballstats import recent, seo

DAY = dt.date(2026, 12, 23)


def result(gid, day, team, opp, home, score, opp_score):
    return {"game_id": gid, "game_date": dt.date(2026, 12, day), "team": team, "opp": opp, "home": home,
            "team_score": score, "opp_score": opp_score, "has_page": True}


def box(pid, day, minutes, pts, reb=5, ast=4):
    return {"player_id": pid, "name": f"P{pid}", "game_id": str(day), "game_date": dt.date(2026, 12, day), "opp": "OKC",
            "home": True, "min": minutes, "pts": pts, "reb": reb, "ast": ast}


GAMES = [result(str(d), d, "LAL", "OKC", True, 100 + d, 101) for d in range(1, 8)] + [
    result("m1", 9, "DAL", "LAL", True, 110, 99), result("m1", 9, "LAL", "DAL", False, 99, 110),
    result("m2", 12, "DAL", "LAL", False, 90, 95), result("m2", 12, "LAL", "DAL", True, 95, 90),
    result("tonight", 23, "DAL", "LAL", True, 130, 90), result("tonight", 23, "LAL", "DAL", False, 90, 130)]
BOXES = [box(1, d, 30, d) for d in range(1, 9)] + [box(1, 10, 0, 0), box(1, 23, 40, 60), box(2, 5, 20, 12)]


def test_last_five_and_series_stop_before_the_game():
    r = recent.compose("LAL", "DAL", DAY, GAMES, BOXES, [1, 2, 3])
    assert [g["game_id"] for g in r["results"]["LAL"]] == ["m2", "m1", "7", "6", "5"]
    assert [g["won"] for g in r["results"]["LAL"]] == [True, False, True, True, True]
    assert r["head_to_head"]["wins"] == {"LAL": 1, "DAL": 1}
    assert [(m["game_id"], m["at"], m["away_score"], m["home_score"]) for m in r["head_to_head"]["games"]] == [
        ("m2", "LAL", 95, 90), ("m1", "DAL", 99, 110)]


def test_player_averages_use_the_last_five_games_played():
    r = recent.compose("LAL", "DAL", DAY, GAMES, BOXES, [1, 2, 3])
    one, two = r["players"]                                 # 3 has not played
    assert (one["games"], one["pts"], one["min"]) == (5, 6.0, 30.0) and len(one["log"]) == 5
    assert (two["games"], two["pts"]) == (1, 12.0)


def test_season_opener_has_nothing_to_show():
    r = recent.compose("LAL", "DAL", DAY, [], [], [1])
    assert r["results"] == {"LAL": [], "DAL": []} and r["players"] == [] and seo._recent_text(r, "en") == []


def test_key_players_come_from_the_prediction():
    pred = {"key_players": {"LAL": [{"player_id": i} for i in range(5)], "DAL": []}}
    assert recent.key_ids(pred) == {"LAL": [0, 1, 2], "DAL": []}


def test_server_text_in_both_languages():
    r = recent.compose("LAL", "DAL", DAY, GAMES, BOXES, [1])
    en, zh = " ".join(seo._recent_text(r, "en")), "".join(seo._recent_text(r, "zh"))
    assert "The Lakers are 4-1 in their last 5: beat the Mavericks 95-90, lost to the Mavericks 99-110" in en
    assert "Season series: Lakers 1, Mavericks 1." in en and "P1 averages 6.0 points" in en
    assert "湖人最近 5 场 4 胜 1 负：胜独行侠 95-90" in zh and "两队本季交手 2 次" in zh
