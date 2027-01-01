"""Blind reviewer contract and frozen-run scoring."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import clip_review as cr
import possession_eval as pe


def clip(**overrides):
    data = dict(id="P01", video="game", start=12.5, end=15., reviewed=["screen"], events=[])
    return {**data, **overrides}


def draft(path, *rows):
    path.write_text(json.dumps(dict(format=cr.FORMAT, possessions=rows)))
    return path


def test_pack_has_neither_answers_nor_source_paths():
    page = cr.page([clip(video="</script>", source="/private/game.mp4", events=["ANSWER"])], ["clip-1.mp4"])
    assert "/private" not in page and "ANSWER" not in page
    assert "clip-1.mp4" in page and "\\u003c/script>" in page and "__REVIEW_DATA__" not in page


def test_review_and_frozen_score_only_completed_categories(tmp_path):
    event = dict(action="screen", t=13., jersey="00", handler="12", side="offense")
    path = draft(tmp_path / "draft.json", clip(events=[event]), clip(id="P02", reviewed=[]))
    label, = pe.read_labels(path)["possessions"]
    assert label["events"][0]["jersey"] == "00"
    base = tmp_path / "snapshot.json"
    payload = dict(events=[dict(action="shot", t=13.)], tracks=[])
    data = {"format": "tactical-lab-predictions-v1", "predictions": {"P01": clip(prediction=payload)}}
    base.write_text(json.dumps(data))
    assert pe.main(["score", str(path), "--baseline", str(base)]) == 0
    score = json.loads((tmp_path / "draft.report.json").read_text())
    assert score["reviewed"] == {"screen": 1}
    assert score["events"]["shot"]["predicted"] == 0
    assert score["mistakes"][0]["kind"] == "missed"
    assert score["tracking_at_events"][0]["timestamp"] is None
    data["predictions"]["P01"]["start"] = 0
    base.write_text(json.dumps(data))
    assert pe.main(["score", str(path), "--baseline", str(base)]) == 2


def test_confirmed_negative_counts_extras(tmp_path):
    labels = pe.read_labels(draft(tmp_path / "neg.json", clip()))
    res = pe.score(labels, {"P01": {"events": [{"action": "screen", "t": 13.}], "tracks": []}})
    assert res["events"]["screen"] == {"predicted": 1, "matched": 0, "labelled": 0}
    assert res["mistakes"][0]["kind"] == "extra"


@pytest.mark.parametrize("row", [clip(reviewed=[]), clip(reviewed=["foo"]), clip(start=float("nan")),
                                  clip(events=[dict(t=15., action="shot")]),
                                  clip(events=[dict(t=14., action="screen", handler="0", jersey="0")]),
                                  clip(events=[dict(t=14., action="screen", side="defense")]),
                                  clip(events=[dict(t=14., action="shot", made=1)])])
def test_reject_invalid_or_unreviewed_imports(tmp_path, row):
    with pytest.raises(pe.LabelErrors):
        pe.read_labels(draft(tmp_path / "invalid.json", row))


def test_snapshot_omits_paths_and_never_replaces_prior_run(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([clip(source="/private/example.mp4")]))
    snapshot = tmp_path / "predictions.json"
    stats = {"handler_frames": 10, "frontcourt_frames": 9, "proximity_frames": 3}
    raw = {"P01": {"events": [], "tracks": [], "screen_diagnostics": stats}}
    monkeypatch.setattr(pe, "load_predictions", lambda labels: (raw, ["example"]))
    assert pe.main(["freeze", str(manifest), str(snapshot)]) == 0
    assert pe.main(["freeze", str(manifest), str(snapshot)]) == 2
    assert "/private" not in snapshot.read_text()
    labels = pe.read_labels(draft(tmp_path / "labels.json", clip()))
    preds, notes = pe.load_baseline(snapshot, labels)
    assert "example" in notes
    assert "| P01 | 10 | 9 | 3 |" in pe.render_report(pe.score(labels, preds), notes)
