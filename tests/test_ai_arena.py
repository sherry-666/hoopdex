import datetime as dt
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


class Abstentions(unittest.TestCase):
    """Only the model's own failures abstain; provider errors, timeouts and the cap leave the pick missing."""
    game = {"home": "CHA", "away": "POR"}
    model = arena.MODELS[0]
    ok = ('{"winner":"CHA","home_win_prob":0.6,"reason":"Test"}', {}, "m")

    def ask(self, side_effect, budget=None):
        with patch.object(arena, "_call", side_effect=side_effect):
            return arena.ask(self.model, self.game, "brief", "key", budget or arena.Budget(0, 1))

    def test_two_bad_answers_abstain(self):
        r = self.ask([("no json here", {}, "m"), ("still none", {}, "m")])
        self.assertTrue(r["abstained"])
        self.assertFalse(r["unavailable"])
        self.assertIn("attempt 1: no JSON", r["error"])
        self.assertIn("attempt 2: no JSON", r["error"])
        self.assertTrue(arena.model_fault(r["error"]))

    def test_empty_reply_out_of_room_abstains_and_costs(self):
        empty = ValueError("empty reply (finish_reason length)", {"cost": 0.01, "completion_tokens": 4000}, "m")
        r = self.ask([empty, empty])
        self.assertTrue(r["abstained"])
        self.assertFalse(r["unavailable"])
        self.assertAlmostEqual(r["cost_usd"], 0.02)

    def test_bad_answer_then_provider_error_is_missing(self):
        r = self.ask([("no json here", {}, "m"), RuntimeError("HTTP 502: upstream", {})])
        self.assertTrue(r["unavailable"])

    def test_bad_answer_then_timeout_is_missing(self):
        r = self.ask([("no json here", {}, "m"), requests.ReadTimeout("slow")])
        self.assertTrue(r["unavailable"])

    def test_bad_answer_then_cap_is_missing(self):
        budget = arena.Budget(0, 1)
        first = arena.reserve_usd(self.model, "brief")
        with patch.object(arena, "_call", side_effect=[("no json here", {"cost": 1 - first / 2}, "m")]):
            r = arena.ask(self.model, self.game, "brief", "key", budget)
        self.assertTrue(r["unavailable"])
        self.assertIn("retry skipped", r["error"])

    def test_empty_reply_with_provider_error_is_missing(self):
        with patch.object(arena.requests, "post") as post:
            res = post.return_value
            res.status_code = 200
            res.headers = {"content-type": "application/json"}
            res.json.return_value = {"choices": [{"message": {"content": ""}, "finish_reason": "error"}]}
            r = arena.ask(self.model, self.game, "brief", "key", arena.Budget(0, 1))
        self.assertTrue(r["unavailable"])

    def test_success_after_bad_answer_clears_error(self):
        r = self.ask([("no json here", {}, "m"), self.ok])
        self.assertFalse(r["abstained"])
        self.assertFalse(r["unavailable"])
        self.assertIsNone(r["error"])

    def test_winner_below_half_is_the_models_own_failure(self):
        """Picks one side and gives it under 50%: asked once more, then an abstention with the reason kept and logged."""
        bad = ('{"winner":"POR","home_win_prob":0.72,"reason":"x"}', {}, "m")
        with self.assertLogs("ballstats.ai_arena", "WARNING") as logs:
            r = self.ask([bad, bad])
        self.assertEqual(r["attempts"], 2)
        self.assertTrue(r["abstained"])
        self.assertFalse(r["unavailable"])
        self.assertIsNone(r["winner"])
        self.assertIn("attempt 2: inconsistent answer: winner POR but home_win_prob 0.72 gives POR only 28%", r["error"])
        self.assertTrue(arena.model_fault(r["error"]))
        self.assertEqual(len(logs.output), 2)
        self.assertIn(self.model.id, logs.output[0])
        self.assertFalse(self.ask([bad, self.ok])["abstained"])

    def test_consistent_probabilities_pass(self):
        for winner, p in (("CHA", 0.5), ("POR", 0.5), ("CHA", 0.51), ("POR", 0.49), ("POR", 0)):
            a = arena.parse_answer(f'{{"winner":"{winner}","home_win_prob":{p}}}', "CHA", "POR")
            self.assertEqual((a["winner"], a["home_win_prob"]), (winner, p))
        for winner, p in (("CHA", 0.49), ("POR", 0.51), ("CHA", 0)):
            with self.assertRaisesRegex(ValueError, "inconsistent answer"):
                arena.parse_answer(f'{{"winner":"{winner}","home_win_prob":{p}}}', "CHA", "POR")

    def test_older_rows_sorted_by_error_text(self):
        for err in ("attempt 2: no JSON object in the reply", "attempt 2: empty reply (finish_reason length)",
                    "attempt 2: winner 'LAL' is neither CHA nor POR", "attempt 2: Expecting value: line 1 column 1 (char 0)",
                    None):
            self.assertTrue(arena.model_fault(err), err)
        for err in ("attempt 2: HTTP 429: rate limited", "attempt 1: no JSON object in the reply; retry skipped: daily cap reached",
                    "attempt 2: ReadTimeout: read timed out", "attempt 2: ConnectionError: reset"):
            self.assertFalse(arena.model_fault(err), err)


