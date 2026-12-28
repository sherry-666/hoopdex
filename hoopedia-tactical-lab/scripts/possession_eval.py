#!/usr/bin/env python3
"""Score Layer 1 (player positions) and Layer 2 (actions) against possessions labelled by a person.

    # 1. make the spreadsheet that a person fills in while watching the video
    backend/.venv/bin/python scripts/possession_eval.py template labels.xlsx

    # 2. compare the filled sheet with what the workbench stored for the same video
    backend/.venv/bin/python scripts/possession_eval.py score labels.xlsx

The answers must come from a person, never from the model under test. Positions and names that were
corrected by hand in the workbench are left out of the scores, as they are not the model's work.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from io import BytesIO
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

EVENT_TOL_S = 1.0       # a labelled and a predicted event further apart than this are not the same event
FRAME_TOL_S = 0.15      # nearest tracking sample accepted for a labelled moment
POSITION_GATE_FT = 10.0  # further apart than this is "missed" + "extra", not a large position error

SHEET_POSS, SHEET_EVENTS, SHEET_POS = "回合", "事件", "球员位置"
UNCLEAR = "看不清"

ACTIONS = {"投篮": "shot", "传球": "pass", "篮板": "rebound", "盖帽": "block", "抢断": "steal", "失误": "turnover"}
SIDES = {"进攻": "offense", "防守": "defense"}
SHOT_TYPES = {
    "接球投篮": "Catch and Shoot", "急停跳投": "Pull-Up", "后撤步": "Step Back", "后仰": "Fadeaway",
    "抛投": "Floater", "勾手": "Hook Shot", "上篮": "Driving Layup", "扣篮": "Dunk",
    "空中接力": "Alley-Oop", "补篮": "Putback",
}
SHOT_ZONES = {
    "合理冲撞区": "Restricted Area", "油漆区": "Paint (Non-RA)", "中距离": "Mid-Range",
    "底角三分": "Corner Three", "弧顶/侧翼三分": "Above Break Three", "后场": "Backcourt",
}
ZONE_ALIASES = {"In The Paint (Non-RA)": "Paint (Non-RA)"}  # the taxonomy and the recognizer spell it differently
RESULTS = {"进": True, "不进": False}
THREES = {"Corner Three", "Above Break Three", "Backcourt"}

POSS_COLS = ["回合", "视频", "开始", "结束", "传球全标了", "备注"]
EVENT_COLS = ["回合", "时间", "动作", "球队", "号码", "出手方式", "出手区域", "结果", "备注"]
POS_COLS = ["回合", "时间", "球队", "号码", "x", "y", "备注"]

INSTRUCTIONS = """\
怎么填
1. 自己看视频填，不要先看模型的结果，也不要让 AI 代填。看不清就选“看不清”或留空，不要猜。
2. 时间用视频播放器上的时间：可以写秒数（83.4），也可以写 分:秒（1:23.4）。误差在半秒以内就够用。

“回合”表：10 个回合，每个一行
· 视频：写上传到工作台时的文件名或标题，要一模一样。
· 开始、结束：这个回合在视频里的起止时间。
· 传球全标了：只有把这个回合的每一次传球都记进“事件”表，才选“是”。选“否”就不给传球打分。

“事件”表：每发生一次写一行
· 每个回合里的投篮、篮板、盖帽、抢断、失误都要记全，漏记会让模型被误判为多报。
· 时间：投篮和传球记球离手的瞬间，其他记发生的瞬间。
· 球队、号码：做这个动作的人。盖帽写盖帽的人，篮板写抢到的人，抢断写抢断的人。
· 出手方式、出手区域、结果：只有投篮需要填。
· 被抢断只记一行“抢断”，不用再记“失误”。投篮被盖，记一行“投篮”（不进）和一行“盖帽”。

“球员位置”表：先做前 3 个回合，每个回合挑 1 个瞬间
· 在能看清全部球员的画面暂停，把画面里每个球员双脚的位置，对照“球场图”读出 x 和 y。
· 同一个回合的所有球员要用同一个时间。看不到的球员那一行留空。
· 球场图的上方是离转播镜头远的边线，左右和转播画面一致。

