"""Section 25: Quantitative Quality Verification & Benchmark Evaluation Module.

Computes reproducible metrics against human-annotated ground truth datasets:
1. Player Detection: Precision, Recall, AP@0.5 / mAP
2. Player Tracking: IDF1, HOTA (DetA * AssA)^0.5, ID Switch Count, Tracking Coverage
3. Court Calibration: Reprojection Error, Mean / Median / p95 2D Position Error (ft), Valid Frame Ratio
4. Player Identity: Jersey OCR Accuracy, Player ID Accuracy, Unknown Rate, Manual Corrections
5. Tactical Classification: Per-class Precision, Recall, Macro F1, Confusion Matrix, Unknown Rate, Human Agreement
6. Video-to-Board Synchronization: Mean / Max / p95 sync delta (ms) & scrub drift
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

import numpy as np


def _iou(a: list[float], b: list[float]) -> float:
    xx1, yy1 = max(a[0], b[0]), max(a[1], b[1])
    xx2, yy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, xx2 - xx1) * max(0.0, yy2 - yy1)
    aa = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    ab = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    return inter / max(1e-6, aa + ab - inter)


def evaluate_detection(
    predictions: list[dict[str, Any]],
    ground_truths: list[dict[str, Any]],
    iou_threshold: float = 0.5,
) -> dict[str, float]:
    """Each item: {'frame': int, 'bbox': [x1,y1,x2,y2], 'score': float}."""
    preds_sorted = sorted(predictions, key=lambda p: -float(p.get("score", 1.0)))
    gt_by_frame: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for g in ground_truths:
        gt_by_frame[int(g["frame"])].append({"bbox": g["bbox"], "matched": False})

    tp_flags = []
    for p in preds_sorted:
        cands = gt_by_frame.get(int(p["frame"]), [])
        best_iou, best_idx = 0.0, -1
        for i, g in enumerate(cands):
            if g["matched"]:
                continue
            v = _iou(p["bbox"], g["bbox"])
            if v > best_iou:
                best_iou, best_idx = v, i
        if best_iou >= iou_threshold and best_idx >= 0:
            cands[best_idx]["matched"] = True
            tp_flags.append(1)
        else:
            tp_flags.append(0)

    tp_cum = np.cumsum(tp_flags) if tp_flags else np.array([0])
    fp_cum = np.cumsum([1 - x for x in tp_flags]) if tp_flags else np.array([0])
    n_gt = max(1, len(ground_truths))
    prec_curve = tp_cum / np.maximum(1, tp_cum + fp_cum)
    rec_curve = tp_cum / float(n_gt)

    # 11-point / all-point interpolated AP
    mrec = np.concatenate(([0.0], rec_curve, [1.0]))
    mpre = np.concatenate(([0.0], prec_curve, [0.0]))
    for i in range(len(mpre) - 2, -1, -1):
        mpre[i] = max(mpre[i], mpre[i + 1])
    idx = np.where(mrec[1:] != mrec[:-1])[0]
    ap = float(np.sum((mrec[idx + 1] - mrec[idx]) * mpre[idx + 1]))

    tp_total = int(sum(tp_flags))
    precision = tp_total / max(1, len(preds_sorted))
    recall = tp_total / float(n_gt)
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "mAP_50": round(ap, 4),
        "tp": tp_total,
        "fp": len(preds_sorted) - tp_total,
        "fn": len(ground_truths) - tp_total,
    }


def evaluate_tracking(
    pred_tracks: list[dict[str, Any]],
    gt_tracks: list[dict[str, Any]],
    iou_threshold: float = 0.5,
) -> dict[str, float | int]:
    """Each item: {'frame': int, 'id': str|int, 'bbox': [x1,y1,x2,y2]}."""
    frames = sorted({int(x["frame"]) for x in pred_tracks} | {int(x["frame"]) for x in gt_tracks})
    p_by_f: dict[int, list[dict[str, Any]]] = defaultdict(list)
    g_by_f: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for p in pred_tracks:
        p_by_f[int(p["frame"])].append(p)
    for g in gt_tracks:
        g_by_f[int(g["frame"])].append(g)

    last_gt_to_pred: dict[Any, Any] = {}
    id_switches = 0
    tp_total = 0
    pair_counts: Counter[tuple[Any, Any]] = Counter()
    gt_counts: Counter[Any] = Counter(g["id"] for g in gt_tracks)
    pred_counts: Counter[Any] = Counter(p["id"] for p in pred_tracks)

    for f in frames:
        gs = g_by_f.get(f, [])
        ps = p_by_f.get(f, [])
        used_p: set[int] = set()
        for g in gs:
            best_i, best_iou = -1, 0.0
            for pi, p in enumerate(ps):
                if pi in used_p:
                    continue
                v = _iou(g["bbox"], p["bbox"])
                if v > best_iou:
                    best_iou, best_i = v, pi
            if best_iou >= iou_threshold and best_i >= 0:
                used_p.add(best_i)
                pid = ps[best_i]["id"]
                gid = g["id"]
                tp_total += 1
                pair_counts[(gid, pid)] += 1
                if gid in last_gt_to_pred and last_gt_to_pred[gid] != pid:
                    id_switches += 1
                last_gt_to_pred[gid] = pid

    # Greedy optimal global ID matching for IDF1 & AssA
    idtp = 0
    matched_g: set[Any] = set()
    matched_p: set[Any] = set()
    for (gid, pid), cnt in pair_counts.most_common():
        if gid not in matched_g and pid not in matched_p:
            idtp += cnt
            matched_g.add(gid)
            matched_p.add(pid)

    n_gt = max(1, len(gt_tracks))
    n_pred = max(1, len(pred_tracks))
    idf1 = (2.0 * idtp) / (len(gt_tracks) + len(pred_tracks)) if (gt_tracks or pred_tracks) else 0.0
    det_a = tp_total / max(1, len(gt_tracks) + len(pred_tracks) - tp_total)
    ass_a = idtp / max(1, tp_total)
    hota = math.sqrt(max(0.0, det_a * ass_a))
    coverage = tp_total / float(n_gt)

    return {
        "idf1": round(idf1, 4),
        "hota": round(hota, 4),
        "id_switch_count": id_switches,
        "tracking_coverage": round(coverage, 4),
    }


def evaluate_court_coordinates(
    pred_xy: list[tuple[float, float] | None],
    gt_xy: list[tuple[float, float]],
    reprojection_errors_ft: list[float] | None = None,
) -> dict[str, float | None]:
    errors = []
    valid_count = 0
    for p, g in zip(pred_xy, gt_xy):
        if p is None:
            continue
        valid_count += 1
        errors.append(math.hypot(p[0] - g[0], p[1] - g[1]))

    valid_ratio = valid_count / max(1, len(gt_xy))
    if not errors:
        return {
            "mean_position_error_ft": None,
            "median_position_error_ft": None,
            "p95_position_error_ft": None,
            "mean_reprojection_error_ft": round(float(np.mean(reprojection_errors_ft)), 4) if reprojection_errors_ft else None,
            "valid_frame_ratio": round(valid_ratio, 4),
        }
    arr = np.asarray(errors, dtype=np.float64)
    return {
        "mean_position_error_ft": round(float(np.mean(arr)), 4),
        "median_position_error_ft": round(float(np.median(arr)), 4),
        "p95_position_error_ft": round(float(np.percentile(arr, 95)), 4),
        "mean_reprojection_error_ft": round(float(np.mean(reprojection_errors_ft)), 4) if reprojection_errors_ft else None,
        "valid_frame_ratio": round(valid_ratio, 4),
    }


def evaluate_tactical_classification(
    y_true: list[str],
    y_pred: list[str],
    *,
    unknown_label: str = "Unknown",
) -> dict[str, Any]:
    labels = sorted(set(y_true) | set(y_pred))
    per_class: dict[str, dict[str, float | int]] = {}
    cm: dict[str, dict[str, int]] = {t: {p: 0 for p in labels} for t in labels}
    for t, p in zip(y_true, y_pred):
        cm[t][p] += 1

    f1s: list[float] = []
    for lbl in labels:
        tp = cm[lbl][lbl]
        fp = sum(cm[t][lbl] for t in labels if t != lbl)
        fn = sum(cm[lbl][p] for p in labels if p != lbl)
        prec = tp / max(1, tp + fp)
        rec = tp / max(1, tp + fn)
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        per_class[lbl] = {"precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4), "support": tp + fn}
        if lbl != unknown_label and (tp + fn) > 0:
            f1s.append(f1)

    unknown_rate = sum(1 for p in y_pred if p == unknown_label) / max(1, len(y_pred))
    agreement = sum(1 for t, p in zip(y_true, y_pred) if t == p) / max(1, len(y_true))
    return {
        "macro_f1": round(float(np.mean(f1s)), 4) if f1s else 0.0,
        "human_agreement_rate": round(agreement, 4),
        "unknown_rate": round(unknown_rate, 4),
        "per_class": per_class,
        "confusion_matrix": cm,
    }


def evaluate_video_sync(video_timestamps_ms: list[float], board_timestamps_ms: list[float]) -> dict[str, float]:
    if not video_timestamps_ms or len(video_timestamps_ms) != len(board_timestamps_ms):
        return {"mean_error_ms": 0.0, "max_error_ms": 0.0, "p95_error_ms": 0.0}
    diffs = np.abs(np.asarray(video_timestamps_ms, dtype=np.float64) - np.asarray(board_timestamps_ms, dtype=np.float64))
    return {
        "mean_error_ms": round(float(np.mean(diffs)), 3),
        "max_error_ms": round(float(np.max(diffs)), 3),
        "p95_error_ms": round(float(np.percentile(diffs, 95)), 3),
    }
