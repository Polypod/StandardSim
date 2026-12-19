"""Decision-model baselines: logistic fit, starting-state features, LLM chair answers validated, shared candidates."""
import json

import numpy as np

from backend.app.backtest import decision as D
from backend.app.meeting import engine as E
from backend.tests.test_engine import ACTORS, ISSUE, M


def test_logistic_separates_and_shrinks():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(200, 2))
    y = (X[:, 0] + 0.1 * rng.normal(size=200) > 0).astype(float)
    model = D.logistic(X, y)
    assert model[2][0] > 2 and abs(model[2][1]) < 0.5                  # the informative feature carries the weight
    p = D.predict(model, np.array([[2.0, 0.0], [-2.0, 0.0]]))
    assert p[0] > 0.9 and p[1] < 0.1
    assert abs(D.logistic(X, y, l2=1e4)[2][0]) < 0.1                  # strong L2 shrinks to the base rate


def test_features_from_starting_state():
    fx = D.features(M, ACTORS)
    assert set(fx) == {"I1.a", "I1.b"} and all(len(v) == len(D.FEATURES) for v in fx.values())
    f = dict(zip(D.FEATURES, fx["I1.a"]))
    assert f["exclusive"] == 1 and f["inv_options"] == 0.5 and f["stake_rank"] == 1
    assert fx["I1.a"][D.FEATURES.index("candidate")] + fx["I1.b"][D.FEATURES.index("candidate")] == 1


def test_llm_chair_validates_and_keeps_engine_candidates(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "ROOT", tmp_path)
    for d in ("issue_map/M", "actors/M", "predictions/M"):
        (tmp_path / "backtest" / d).mkdir(parents=True)
    (tmp_path / "backtest/issue_map/M/9.3.1.1.json").write_text(json.dumps(M))
    (tmp_path / "backtest/actors/M/9.3.1.1.json").write_text(json.dumps(ACTORS))
    ref = tmp_path / "backtest/predictions/M/9.3.1.1.engine.json"
    ref.write_text(json.dumps(E.predictions(M, [{"I1": {"decisions": []}}], "engine")))
    calls = []

    def llm(messages, temperature=0.7, max_tokens=None):
        calls.append(messages)
        return {"p": {"I1.a": 0.9, "I1.b": 0.6, "I9.z": 1.0, "x": "high"}}   # exclusive, sums > 1, junk keys
    D.llm_chair([ref], llm=llm, workers=1)
    out = json.loads((tmp_path / "backtest/predictions/M/9.3.1.1.chair-llm.json").read_text())
    assert out["method"] == "chair-llm" and [x["id"] for x in out["predictions"]] == ["e-I1.a", "e-I1.b"]
    assert [x["p"] for x in out["predictions"]] == [0.6, 0.4]                # normalised to sum 1
    assert "Ericsson" in calls[0][1]["content"] and "major objectors" in calls[0][1]["content"]
    D.llm_chair([ref], llm=llm, workers=1)
    assert len(calls) == 1                                                    # cached answer reused


def test_candidates_list_every_option_like_the_engine(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "ROOT", tmp_path)
    im = tmp_path / "im.json"
    im.write_text(json.dumps(M))
    out = json.loads(D.candidates(im).read_text())
    eng = E.predictions(M, [{"I1": {"decisions": []}}], "engine")
    assert out["method"] == "candidates" and [(x["id"], x["text"], x["p"]) for x in out["predictions"]] == \
        [(x["id"], x["text"], 0.0) for x in eng["predictions"]]


def test_likelihood_applies_the_exported_model():
    fx = D.features(M, ACTORS)
    model = {"features": ["support", "stake_rank"], "mean": [0.0, 0.0], "std": [1.0, 1.0], "weights": [2.0, 0.0],
             "intercept": 0.0}
    p = D.likelihood(M, ACTORS, model)
    s = {o: fx[o][D.FEATURES.index("support")] for o in fx}
    assert set(p) == set(fx) and all(abs(p[o] - 1 / (1 + np.exp(-2 * s[o]))) < 1e-9 for o in p)