class Cap(unittest.TestCase):
    def test_reserve_grows_with_the_brief(self):
        m = arena.MODELS[0]
        self.assertGreater(arena.reserve_usd(m, "x" * 40000), arena.reserve_usd(m, "x" * 4000))

    def test_parallel_calls_never_pass_the_cap(self):
        """Every call costs as much as it could (whole brief in, MAX_TOKENS out): spending stops at or under the cap."""
        prompt = "x" * 30000
        budget = arena.Budget(0.9, 1.0)
        jobs = [(m, {"home": "CHA", "away": "POR", "game_id": str(i)}, prompt) for i in range(10) for m in arena.MODELS]

        def worst_case(model, prompt, key, **kw):
            tokens_in = (len(arena.SYSTEM) + len(prompt)) / arena.CHARS_PER_TOKEN
            cost = (tokens_in * model.price_in + arena.MAX_TOKENS * model.price_out) / 1e6
            return '{"winner":"CHA","home_win_prob":0.6,"reason":"x"}', {"cost": cost}, model.id

        with patch.object(arena, "_call", side_effect=worst_case):
            answers = arena.ask_all(jobs, "key", budget)
        self.assertTrue(budget.stopped)
        self.assertLessEqual(budget.spent, 1.0 + 1e-9)
        self.assertLess(len(answers), len(jobs))


class FakeConn:
    """Answers the few queries run() makes once the briefs exist; records inserts."""

    def __init__(self, games, done, unavailable_log):
        self.games, self.done, self.log, self.inserts = games, done, unavailable_log, []

    def execute(self, sql, params=()):
        class R(list):
            def fetchone(self):
                return self[0] if self else None

            def fetchall(self):
                return list(self)
        if "FROM live.game" in sql:
            return R([g for g in self.games if g[6] == params[0]])
        if "pg_try_advisory_lock" in sql:
            return R([(True,)])
        if "SELECT model FROM" in sql:
            return R([(m,) for gid,m in self.done if gid==params[0]])
        if "jsonb_array_elements_text" in sql:
            return R([(e,) for e in self.log])
        if "SELECT prompt" in sql:
            return R([("brief", {"TMA":"POR","TMB":"CHA"}, self.games[0][5] - dt.timedelta(hours=1), "v11-final")])
        if "greatest(" in sql:
            return R([(0,)])
        self.inserts.append((sql, params))
        return R()


class RunRetries(unittest.TestCase):
    def test_gives_up_after_repeated_failures_and_logs_reasons(self):
        import io
        from contextlib import redirect_stdout
        now = dt.datetime.now(dt.timezone.utc)
        tip = now + dt.timedelta(hours=1)
        game = ("g1", "2026-27", 2, "CHA", "POR", tip, tip.astimezone(arena.live.EASTERN).date(), False)
        stuck = arena.MODELS[1].id
        log = [f"g1 {stuck}: attempt 1: HTTP 502: x; attempt 2: HTTP 502: x"] * arena.MAX_FAILED_RUNS
        conn = FakeConn([game], [("g1", m.id) for m in arena.MODELS[2:]], log)
        bad = (arena.MODELS[0], "no json here")
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": "k"}), \
             patch.object(arena, "slate", return_value={}), \
             patch.object(arena, "_call", side_effect=lambda m, *a, **k: ("nothing", {"cost": 0.001}, m.id)), \
             patch.object(arena, "monthly_budget", return_value=arena.Budget(0,75)), \
             redirect_stdout(io.StringIO()) as out:
            res = arena.run(conn, now=now)
        self.assertEqual(res["calls"], 2)            # only the first model is asked; the stuck one is given up
        self.assertEqual(res["abstained"], 1)
        self.assertEqual([args[-1] for sql, args in conn.inserts if "INSERT INTO live.ai_repick" in sql], ["v11-final"])
        text = out.getvalue()
        self.assertIn(f"ai-arena gave up: g1 {stuck}", text)
        self.assertIn(f"ai-arena abstained: g1 {bad[0].id}: attempt 1: no JSON", text)
        self.assertIn("ai-arena cost by model:", text)


