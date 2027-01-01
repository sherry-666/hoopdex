"""Build an offline, prediction-free annotation pack from local video excerpts."""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

FORMAT = "tactical-lab-review-v1"


def _seconds(x):
    return type(x) in (float, int) and math.isfinite(x) and x >= 0


def clips(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("没有片段")
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("片段格式错误")
        key = row["id"]
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key) or key in seen:
            raise ValueError("片段编号为空、重复或含特殊字符")
        seen.add(key)
        if not isinstance(row["video"], str) or not row["video"].strip():
            raise ValueError(f"{key} 缺少视频名")
        if not (_seconds(row["start"]) and _seconds(row["end"]) and row["start"] < row["end"]):
            raise ValueError(f"{key} 时间范围不正确")
        yield {k: row[k] for k in ("id", "video", "start", "end")}


def read_review(path, actions, sides, types, zones, results):
    """Only explicitly completed classes take part, including confirmed negatives."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("请使用标注页导出的 JSON")
    rows = data["possessions"]
    clean = []
    for p, row in zip(list(clips(rows)), rows):
        key = p["id"]
        reviewed = row["reviewed"]
        if not isinstance(reviewed, list) or any(k not in actions.values() for k in reviewed):
            raise ValueError(f"{key} 完成状态错误")
        if not isinstance(row["events"], list):
            raise ValueError(f"{key} 动作列表错误")
        events = []
        for e in row["events"]:
            if not isinstance(e, dict) or e.get("action") not in actions.values():
                raise ValueError(f"{key} 动作错误")
            if not _seconds(e["t"]) or not p["start"] <= e["t"] < p["end"]:
                raise ValueError(f"{key} 动作不在片段范围内")
            if e.get("side") is not None and e["side"] not in sides.values():
                raise ValueError(f"{key} 球队错误")
            for role in ("jersey", "handler"):
                n = e.get(role)
                if n is not None and (not isinstance(n, str) or not re.fullmatch("[0-9]{1,2}", n)):
                    raise ValueError(f"{key} 号码错误")
            ev = {k: e.get(k) for k in ("t", "action", "side", "jersey")}
            if e["action"] == "screen":
                if e.get("side") == "defense" or (e.get("handler") and e["handler"] == e.get("jersey")):
                    raise ValueError(f"{key} 有球掩护需要两名不同的进攻球员")
                ev.update(side="offense", handler=e.get("handler"))
            if e["action"] == "shot":
                for k, allowed in (("type", types), ("zone", zones), ("made", results)):
                    if e.get(k) is not None and (e[k] not in allowed.values() or (k == "made" and type(e[k]) is not bool)):
                        raise ValueError(f"{key} 投篮字段 {k} 错误")
                    ev[k] = e.get(k)
            events.append(ev)
        if reviewed:
            clean.append(dict(p, reviewed=reviewed, positions=[], events=events))
    if not clean:
        raise ValueError("尚未勾选任何已标全的动作")
    return {"possessions": clean}


def page(rows, media):
    from possession_eval import ACTIONS, SHOT_TYPES, SHOT_ZONES, SIDES

    items = list(clips(rows))
    if len(items) != len(media):
        raise ValueError("视频和片段数量不匹配")
    config = dict(format=FORMAT, clips=items, media=media, actions=ACTIONS, sides=SIDES,
                  types=SHOT_TYPES, zones=SHOT_ZONES)
    template = Path(__file__).with_name("clip_review.html").read_text(encoding="utf-8")
    return template.replace("__REVIEW_DATA__", json.dumps(config, ensure_ascii=False).replace("<", "\\u003c"))


def build(manifest: Path, output: Path):
    rows = json.loads(manifest.read_text(encoding="utf-8"))
    items = list(clips(rows))
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory() as root:
        files = []
        for index, (clip, row) in enumerate(zip(items, rows)):
            source = manifest.parent / row["source"]
            if not source.is_file():
                raise FileNotFoundError(source)
            dest = Path(root) / f"clip-{index:04}.mp4"
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", str(clip["start"]),
                            "-i", str(source), "-t", str(clip["end"] - clip["start"]), "-map", "0:v:0",
                            "-an", "-map_metadata", "-1", "-vf", "scale=854:-2,fps=24", "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", "-crf", "25", "-preset", "veryfast", "-movflags",
                            "+faststart", "-abort_on", "empty_output", str(dest)], check=True)
            files.append(dest)
        html = page(rows, [p.name for p in files])
        with ZipFile(output, "x") as z:
            z.writestr("index.html", html)
            for file in files:
                z.write(file, file.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.manifest, args.output)
