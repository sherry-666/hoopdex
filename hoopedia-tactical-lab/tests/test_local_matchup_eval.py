import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from local_matchup_eval import score

event = dict(kind="screen_path", focus=4)
raw = dict(segments=[dict(key=k, start=2, end=6, local_matchups=[event, dict(event, focus=4.2)])
                     for k in ("a", "b", "c")])


def test_unreviewed_and_undefined_denominators_are_not_negatives():
    result = score(raw, dict(segments=[dict(key="a", reviewed=False, events=[])]))
    assert result["reviewed"] == 0
    assert result["by_kind"]["screen_path"] == dict(tp=0, fp=0, fn=0, precision=None, recall=None)


def test_one_hit_per_label_and_only_within_a_reviewed_clip():
    labels = dict(segments=[dict(key="a", reviewed=True, events=[dict(event, focus=4.1), dict(event, focus=5)]),
                            dict(key="b", reviewed=True, events=[])])
    result = score(raw, labels)
    assert result["skipped"] == 1
    assert result["by_kind"]["screen_path"] == dict(tp=1, fp=3, fn=1, precision=.25, recall=.5)


@pytest.mark.parametrize("change", [dict(key="bad"), dict(events=[dict(event, focus=7)]),
                                     dict(events=[dict(event, kind="unknown")])])
def test_bad_review_cannot_silently_change_the_score(change):
    with pytest.raises(ValueError):
        score(raw, dict(segments=[{**dict(key="a", reviewed=True, events=[]), **change}]))