填写示例（示例不要抄进表里）
事件：P01 | 0:08.4 | 投篮 | 进攻 | 30 | 接球投篮 | 底角三分 | 进
位置：P01 | 0:06.0 | 进攻 | 30 | 89 | 3
"""


# --------------------------------------------------------------------------- template


def court_map_png() -> bytes:
    """NBA court with a 5 ft grid, x 0-94 from left to right and y 0-50 from the far sideline down."""
    from app.pipeline.court_calibration import get_court_wireframe_polylines

    s, m = 14, 40
    img = np.full((50 * s + 2 * m, 94 * s + 2 * m, 3), 255, np.uint8)

    def px(x: float, y: float) -> tuple[int, int]:
        return int(round(m + x * s)), int(round(m + y * s))

    for x in range(0, 95, 5):
        cv2.line(img, px(x, 0), px(x, 50), (222, 222, 222) if x % 10 else (185, 185, 185), 1)
        for y in (-0.8, 52.2):
            cv2.putText(img, str(x), (px(x, y)[0] - 9, px(x, y)[1]), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (40, 40, 40), 1, cv2.LINE_AA)
    for y in range(0, 51, 5):
        cv2.line(img, px(0, y), px(94, y), (222, 222, 222) if y % 10 else (185, 185, 185), 1)
        for x in (-2.4, 94.6):
            cv2.putText(img, str(y), (px(x, y)[0], px(x, y)[1] + 5), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (40, 40, 40), 1, cv2.LINE_AA)
    for line in get_court_wireframe_polylines("NBA"):
        cv2.polylines(img, [np.array([px(*p) for p in line], np.int32)], False, (170, 80, 20), 2, cv2.LINE_AA)
    return cv2.imencode(".png", img)[1].tobytes()


def write_template(path: Path, possessions: int = 10, position_possessions: int = 3) -> None:
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "说明"
    ws.column_dimensions["A"].width = 110
    for r, line in enumerate(INSTRUCTIONS.splitlines(), 1):
        c = ws.cell(r, 1, line)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        if line and line[0] in "怎“填":
            c.font = Font(bold=True, size=13)

    ids = [f"P{i:02d}" for i in range(1, possessions + 1)]

    def sheet(name: str, cols: list[str], widths: list[int], rows: int, lists: dict[str, list[str]]):
        s = wb.create_sheet(name)
        for i, (col, w) in enumerate(zip(cols, widths), 1):
            c = s.cell(1, i, col)
            c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F4E79")
            s.column_dimensions[get_column_letter(i)].width = w
            if col in ("时间", "开始", "结束", "号码"):  # keep 1:23.4 and jersey 00 as typed
                for r in range(2, rows + 2):
                    s.cell(r, i).number_format = "@"
            if col in lists:
                dv = DataValidation(type="list", formula1='"' + ",".join(lists[col]) + '"', allow_blank=True, showErrorMessage=True)
                dv.error, dv.errorTitle = "请从下拉列表里选", "不在列表里"
                dv.add(f"{get_column_letter(i)}2:{get_column_letter(i)}{rows + 1}")
                s.add_data_validation(dv)
        s.freeze_panes = "A2"
        return s

    s = sheet(SHEET_POSS, POSS_COLS, [8, 36, 11, 11, 13, 30], possessions, {"传球全标了": ["是", "否"]})
    for r, pid in enumerate(ids, 2):
        s.cell(r, 1, pid)
        s.cell(r, 5, "否")
    sheet(SHEET_EVENTS, EVENT_COLS, [8, 11, 9, 9, 8, 13, 16, 9, 30], 300, {
        "回合": ids, "动作": list(ACTIONS), "球队": list(SIDES),
        "出手方式": [*SHOT_TYPES, UNCLEAR], "出手区域": [*SHOT_ZONES, UNCLEAR], "结果": [*RESULTS, UNCLEAR],
    })
    s = sheet(SHEET_POS, POS_COLS, [8, 11, 9, 8, 8, 8, 30], 200, {"回合": ids, "球队": list(SIDES)})
    r = 2
    for pid in ids[:position_possessions]:
        for side in SIDES:
            for _ in range(5):
                s.cell(r, 1, pid)
                s.cell(r, 3, side)
                r += 1
    s = wb.create_sheet("球场图")
    s["A1"] = "左右为 x（0 到 94 英尺），上下为 y（0 到 50 英尺）；上方是离转播镜头远的边线。每小格 5 英尺。"
    pic = Image(BytesIO(court_map_png()))
    pic.width, pic.height = int(pic.width * 0.8), int(pic.height * 0.8)
    s.add_image(pic, "A3")
    wb.save(path)


# --------------------------------------------------------------------------- reading the labels


class LabelErrors(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


def parse_time(v: Any) -> float:
    """Seconds from `83.4`, `"83.4"` or `"1:23.4"`."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValueError("时间请写成秒数或 分:秒，例如 83.4 或 1:23.4")
    try:
        parts = [float(p) for p in str(v).strip().replace("：", ":").split(":")]
    except ValueError:
        parts = []
    if not 1 <= len(parts) <= 3 or any(not math.isfinite(p) or p < 0 for p in parts) or any(p >= 60 for p in parts[1:]):
        raise ValueError(f"看不懂的时间“{v}”，请写成 83.4 或 1:23.4")
    out = 0.0
    for p in parts:
        out = out * 60 + p
    return out


