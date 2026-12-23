from unittest.mock import patch
from ballstats.blind_test import prompts, restore


def test_labels_preserve_matchup_and_hide_names():
    def team(name, abbr, player):
        return dict(team=abbr, name=name, injuries=[dict(name=player, note="mentions another player")],
                    rotation=[dict(name=player)], projected=[player+" [Out]"],
                    context=["Five as of date: other names", "net rating 2"])
    b = dict(home=team("Boston Celtics", "BOS", "Jaylen Brown"),
             away=team("Detroit Pistons", "DET", "Cade Cunningham"))
    def render(row):
        assert not row['away']['injuries'][0]['note']
        assert row['home']['context'] == ['net rating 2']
        return "Detroit Pistons (DET) at Boston Celtics (BOS) Cade Cunningham vs Jaylen Brown 15-4"
    with patch('ballstats.ai_arena.render_prompt', side_effect=render):
        named, blind, mapping = prompts(b)
    assert blind.startswith("TMA (TMA) at TMB (TMB) A01 vs B01 15-4")
    assert 'Jaylen Brown' in named and b['home']['injuries'][0]['note']
    assert restore('TMA的A01对上B01。',mapping) == 'DET的Cade Cunningham对上Jaylen Brown。'


def test_reasons_are_asked_for_in_english():
    b = dict(home=dict(team="BOS", name="Boston Celtics", injuries=[], rotation=[], projected=[], context=[]),
             away=dict(team="DET", name="Detroit Pistons", injuries=[], rotation=[], projected=[], context=[]))
    with patch('ballstats.ai_arena.render_prompt', return_value="Detroit Pistons at Boston Celtics"):
        named, blind, _ = prompts(b)
    for prompt in (named, blind):
        assert "Write reason in English" in prompt
        assert "Chinese" not in prompt
