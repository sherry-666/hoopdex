import unittest
from unittest.mock import patch

import requests

from ballstats import ai_arena as arena


class ArenaCalls(unittest.TestCase):
    game = {"home": "CHA", "away": "POR"}
    free = next(m for m in arena.MODELS if m.id.endswith(":free"))

    def test_free_retries_paced_and_excluded_on_timeout(self):
        budget = arena.Budget(1.1, 1.0)
        with patch.object(arena, "_call", side_effect=requests.Timeout) as call, \
                patch.object(arena.time, "sleep") as sleep, patch.object(arena.time, "monotonic", return_value=10):
            result = arena.ask(self.free, self.game, "test", "key", budget)
        self.assertTrue(result["unavailable"])
        self.assertEqual(call.call_count, 2)
        self.assertAlmostEqual(sleep.call_args.args[0], 3.1)
        self.assertEqual(budget.spent, 1.1)

    def test_invalid_answers_are_still_abstentions(self):
        with patch.object(arena, "_call", return_value=("bad JSON", {}, "test")):
            result = arena.ask(arena.MODELS[0], self.game, "test", "key", arena.Budget(0, 1))
        self.assertFalse(result["unavailable"])
        self.assertTrue(result["abstained"])

    def test_rate_limit_then_valid_pick(self):
        ok = ('{"winner":"CHA","home_win_prob":0.6,"reason":"Test"}', {}, self.free.id)
        with patch.object(arena, "_call", side_effect=[RuntimeError("HTTP 429"), ok]), \
                patch.object(arena.time, "sleep"):
            result = arena.ask(self.free, self.game, "test", "key", arena.Budget(0, 1))
        self.assertFalse(result["unavailable"])
        self.assertEqual(result["winner"], "CHA")
        self.assertEqual(result["cost_usd"], 0)

    def test_all_models_use_same_brief_without_web_search(self):
        self.assertEqual(len(arena.MODELS), len(arena.MODEL_NAMES))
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
                if model.id.endswith(":free"):
                    self.assertEqual((model.price_in, model.price_out), (0, 0))