def _jersey(v: Any) -> str | None:
    if v is None or str(v).strip() in ("", UNCLEAR):
        return None
    s = str(v).strip().lstrip("#")
    return s[:-2] if s.endswith(".0") else s


def read_labels(path: Path) -> dict[str, Any]:
    """Read a filled template. Raises LabelErrors listing every problem with its sheet and row."""
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True)
    bad: list[str] = []

    def rows(sheet: str, cols: list[str]):
        if sheet not in wb.sheetnames:
            bad.append(f"缺少“{sheet}”表")
            return
        it = wb[sheet].iter_rows(values_only=True)
        head = [str(h).strip() if h is not None else "" for h in next(it, ())]
        missing = [c for c in cols if c not in head]
        if missing:
            bad.append(f"“{sheet}”表缺少列：{'、'.join(missing)}")
            return
        for n, row in enumerate(it, 2):
            d = {c: row[head.index(c)] for c in cols}
            yield n, {k: (v.strip() or None) if isinstance(v, str) else v for k, v in d.items()}

    def pick(where: str, col: str, v: Any, table: dict[str, Any], *, optional: bool = False) -> Any:
        if v in table:
            return table[v]
        if not (optional and v in (None, UNCLEAR)):
            bad.append(f"{where}：“{col}”应为 {'、'.join(table)}，现在是“{v if v is not None else '空'}”")
        return None

    def when(where: str, v: Any) -> float | None:
        try:
            return parse_time(v)
        except ValueError as exc:
            bad.append(f"{where}：{exc}")
            return None

    poss: dict[str, dict[str, Any]] = {}
    for n, r in rows(SHEET_POSS, POSS_COLS):
        if r["视频"] is None and r["开始"] is None and r["结束"] is None:
            continue
        where = f"“{SHEET_POSS}”表第 {n} 行"
        pid, t0, t1 = str(r["回合"] or ""), when(where, r["开始"]), when(where, r["结束"])
        if not pid or pid in poss:
            bad.append(f"{where}：回合编号为空或重复（{pid or '空'}）")
            continue
        if r["视频"] is None:
            bad.append(f"{where}：没有填视频")
        if t0 is not None and t1 is not None and t1 <= t0:
            bad.append(f"{where}：结束时间要晚于开始时间")
        poss[pid] = {"id": pid, "video": str(r["视频"]), "start": t0, "end": t1,
                     "passes_complete": r["传球全标了"] == "是", "events": [], "positions": []}

    def owner(where: str, pid: Any, t: float | None) -> dict[str, Any] | None:
        p = poss.get(str(pid))
        if p is None:
            bad.append(f"{where}：回合“{pid if pid is not None else '空'}”在“{SHEET_POSS}”表里没有填")
        elif None not in (t, p["start"], p["end"]) and not p["start"] - 0.5 <= t <= p["end"] + 0.5:
            bad.append(f"{where}：时间 {t:g} 秒不在 {pid} 的范围内（{p['start']:g} 到 {p['end']:g} 秒）")
        return p

    for n, r in rows(SHEET_EVENTS, EVENT_COLS):
        if all(r[c] is None for c in EVENT_COLS if c != "回合"):
            continue
        where = f"“{SHEET_EVENTS}”表第 {n} 行"
        t = when(where, r["时间"])
        p = owner(where, r["回合"], t)
        ev = {"action": pick(where, "动作", r["动作"], ACTIONS), "t": t, "jersey": _jersey(r["号码"]),
              "side": pick(where, "球队", r["球队"], SIDES, optional=True)}
        if ev["action"] == "shot":
            ev["type"] = pick(where, "出手方式", r["出手方式"], SHOT_TYPES, optional=True)
            ev["zone"] = pick(where, "出手区域", r["出手区域"], SHOT_ZONES, optional=True)
            ev["made"] = pick(where, "结果", r["结果"], RESULTS, optional=True)
        if p is not None:
            p["events"].append(ev)

    for n, r in rows(SHEET_POS, POS_COLS):
        if all(r[c] is None for c in ("x", "y", "时间", "号码")):
            continue
        where = f"“{SHEET_POS}”表第 {n} 行"
        t = when(where, r["时间"])
        p = owner(where, r["回合"], t)
        side = pick(where, "球队", r["球队"], SIDES)
        try:
            x, y = float(r["x"]), float(r["y"])
            if not (-5 <= x <= 99 and -5 <= y <= 55):
                raise ValueError
        except (TypeError, ValueError):
            bad.append(f"{where}：x 应在 0 到 94，y 应在 0 到 50")
            continue
        if p is not None:
            p["positions"].append({"t": t, "side": side, "jersey": _jersey(r["号码"]), "x": x, "y": y})

    if not poss and not bad:
        bad.append("“回合”表还没有填任何回合")
    if bad:
        raise LabelErrors(bad)
    return {"possessions": list(poss.values())}


