"""The page of one AI model (/ai/<slug>): who it is, what its picks cost and how they turned out.

Everything here is computed from stored picks and final scores; PROFILES holds the few facts about each model that are
not in the database. Only facts that public sources agree on are listed: an unclear one is left out, not guessed."""

import re

from ballstats import ai_arena, arena_rank


def slug(name: str) -> str:
    """"Qwen3.7 Plus" -> "qwen3-7-plus". web/src/models.ts does the same."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _p(maker_en, maker_zh, released, about_en, about_zh, open_weights=None, context=None):
    """released: "YYYY-MM", or "YYYY" where sources differ on the month. context: tokens. None: not known for certain."""
    return {"maker": {"en": maker_en, "zh": maker_zh}, "released": released, "open_weights": open_weights,
            "context": context, "about": {"en": about_en, "zh": about_zh}}


M = 1_000_000
PROFILES = {
    "deepseek/deepseek-v4-pro-0813": _p("DeepSeek", "深度求索", "2026-08", "DeepSeek's large flagship model, 1.6 trillion parameters.",
                                        "深度求索的大号旗舰模型，1.6 万亿参数。", True, M),
    "qwen/qwen3.7-plus": _p("Alibaba", "阿里巴巴", "2026-06", "Alibaba's mid-priced Qwen model. It reads text, images and video.",
                            "阿里通义千问的中端模型，能读文字、图片和视频。", False, M),
    "anthropic/claude-haiku-5.5": _p("Anthropic", "Anthropic", "2026-10", "Anthropic's small, low-cost Claude.",
                                     "Anthropic 家小号、便宜的 Claude。", False),
    "google/gemini-3.8-flash": _p("Google", "谷歌", "2026-09", "A fast model in Google's Gemini family.",
                                  "谷歌 Gemini 家族里主打速度的一款。", False),
    "z-ai/glm-5.3": _p("Z.ai", "智谱", "2026-08", "Z.ai's large open model, 753 billion parameters.",
                       "智谱的大号开放模型，7530 亿参数。", True, M),
    "openai/gpt-6-luna": _p("OpenAI", "OpenAI", "2026-09", "The small, low-cost member of OpenAI's GPT-6 family.",
                            "OpenAI GPT-6 家族里小号、便宜的一款。", False),
    "x-ai/grok-4.3": _p("xAI", "xAI", "2026", "A reasoning model from xAI.", "xAI 的推理模型。", False, M),
    "moonshotai/kimi-k2.6": _p("Moonshot AI", "月之暗面", "2026-04", "Moonshot AI's open model.",
                               "月之暗面的开放模型。", True, 256_000),
    "meta-llama/llama-4-maverick": _p("Meta", "Meta", "2025-04", "Meta's open model from spring 2025, the oldest in the arena.",
                                      "Meta 在 2025 年春天发布的开放模型，擂台里年纪最大的一个。", True, M),
    "openai/gpt-6.2-sol": _p("OpenAI", "OpenAI", "2026-11", "The larger of the two OpenAI models here.",
                             "擂台上两款 OpenAI 模型里较大的一款。", False),
    "anthropic/claude-sonnet-5.5": _p("Anthropic", "Anthropic", "2026-09", "The larger of the two Claude models here.",
                                      "擂台上两款 Claude 里较大的一款。", False),
    "mistralai/mistral-5-flash": _p("Mistral AI", "Mistral AI", "2026-12", "A preview release from France's Mistral, 422 billion parameters.",
                                    "法国 Mistral 的预览版模型，4220 亿参数。", True, M),
    "deepseek/deepseek-v4.1-flash-1214": _p("DeepSeek", "深度求索", "2026-12", "DeepSeek's fast, low-cost model.",
                                            "深度求索主打快和便宜的模型。", True, M),
    "google/gemini-4-hydrogen": _p("Google", "谷歌", "2026-11", "The newer of the two Gemini models here.",
                                   "擂台上两款 Gemini 里较新的一款。", False, M),
    "thinkingmachines/inkling-2-mini": _p("Thinking Machines", "Thinking Machines", "2026-11",
                                          "A small open model, 26 billion parameters, made to run on a laptop.",
                                          "小号开放模型，260 亿参数，能在笔记本电脑上运行。", True),
    "minimax/minimax-m3.1-flash": _p("MiniMax", "MiniMax", "2026-10", "MiniMax's fast, low-cost model. It reads text, images and video.",
                                     "MiniMax 主打快和便宜的模型，能读文字、图片和视频。", None, M),
    "baidu/ernie-5.5-flash-preview": _p("Baidu", "百度", "2026-11", "A preview of Baidu's ERNIE 5.5, 280 billion parameters.",
                                        "百度文心 5.5 的预览版，2800 亿参数。", None, M),
    "tencent/hy4-flash": _p("Tencent", "腾讯", "2026-11", "The fast, low-cost member of Tencent's Hunyuan family.",
                            "腾讯混元家族里主打快和便宜的一款。"),
    "bytedance-seed/seed-2.0-mini": _p("ByteDance", "字节跳动", "2026-02", "The lightest model in ByteDance's Seed 2.0 family.",
                                       "字节跳动 Seed 2.0 家族里最轻的一款。", None, 256_000),
    "nvidia/nemotron-3.5-lightning": _p("NVIDIA", "英伟达", "2026-08", "A small open model from the chip maker, 30 billion parameters.",
                                        "芯片公司英伟达的小号开放模型，300 亿参数。", True, M),
}
BY_SLUG = {slug(m.name): m for m in ai_arena.MODELS}


def path(model_id: str) -> str | None:
    """The model's page, or None for one that no longer plays."""
    m = next((m for m in ai_arena.MODELS if m.id == model_id), None)
    return f"/ai/{slug(m.name)}" if m else None