class LengthRetry(unittest.TestCase):
    def test_out_of_room_retries_without_thinking_and_more_tokens(self):
        model = arena.MODELS[0]
        calls = []

        def fake(m, prompt, key, **kw):
            calls.append((dict(m.reasoning), kw.get("max_tokens")))
            if len(calls) == 1:
                raise ValueError("empty reply (finish_reason length)", {"cost": 0.001}, m.id)
            return '{"winner":"CHA","home_win_prob":0.6,"reason":"x"}', {"cost": 0.001}, m.id

        with patch.object(arena, "_call", side_effect=fake):
            r = arena.ask(model, {"home": "CHA", "away": "POR"}, "brief", "key", arena.Budget(0, 1))
        self.assertFalse(r["abstained"])
        self.assertEqual(calls[0], (dict(model.reasoning), arena.MAX_TOKENS))
        self.assertEqual(calls[1], ({"enabled": False}, arena.RETRY_MAX_TOKENS))

    def test_a_model_that_cannot_stop_thinking_only_gets_more_tokens(self):
        model = next(m for m in arena.MODELS if not m.can_stop_thinking)
        self.assertEqual(model.id, "mistralai/mistral-5-flash")
        calls = []

        def fake(m, prompt, key, **kw):
            calls.append((dict(m.reasoning), kw.get("max_tokens")))
            if len(calls) == 1:
                raise ValueError("empty reply (finish_reason length)", {"cost": 0.001}, m.id)
            return '{"winner":"CHA","home_win_prob":0.6,"reason":"x"}', {"cost": 0.001}, m.id

        with patch.object(arena, "_call", side_effect=fake):
            r = arena.ask(model, {"home": "CHA", "away": "POR"}, "brief", "key", arena.Budget(0, 1))
        self.assertFalse(r["abstained"])
        self.assertFalse(r["unavailable"])
        self.assertEqual(calls, [(dict(model.reasoning), arena.MAX_TOKENS), (dict(model.reasoning), arena.RETRY_MAX_TOKENS)])

    def test_other_failures_retry_unchanged(self):
        model = arena.MODELS[0]
        calls = []

        def fake(m, prompt, key, **kw):
            calls.append((dict(m.reasoning), kw.get("max_tokens")))
            return "no json", {}, m.id

        with patch.object(arena, "_call", side_effect=fake):
            r = arena.ask(model, {"home": "CHA", "away": "POR"}, "brief", "key", arena.Budget(0, 1))
        self.assertTrue(r["abstained"])
        self.assertEqual(calls[1], (dict(model.reasoning), arena.MAX_TOKENS))


class EnglishReasons(unittest.TestCase):
    """Reasons are shown as written on the site, so they must be in English (Dec 23: the prompt asked for Chinese)."""
    game = {"home": "CHA", "away": "POR"}
    model = arena.MODELS[0]
    english = ('{"winner":"CHA","home_win_prob":0.6,"reason":"CHA wins the glass, 12% offensive rebound edge."}', {}, "m")
    chinese = ('{"winner":"POR","home_win_prob":0.4,"reason":"POR外线火力更强，主场优势有限。"}', {}, "m")

    def ask(self, side_effect, budget=None):
        with patch.object(arena, "_call", side_effect=side_effect) as call:
            return arena.ask(self.model, self.game, "brief", "key", budget or arena.Budget(0, 1)), call.call_count

    def test_english_detection(self):
        self.assertTrue(arena.english("DET's +4.5 net rating beats ATL's +0.1; 41.7% from three."))
        self.assertTrue(arena.english(None))
        for text in ("DET净效率更高", "DET wins，ATL loses", "ルーキー", "한국어"):
            self.assertFalse(arena.english(text), text)

    def test_prompt_asks_for_english(self):
        self.assertIn("English", arena.SYSTEM)

    def test_non_english_reason_is_asked_again(self):
        r, calls = self.ask([self.chinese, self.english])
        self.assertEqual(calls, 2)
        self.assertEqual((r["winner"], r["reason"]), ("CHA", "CHA wins the glass, 12% offensive rebound edge."))
        self.assertFalse(r["abstained"])
        self.assertIsNone(r["error"])

    def test_pick_stands_without_reason_when_retry_is_not_english(self):
        r, calls = self.ask([self.chinese, self.chinese])
        self.assertEqual(calls, 2)
        self.assertEqual((r["winner"], r["home_win_prob"], r["reason"]), ("POR", 0.4, None))
        self.assertFalse(r["abstained"])
        self.assertFalse(r["unavailable"])
        self.assertIsNone(r["error"])

    def test_pick_stands_when_retry_fails(self):
        r, _ = self.ask([self.chinese, ("no json", {}, "m")])
        self.assertEqual((r["winner"], r["reason"], r["abstained"], r["error"]), ("POR", None, False, None))
        r, _ = self.ask([self.chinese, requests.Timeout()])
        self.assertEqual((r["winner"], r["reason"], r["abstained"], r["unavailable"]), ("POR", None, False, False))

    def test_english_reason_needs_one_call(self):
        r, calls = self.ask([self.english])
        self.assertEqual(calls, 1)
        self.assertEqual(r["reason"], "CHA wins the glass, 12% offensive rebound edge.")
