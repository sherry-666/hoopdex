import unittest
from unittest.mock import patch

import requests

from ballstats import ai_arena as arena


class ArenaCalls(unittest.TestCase):
    game = {"home": "CHA", "away": "POR"}
    model = arena.MODELS[0]

    def test_paid_roster_and_historical_names(self):
        ids = {m.id for m in arena.MODELS}
        self.assertEqual(len(ids), len(arena.MODELS))
        for model in arena.MODELS:
            self.assertFalse(model.id.endswith(":free"))
            self.assertGreater(model.price_in, 0)
            self.assertEqual(arena.MODEL_NAMES[model.id], model.name)
        self.assertEqual(arena.MODEL_NAMES["prime-intellect/intellect-4:free"], "INTELLECT 4")

    def test_budget_stops_calls(self):
        with patch.object(arena, "_call") as call:
            self.assertIsNone(arena.ask(self.model, self.game, "test", "key", arena.Budget(1, 1)))
            call.assert_not_called()

    def test_retries_and_excludes_timeouts(self):
        budget = arena.Budget(0, 1)
        with patch.object(arena, "_call", side_effect=requests.Timeout) as call:
            result = arena.ask(self.model, self.game, "test", "key", budget)
        self.assertTrue(result["unavailable"])
        self.assertEqual(call.call_count, 2)
        self.assertEqual(budget.spent, 0)

    def test_invalid_answers_are_still_abstentions(self):
        with patch.object(arena, "_call", return_value=("bad JSON", {}, "test")):
            result = arena.ask(arena.MODELS[0], self.game, "test", "key", arena.Budget(0, 1))
        self.assertFalse(result["unavailable"])
        self.assertTrue(result["abstained"])

    def test_rate_limit_then_valid_pick(self):
        ok = ('{"winner":"CHA","home_win_prob":0.6,"reason":"Test"}', {}, self.model.id)
        with patch.object(arena, "_call", side_effect=[RuntimeError("HTTP 429"), ok]):
            result = arena.ask(self.model, self.game, "test", "key", arena.Budget(0, 1))
        self.assertFalse(result["unavailable"])
        self.assertEqual(result["winner"], "CHA")
        self.assertEqual(result["cost_usd"], 0)

    def test_all_models_use_same_brief_without_web_search(self):
        with patch.object(arena.requests, "post") as post:
            response = post.return_value
            response.status_code = 200
            response.headers = {"content-type": "application/json"}
            response.json.return_value = {"choices": [{"message": {"content": "test"}}]}
            for model in arena.MODELS:
                arena._call(model, "same brief", "test")
                payload = post.call_args.kwargs["json"]
                self.assertEqual(payload["model"], model.id)
                self.assertFalse(model.id.endswith(":online"))
                self.assertFalse({"tools", "plugins", "web_search_options"} & payload.keys())
                self.assertEqual(payload["messages"][-1]["content"], "same brief")