def profile(m: "ai_arena.Model") -> dict:
    return {"id": m.id, "name": m.name, "slug": slug(m.name), **PROFILES[m.id],
            "thinking": ("enabled", False) not in m.reasoning, "price_in": m.price_in, "price_out": m.price_out}


def _call(g: dict, model: str) -> dict:
    """One finished game as this model saw it. right_n of n models named the winner."""
    v = g["picks"][model]
    named = [p["home"] for p in g["picks"].values() if p is not None]
    home_won = g["winner"] == g["home"]
    return {**{k: g[k] for k in ("game_id", "game_date", "home", "away", "home_score", "away_score", "winner")},
            "pick": None if v is None else g["home"] if v["home"] else g["away"],
            "prob": None if v is None else v["prob"] if v["home"] else 1 - v["prob"],
            "right_n": sum(h == home_won for h in named), "n": len(g["picks"])}


def review(calls: list[dict], early: dict[str, str], final: dict[str, str]) -> dict:
    """What stands out in the finished games. best: a right pick that the fewest models shared, and only if most of
    them missed. worst: the wrong pick it was surest of. flips: games where the last round changed the first pick."""
    named = [c for c in calls if c["pick"]]
    right = [c for c in named if c["pick"] == c["winner"]]
    wrong = [c for c in named if c["pick"] != c["winner"]]
    upset = [c for c in right if c["right_n"] * 2 < c["n"]]
    flipped = [c for c in calls if early.get(c["game_id"]) and final.get(c["game_id"])
               and early[c["game_id"]] != final[c["game_id"]]]
    return {"best": min(upset, key=lambda c: (c["right_n"] / c["n"], -c["prob"]), default=None),
            "worst": max(wrong, key=lambda c: c["prob"], default=None),
            "named": len(named), "right": len(right),
            "sure": round(sum(c["prob"] for c in named) / len(named), 4) if named else None,
            "home": sum(c["pick"] == c["home"] for c in named), "home_won": sum(c["winner"] == c["home"] for c in named),
            "upsets": len(upset), "flips": len(flipped),
            "flips_right": sum(final[c["game_id"]] == c["winner"] for c in flipped)}


def build(m: "ai_arena.Model", arena: dict, costs: list[dict], picks: list[dict]) -> dict:
    """arena: api.ai_arena_board(full=True). costs: every model's {model, usd, paid, tokens_in, tokens_out, since}.
    picks: this model's own rows {game_id, stage, winner, home_win_prob, reason, abstained}, first round first."""
    board, week = arena["boards"]["season"], arena["boards"]["last7"]
    ranking = board["ranking"]
    calls = [_call(g, m.id) for g in arena["games"] if m.id in g["picks"]]
    early = {p["game_id"]: p["winner"] for p in picks if p["stage"] == "early"}
    final = {p["game_id"]: p["winner"] for p in picks if p["stage"] == "final"}
    reasons = {p["game_id"]: p["reason"] for p in picks if p["reason"]}    # the later round wins, as in the grading
    seen = review(calls, early, final)
    for key in ("best", "worst"):
        if seen[key]:
            seen[key] = {**seen[key], "reason": reasons.get(seen[key]["game_id"])}
    for c in calls:
        first = early.get(c["game_id"])
        c["first"] = first if first and c["pick"] and first != c["pick"] else None
    same = [g for g in arena["games"] if m.id in g["picks"] and g["hoopedia"] is not None]
    hoopedia = arena_rank.line([(g["hoopedia"] >= 0.5, g["hoopedia"], g["winner"] == g["home"]) for g in same])
    by_model = {c["model"]: c for c in costs}
    each = {k: c["usd"] / c["paid"] for k, c in by_model.items() if c["paid"]}
    models = [x for x in ranking["order"] if x not in ("hoopedia", "consensus")]
    field = [{"id": x.id, "name": x.name, "cost": each.get(x.id),
              "hit_rate": ranking["lines"].get(x.id, {}).get("hit_rate"),
              "place": models.index(x.id) + 1 if x.id in models else None} for x in ai_arena.MODELS]
    mine = by_model.get(m.id)
    priced = sorted(f["cost"] for f in field if f["cost"] is not None)
    return {"model": profile(m), "season": arena["season"],
            "place": models.index(m.id) + 1 if m.id in models else None, "ranked": len(models),
            "shared": ranking["shared"], "ranked_line": ranking["lines"].get(m.id),
            "line": board["models"][m.id], "last7": week["models"][m.id], "hoopedia": hoopedia,
            "cost": {"usd": mine["usd"], "paid": mine["paid"], "each": each.get(m.id), "since": mine["since"],
                     "tokens_in": mine["tokens_in"], "tokens_out": mine["tokens_out"],
                     "place": priced.index(each[m.id]) + 1 if m.id in each else None, "priced": len(priced)} if mine else None,
            "field": field, "review": seen, "games": calls}
