"""Scoring: matching via a judge (cached), recall/precision/F1, status accuracy, Brier."""
import json

from backend.app.backtest import score as sc

TRUTH = [
    {"id": "M/1/A1", "text": "6G RLC supports polling.", "status": "agreed", "subitems": []},
    {"id": "M/1/A2", "text": "Do not study per-packet marking.", "status": "agreed", "subitems": []},
    {"id": "M/1/A3", "text": "Length field always present in DL.", "status": "working_assumption", "subitems": []},
]
PREDS = [
    {"id": "p1", "text": "RLC polling is supported", "status": "agreed", "p": 0.9},
    {"id": "p2", "text": "Per-packet marking is studied", "status": "agreed", "p": 0.7},   # opposite of A2
    {"id": "p3", "text": "DL MAC subPDUs always carry an L field", "status": "agreed", "p": 0.4},
]
ANSWERS = {"6G RLC supports polling.": ["p1"], "Do not study per-packet marking.": [],
           "Length field always present in DL.": ["p3"]}


def fake_judge(calls):
    def judge(truth, cands):
        calls.append(truth)
        return {"matches": ANSWERS[truth] + ["not-a-candidate"], "reason": "fake"}
    return judge


def test_metrics_and_cache(tmp_path):
    calls = []
    cache = tmp_path / "cache.json"
    m = sc.match(TRUTH, PREDS, fake_judge(calls), cache)
    assert m["M/1/A1"]["matches"] == ["p1"]          # ids not among the candidates are dropped
    r = sc.metrics(TRUTH, PREDS, m)
    assert (r["found"], r["positive"]) == (1, 2)      # A3's match has p 0.4: below the threshold
    assert r["recall"] == 1 / 3 and r["precision"] == 1 / 2
    assert abs(r["f1"] - 0.4) < 1e-9
    assert r["status_accuracy"] == 1.0
    # p1 matched (0.1^2), p2 unmatched (0.7^2), p3 matched (0.6^2), A2 uncovered (1)
    assert abs(r["brier"] - (0.01 + 0.49 + 0.36 + 1.0) / 4) < 1e-9
    sc.match(TRUTH, PREDS, fake_judge(calls), cache)
    assert len(calls) == 3                            # second run: all from the cache


def test_score_skips_rejected_truth(tmp_path):
    truth_dir = tmp_path / "truth" / "M"
    truth_dir.mkdir(parents=True)
    rejected = dict(TRUTH[1], confirmed=False)
    (truth_dir / "1.json").write_text(json.dumps({"statements": [TRUTH[0], rejected, TRUTH[2]]}))
    pred = tmp_path / "pred.json"
    pred.write_text(json.dumps({"meeting": "M", "agenda_item": "1", "method": "t", "predictions": PREDS}))
    r = sc.score(pred, tmp_path / "truth", fake_judge([]), tmp_path / "cache.json")
    assert r["truth"] == 2 and r["unconfirmed"] == 2 and r["recall"] == 0.5


def test_numbers_map_back_to_ids():
    cands = [{"id": "t1"}, {"id": "r7"}, {"id": "x"}]
    assert sc._numbers_to_ids([2, "[3]", "t1", 2, 9, "none"], cands) == ["r7", "x", "t1"]
    assert sc._numbers_to_ids(3, cands) == ["x"]