# --------------------------------------------------------------------------- reading the model's output


def predictions_from_payloads(payloads: list[dict[str, Any]], start: float, end: float) -> dict[str, Any]:
    """Reduce workbench tracking payloads to the model's own events and positions in [start, end]."""
    events: list[dict[str, Any]] = []
    tracks: list[dict[str, Any]] = []
    for pl in payloads:
        meta = {str(t["track_id"]): t for t in pl.get("tracks") or []}

        def who(tid: Any) -> dict[str, Any]:
            t = meta.get(str(tid), {})
            manual = t.get("identity_source") == "manual" or bool(t.get("is_confirmed"))
            return {"jersey": _jersey(t.get("jersey_number")), "side": t.get("team_side"), "manual_identity": manual}

        for e in pl.get("events") or []:
            t = float(e["start_time"])
            if e.get("event_type") not in ACTIONS.values() or e.get("source") == "manual" or not start - 0.5 <= t <= end + 0.5:
                continue
            zone = e.get("shot_zone")
            events.append({"action": e["event_type"], "t": t, **who(e.get("actor_track_id")), "type": e.get("shot_type"),
                           "zone": ZONE_ALIASES.get(zone, zone), "made": e.get("shot_made"), "confidence": e.get("confidence")})
        for tid, pts in (pl.get("trajectories") or {}).items():
            tracks.append({**who(tid), "points": [
                (float(p["timestamp"]), float(p["court_x"]), float(p["court_y"]), p.get("observation_state"))
                for p in pts if p.get("court_x") is not None and p.get("court_y") is not None
            ]})
    # The recognizer stores every steal a second time as a turnover; the labels hold it once, as a steal
    steals = [e["t"] for e in events if e["action"] == "steal"]
    events = [e for e in events if not (e["action"] == "turnover" and any(abs(e["t"] - t) < 0.05 for t in steals))]
    return {"events": sorted(events, key=lambda e: e["t"]), "tracks": tracks}


