import base64
import datetime as dt
import gzip
import json
import unittest
from unittest.mock import Mock, patch

from ballstats import ai_arena, live


class Freshness(unittest.TestCase):
    def test_brief_separates_knowledge_and_facts(self):
        team = dict(name="Test", team="BOS", injuries=[], record="0-0", home_record="0-0", road_record="0-0",
                    last10="0-0", streak="", back_to_back=False, rest=None, games7=0, sos=None,
                    efficiency={}, projected=[], rotation=[], last_box="2026-12-17", missing_boxes=2)
        prompt = ai_arena.render_prompt(dict(home=team, away={**team, "team": "ATL"}, season="2026-27",
                    date="2026-12-20", playoffs=False, head_to_head=[], matchups=[]))
        self.assertEqual(ai_arena.PROMPT_VERSION, "v10")
        for phrase in ("Use only this pregame brief", "from memory", "2026-12-17", "without player boxes 2",
                       "availability unconfirmed", "has not filed the official report for this game yet"):
            self.assertIn(phrase, prompt)

    def test_refusal_does_not_erase_injuries_or_retry(self):
        conn = Mock()
        with patch.object(live.session, "get", return_value=Mock(status_code=403)) as call:
            with self.assertRaisesRegex(RuntimeError, "HTTP 403"):
                live.update_injuries(conn, {})
            call.assert_called_once()
        conn.execute.assert_not_called()

    def test_each_injury_source_may_fail_alone(self):
        stored = (["Someone New"], {"report": "Injury-Report_x.pdf", "teams": 4, "pending": []})
        with patch.object(live, "update_injuries", side_effect=RuntimeError("HTTP 403")), \
                patch.object(live, "update_official", return_value=stored):
            self.assertEqual(live.update_injuries_any(Mock(), {}), (None, ["Someone New"], "nba Injury-Report_x.pdf"))
        with patch.object(live, "update_injuries", return_value=(90, [])), \
                patch.object(live, "update_official", side_effect=RuntimeError("no report")):
            self.assertEqual(live.update_injuries_any(Mock(), {}), (90, [], "espn"))
        with patch.object(live, "update_injuries", side_effect=RuntimeError("HTTP 403")), \
                patch.object(live, "update_official", side_effect=RuntimeError("no report")):
            with self.assertRaisesRegex(RuntimeError, "HTTP 403; no report"):
                live.update_injuries_any(Mock(), {})

    def test_partial_box_remains_retryable(self):
        conn = Mock()
        with patch.object(live, "game_rows", return_value=[]):
            self.assertEqual(live.store_box(conn, "1", 2, {}, set()), 0)
        conn.transaction.assert_not_called()

    def test_stale_future_and_replayed_snapshot(self):
        now = dt.datetime(2026,12,20,15,tzinfo=live.EASTERN)
        conn = Mock()
        for minutes in (-31, 1, -5):
            at = now + dt.timedelta(minutes=minutes)
            encoded = base64.b64encode(gzip.compress(json.dumps({"at":at.isoformat()}).encode()))
            if minutes == -5:
                from unittest.mock import MagicMock
                conn = MagicMock()
                conn.execute.return_value.fetchone.return_value = (now,)
            self.assertIsNone(live.import_snapshot(conn, encoded, now))
            if minutes != -5:
                conn.transaction.assert_not_called()
        self.assertFalse(any("DELETE" in str(q) for q in conn.execute.call_args_list))