def load_predictions(labels: dict[str, Any]) -> tuple[dict[str, dict[str, Any] | None], list[str]]:
    """Per labelled possession: the model's output from the workbench database, or None if it was not processed."""
    from app.config import get_settings

    url = get_settings().database_url
    if url.startswith("sqlite:///") and not Path(url.removeprefix("sqlite:///")).exists():
        raise FileNotFoundError(f"找不到工作台数据库：{url.removeprefix('sqlite:///')}")

    from app.database import SessionLocal
    from app.models import Possession, Video
    from app.pipeline.orchestrator import get_effective_tracking

    def names(v: Any) -> set[str]:
        return {s.casefold() for n in (v.title, v.original_filename) if n for s in (n.strip(), Path(n.strip()).stem)}

    out: dict[str, dict[str, Any] | None] = {}
    notes: list[str] = []
    with SessionLocal() as db:
        videos = db.query(Video).order_by(Video.created_at.desc()).all()
        for p in labels["possessions"]:
            out[p["id"]] = None
            hits = [v for v in videos if p["video"].strip().casefold() in names(v)]
            if not hits:
                notes.append(f"{p['id']}：工作台里没有叫“{p['video']}”的视频")
                continue
            if len(hits) > 1:
                notes.append(f"{p['id']}：有 {len(hits)} 个叫“{p['video']}”的视频，用的是最近上传的一个")
            rows = db.query(Possession).filter(
                Possession.video_id == hits[0].id, Possession.start_time < p["end"], Possession.end_time > p["start"],
                Possession.tracking_parquet_path.is_not(None),
            ).all()
            if not rows:
                notes.append(f"{p['id']}：模型还没有处理这段视频")
                continue
            covered = sum(max(0.0, min(r.end_time, p["end"]) - max(r.start_time, p["start"])) for r in rows)
            if covered < 0.9 * (p["end"] - p["start"]):
                notes.append(f"{p['id']}：模型只处理了这个回合的一部分，没处理到的内容会算作漏掉")
            out[p["id"]] = predictions_from_payloads(
                [get_effective_tracking(db, r.id, apply_edits=False)[0] for r in rows], p["start"], p["end"])
    return out, notes


# --------------------------------------------------------------------------- scoring


def _assign(cost: np.ndarray, gate: float) -> list[tuple[int, int]]:
    """Best one-to-one pairing in which every pair costs at most `gate`; as many pairs as possible first."""
    if not cost.size:
        return []
    r, c = linear_sum_assignment(np.where(cost <= gate, cost, 1e6))
    return [(int(i), int(j)) for i, j in zip(r, c) if cost[i, j] <= gate]


def _same_player(g: dict[str, Any], p: dict[str, Any]) -> bool:
    return g["jersey"] == p["jersey"] and (g["side"] is None or g["side"] == p["side"])


def score(labels: dict[str, Any], preds: dict[str, dict[str, Any] | None]) -> dict[str, Any]:
    det = {a: {"labelled": 0, "predicted": 0, "matched": 0} for a in ACTIONS.values()}
    fields = {k: {"right": 0, "total": 0, "no_answer": 0} for k in ("type", "zone", "three", "made", "player")}
    confusion: dict[str, Counter] = {"type": Counter(), "zone": Counter()}
    pos = {"labelled": 0, "found": 0, "extra": 0, "side_right": 0, "side_total": 0, "moments": 0, "moments_without_data": 0}
    errors_ft: list[float] = []
    mistakes: list[dict[str, Any]] = []
    scored: list[str] = []

    def field(name: str, truth: Any, guess: Any, right: bool) -> None:
        f = fields[name]
        f["total"] += 1
        f["right"] += right
        f["no_answer"] += guess is None

    for p in labels["possessions"]:
        pr = preds.get(p["id"])
        if pr is None:
            continue
        scored.append(p["id"])
        for a in det:
            if a == "pass" and not p["passes_complete"]:
                continue
            gt, pd_ = ([e for e in src if e["action"] == a] for src in (p["events"], pr["events"]))
            pairs = _assign(np.array([[abs(g["t"] - q["t"]) for q in pd_] for g in gt]), EVENT_TOL_S)
            det[a]["labelled"] += len(gt)
            det[a]["predicted"] += len(pd_)
            det[a]["matched"] += len(pairs)

            def note(t: float, kind: str, truth: Any = None, guess: Any = None) -> None:
                mistakes.append({"possession": p["id"], "video": p["video"], "t": round(t, 2), "action": a,
                                 "kind": kind, "truth": truth, "guess": guess})

            for i in set(range(len(gt))) - {i for i, _ in pairs}:
                note(gt[i]["t"], "missed")
            for j in set(range(len(pd_))) - {j for _, j in pairs}:
                note(pd_[j]["t"], "extra")
            for i, j in pairs:
                g, q = gt[i], pd_[j]
                if g["jersey"] is not None and not q["manual_identity"]:
                    ok = _same_player(g, q)
                    field("player", g["jersey"], q["jersey"], ok)
                    if not ok:
                        note(g["t"], "player", g["jersey"], q["jersey"])
                if a != "shot":
                    continue
                for k in ("type", "zone", "made"):
                    if g[k] is None:
                        continue
                    field(k, g[k], q[k], g[k] == q[k])
                    if k in confusion:
                        confusion[k][(g[k], q[k])] += 1
                    if g[k] != q[k]:
                        note(g["t"], k, g[k], q[k])
                if g["zone"] is not None:
                    field("three", None, q["zone"], q["zone"] is not None and (g["zone"] in THREES) == (q["zone"] in THREES))

        for t in sorted({g["t"] for g in p["positions"]}):
            gt = [g for g in p["positions"] if g["t"] == t]
            now = []
            for tr in pr["tracks"]:
                near = min(tr["points"], key=lambda q: abs(q[0] - t), default=None)
                if near and abs(near[0] - t) <= FRAME_TOL_S and near[3] != "manual" and tr["side"] not in ("referee", "bench_or_crowd"):
                    now.append({**tr, "x": near[1], "y": near[2]})
            pos["moments"] += 1
            pos["moments_without_data"] += not now
            pairs = _assign(np.array([[math.hypot(g["x"] - q["x"], g["y"] - q["y"]) for q in now] for g in gt]), POSITION_GATE_FT)
            pos["labelled"] += len(gt)
            pos["found"] += len(pairs)
            pos["extra"] += len(now) - len(pairs)
            for i, j in pairs:
                errors_ft.append(math.hypot(gt[i]["x"] - now[j]["x"], gt[i]["y"] - now[j]["y"]))
                if not now[j]["manual_identity"]:
                    pos["side_total"] += 1
                    pos["side_right"] += gt[i]["side"] == now[j]["side"]

    if errors_ft:
        pos["error_ft"] = {"median": round(float(np.median(errors_ft)), 2), "p95": round(float(np.percentile(errors_ft, 95)), 2),
                           "max": round(max(errors_ft), 2)}
    return {
        "possessions": {"labelled": len(labels["possessions"]), "scored": scored},
        "events": det, "fields": fields, "positions": pos,
        "confusion": {k: [{"truth": a, "guess": b, "n": n} for (a, b), n in c.most_common()] for k, c in confusion.items()},
        "mistakes": sorted(mistakes, key=lambda m: (m["possession"], m["t"])),
    }


# --------------------------------------------------------------------------- report


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a rate; stays honest for the small samples of a trial."""
    if n == 0:
        return 0.0, 1.0
    p, d = k / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, mid - half), min(1.0, mid + half)


def _rate(k: int, n: int) -> str:
    if n == 0:
        return "没有样本"
    lo, hi = wilson(k, n)
    return f"{k}/{n}（{k / n:.0%}，真实水平大约在 {lo:.0%} 到 {hi:.0%}）"


def _clock(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def render_report(res: dict[str, Any], notes: list[str]) -> str:
    zh_action = {v: k for k, v in ACTIONS.items()}
    zh = {**{v: k for k, v in SHOT_TYPES.items()}, **{v: k for k, v in SHOT_ZONES.items()}, True: "进", False: "不进", None: "没给出"}
    n_scored, n_all = len(res["possessions"]["scored"]), res["possessions"]["labelled"]
    out = ["# 模型评测报告", "", f"标注了 {n_all} 个回合，其中 {n_scored} 个有模型结果并参与打分。"]
    if n_scored < 50:
        out.append("样本很少，这份报告适合找问题，不适合当作正式准确率。")
    if notes:
        out += ["", "**注意**", "", *[f"- {n}" for n in notes]]

    out += ["", "## 动作有没有找到", "", "| 动作 | 真实发生的，找到了多少 | 模型报出的，有多少是真的 |", "|---|---|---|"]
    for a, d in res["events"].items():
        if d["labelled"] or d["predicted"]:
            out.append(f"| {zh_action[a]} | {_rate(d['matched'], d['labelled'])} | {_rate(d['matched'], d['predicted'])} |")
    out += ["", "## 找到的动作，细节对不对", "", "| 项目 | 答对 | 其中没给出答案 |", "|---|---|---|"]
    for k, name in (("type", "出手方式"), ("zone", "出手区域"), ("three", "两分还是三分"), ("made", "进没进"), ("player", "是谁（号码和球队）")):
        f = res["fields"][k]
        out.append(f"| {name} | {_rate(f['right'], f['total'])} | {f['no_answer']} |")
    for k, name in (("type", "出手方式"), ("zone", "出手区域")):
        wrong = [c for c in res["confusion"][k] if c["truth"] != c["guess"]]
        if wrong:
            out += ["", f"**{name}最常见的错误**", "", *[f"- {zh.get(c['truth'], c['truth'])} → 认成 {zh.get(c['guess'], c['guess'])}：{c['n']} 次" for c in wrong[:5]]]

    p = res["positions"]
    out += ["", "## 球员位置", ""]
    if p["labelled"]:
        out += [f"- 找到的球员：{_rate(p['found'], p['labelled'])}", f"- 多出来的球员：{p['extra']} 个（可能是误检，也可能是模型推测的画面外球员）"]
        if "error_ft" in p:
            e = p["error_ft"]
            out += [f"- 位置误差：一半在 {e['median']} 英尺以内，95% 在 {e['p95']} 英尺以内，最大 {e['max']} 英尺",
                    f"- 攻守方分对：{_rate(p['side_right'], p['side_total'])}"]
        if p["moments_without_data"]:
            out.append(f"- 有 {p['moments_without_data']} 个瞬间模型没有任何球员位置")
        out.append(f"- 人对照球场图读位置，本身也会有误差；相差超过 {POSITION_GATE_FT:g} 英尺的算没找到")
    else:
        out.append("没有标注球员位置。")

    out += ["", "## 逐条错误（可以按时间回看视频）", ""]
    if res["mistakes"]:
        kinds = {"missed": "漏掉了", "extra": "多报了", "type": "出手方式错", "zone": "出手区域错", "made": "进没进错", "player": "球员错"}
        out += ["| 回合 | 视频时间 | 动作 | 问题 | 正确答案 | 模型给的 |", "|---|---|---|---|---|---|"]
        for m in res["mistakes"]:
            blank = m["kind"] in ("missed", "extra")
            show = (lambda v: "没认出" if v is None else f"{v} 号") if m["kind"] == "player" else (lambda v: zh.get(v, v))
            out.append(f"| {m['possession']} | {_clock(m['t'])} | {zh_action[m['action']]} | {kinds[m['kind']]} | "
                       f"{'' if blank else show(m['truth'])} | {'' if blank else show(m['guess'])} |")
    else:
        out.append("没有错误。")
    out += ["", f"对齐规则：时间相差 {EVENT_TOL_S:g} 秒以内的同类动作算同一个。标为“看不清”的项目不打分，工作台里人工改过的位置和号码也不打分。", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("template", help="make an empty labelling spreadsheet")
    t.add_argument("path", type=Path)
    t.add_argument("--possessions", type=int, default=10)
    s = sub.add_parser("score", help="score the workbench's results against a filled spreadsheet")
    s.add_argument("path", type=Path)
    a = ap.parse_args(argv)

    if a.cmd == "template":
        if a.path.exists():
            print(f"{a.path} 已经存在，为了不覆盖已填的内容，请换一个文件名", file=sys.stderr)
            return 2
        write_template(a.path, a.possessions)
        print(f"已生成 {a.path}")
        return 0

    try:
        labels = read_labels(a.path)
        preds, notes = load_predictions(labels)
    except LabelErrors as exc:
        print("标注表需要先改这些地方：", *[f"- {p}" for p in exc.problems], sep="\n", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 2
    if not any(preds.values()):
        print("没有可以打分的回合：", *[f"- {n}" for n in notes], sep="\n", file=sys.stderr)
        return 2
    res = score(labels, preds)
    report = render_report(res, notes)
    md = a.path.with_suffix(".report.md")
    md.write_text(report, encoding="utf-8")
    a.path.with_suffix(".report.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(report)
    print(f"已保存 {md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
