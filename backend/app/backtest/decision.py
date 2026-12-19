"""Decision-model baselines: what the chair records per option, without simulating the discussion.

  python -m backend.app.backtest.decision candidates <issue_map.json>...    # the candidate list, no engine runs
  python -m backend.app.backtest.decision fit <engine predictions.json>... [--kinds decision]   # (d) fitted chair model
  python -m backend.app.backtest.decision llm <engine predictions.json>...   # (e) LLM chair judgement
  python -m backend.app.backtest.decision export <predictions.json>... [--kinds decision]   # the app's likelihood model

Both read a case's issue map and actors (backtest/issue_map, backtest/actors) and write
backtest/predictions/<meeting>/<ai>.chair-fit.json / .chair-llm.json with the engine's ids and texts (e-<option>,
from the given engine predictions file): the judge's cached verdicts apply unchanged and the methods differ only in p.
Cases without engine runs use <ai>.candidates.json instead (every option, p 0, the engine's ids and texts): score it
once (backend.app.backtest.score) so the judge's verdicts, the labels of (d), are cached.

(d) Per option, features of the meeting's starting state (the engine's initial state, no discussion): weighted support,
backer share, heavy-weight objectors, operator backers, merit share of the Tdoc ledger, the chair's candidate (best
blend of merit and support), exclusive issue, 1/number of options, the issue's stake rank. Label: the judge matched the
option to a truth statement. Logistic regression (L2), leave-one-meeting-out: each meeting is predicted by a model
fitted on the other meetings only. Coefficients fitted on all meetings are printed (in-sample, for reading).
(e) One model call per issue (temperature 0): the issue, its options with backers, heavy-weight objectors and the
strongest Tdoc pros/cons, and a chair's view of how decisions are recorded; per option the probability that the
meeting agrees it. Answers cached under backtest/runs/<meeting>/<ai>/chair-llm/ (a rerun costs no call).
export: the app's likelihood model (backtest/decision_model.json): logistic regression on support + issue stake rank
(the best ranking on the backtest, AUC 0.64 over 5 meetings on decisions; no feature set beats the base rate on
calibration), fitted on all given cases, with its leave-one-meeting-out AUC/Brier and the case list. Refit = rerun and
commit the file.
"""
import argparse
import json
import pathlib
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List

import numpy as np

from ..meeting import engine as E
from ..meeting import merit as M
from .score import score

ROOT = pathlib.Path(__file__).resolve().parents[3]
FEATURES = ("support", "backers", "objectors", "operators", "merit", "candidate", "exclusive", "inv_options", "stake_rank")
L2 = 1.0

CHAIR_PROMPT = """You are an experienced 3GPP RAN2 chair. Below is ONE issue of an agenda item at this meeting: the
question, its options, who backs each option (weighted share of the companies with a position), which major companies
object, and the strongest pros and cons from the contributions.
Predict what the meeting records for this issue. How decisions are recorded in RAN2: an option is agreed only with
broad support and no sustained objection from a major company; a contested issue often ends without agreement (FFS,
postponed, revisited next meeting) or with a narrower agreement; when the answer depends on another working group
(RAN1, RAN3, SA2) RAN2 often waits or sends an LS; many proposals are simply not agreed.
For each option give the probability that the meeting agrees it (fully, as a working assumption, or with details FFS).
On an exclusive issue the probabilities sum to at most 1 (the rest: no agreement).
Answer JSON: {"p": {"I1.a": 0.0}, "reason": "<one sentence>"}"""


def _case(ref: pathlib.Path) -> dict:
    pred = json.loads(ref.read_text())
    slug = re.sub(r"[^\w.-]", "_", pred["meeting"])
    m = json.loads((ROOT / "backtest" / "issue_map" / slug / f"{pred['agenda_item']}.json").read_text())
    actors = json.loads((ROOT / "backtest" / "actors" / slug / f"{pred['agenda_item']}.json").read_text())
    return {"ref": ref, "pred": pred, "m": m, "actors": actors, "slug": slug}


def features(m: dict, actors: dict) -> Dict[str, List[float]]:
    """option id -> feature vector (FEATURES order), from the starting state."""
    cfg = E.CONFIG
    stake = {i["id"]: sum(v["weight"] for v in actors["companies"].values() if v["state"][i["id"]]["position"])
             for i in m["issues"]}
    order = sorted(stake, key=lambda i: -stake[i])
    out = {}
    for iss in m["issues"]:
        sim = E.IssueSim(m, actors, iss, cfg)
        ms = M.shares(sim.neutral_merit())
        cands = {d["option"] for d in sim.decisions()}
        n = len(sim.stake) or 1
        for o in sim.opts:
            fors = [c for c in sim.stake if sim.state[c]["stance"][o] > cfg["support_level"]]
            out[o] = [sim.support_of(o), len(fors) / n, len(sim.objectors(o)),
                      sum(sim.comp[c]["class"] == "operator" for c in fors), ms[o], float(o in cands),
                      float(iss.get("exclusive", True)), 1 / len(sim.opts),
                      1 - order.index(iss["id"]) / max(1, len(order) - 1)]
    return out


def labels(ref: pathlib.Path, kinds=None) -> Dict[str, int]:
    """option id -> 1 if the judge matched its prediction to a truth statement of the given kinds (cached verdicts)."""
    def no_judge(*a):
        raise SystemExit(f"uncached judge verdict needed for {ref}: score it first")
    hit = {x for v in score(ref, judge=no_judge, kinds=kinds)["matches"].values() for x in v["matches"]}
    return {p["option"]: int(p["id"] in hit) for p in json.loads(ref.read_text())["predictions"]}


def logistic(X: np.ndarray, y: np.ndarray, l2: float = L2, iters: int = 50):
    """L2-regularised logistic regression by Newton steps on standardised features: (mean, std, w, b)."""
    mu, sd = X.mean(0), X.std(0) + 1e-9
    Z = np.c_[(X - mu) / sd, np.ones(len(X))]
    w = np.zeros(Z.shape[1])
    reg = np.diag([l2] * (Z.shape[1] - 1) + [0.0])          # the intercept is not shrunk
    for _ in range(iters):
        p = 1 / (1 + np.exp(-Z @ w))
        g = Z.T @ (p - y) + reg @ w
        H = Z.T @ (Z * (p * (1 - p))[:, None]) + reg
        step = np.linalg.solve(H, g)
        w -= step
        if np.abs(step).max() < 1e-8:
            break
    return mu, sd, w[:-1], w[-1]


def predict(model, X: np.ndarray) -> np.ndarray:
    mu, sd, w, b = model
    return 1 / (1 + np.exp(-(((X - mu) / sd) @ w + b)))


def _write(case: dict, p: Dict[str, float], method: str) -> pathlib.Path:
    preds = [dict(x, p=round(float(p.get(x["option"], 0.0)), 3)) for x in case["pred"]["predictions"]]
    out = ROOT / "backtest" / "predictions" / case["slug"] / f"{case['pred']['agenda_item']}.{method}.json"
    out.write_text(json.dumps(case["pred"] | {"method": method, "predictions": preds}, ensure_ascii=False, indent=1) + "\n")
    return out


def fit(refs: List[pathlib.Path], kinds=None) -> None:
    cases = [_case(r) for r in refs]
    rows = []                                    # (meeting, case index, option, x, y)
    for k, c in enumerate(cases):
        fx, ys = features(c["m"], c["actors"]), labels(c["ref"], kinds)
        rows += [(c["pred"]["meeting"], k, o, fx[o], ys[o]) for o in fx if o in ys]
    for meeting in sorted({r[0] for r in rows}):
        train = [r for r in rows if r[0] != meeting]
        model = logistic(np.array([r[3] for r in train]), np.array([r[4] for r in train], float))
        for k in sorted({r[1] for r in rows if r[0] == meeting}):
            test = [r for r in rows if r[1] == k]
            p = dict(zip([r[2] for r in test], predict(model, np.array([r[3] for r in test]))))
            print(f"{meeting} {cases[k]['pred']['agenda_item']}: -> {_write(cases[k], p, 'chair-fit')}")
    _, _, w, b = logistic(np.array([r[3] for r in rows]), np.array([r[4] for r in rows], float))
    print(f"{len(rows)} options, {sum(r[4] for r in rows)} positive; coefficients on all meetings (standardised, in-sample):")
    print("  " + ", ".join(f"{f} {x:+.2f}" for f, x in zip(FEATURES, w)) + f", intercept {b:+.2f}")


MODEL_FEATURES = ("support", "stake_rank")
MODEL_FILE = ROOT / "backtest" / "decision_model.json"


def auc(y: np.ndarray, p: np.ndarray) -> float:
    pos, neg = p[y == 1], p[y == 0]
    return float((pos[:, None] > neg).mean() + 0.5 * (pos[:, None] == neg).mean())


def export(refs: List[pathlib.Path], kinds=None, out: pathlib.Path = MODEL_FILE) -> dict:
    idx = [FEATURES.index(f) for f in MODEL_FEATURES]
    X, Y, mt, cases = [], [], [], []
    for r in refs:
        c = _case(r)
        fx, ys = features(c["m"], c["actors"]), labels(r, kinds)
        cases.append(f"{c['pred']['meeting']} {c['pred']['agenda_item']}")
        for o in fx:
            if o in ys:
                X.append([fx[o][i] for i in idx]); Y.append(ys[o]); mt.append(c["pred"]["meeting"])
    X, Y, mt = np.array(X), np.array(Y, float), np.array(mt)
    lomo, const = np.zeros(len(Y)), np.zeros(len(Y))
    for meeting in set(mt):
        tr = mt != meeting
        lomo[~tr], const[~tr] = predict(logistic(X[tr], Y[tr]), X[~tr]), Y[tr].mean()
    mu, sd, w, b = logistic(X, Y)
    model = {"features": list(MODEL_FEATURES), "mean": mu.round(6).tolist(), "std": sd.round(6).tolist(),
             "weights": w.round(6).tolist(), "intercept": round(float(b), 6), "labels": kinds or "all statements",
             "options": len(Y), "positive": int(Y.sum()),
             "lomo": {"auc": round(auc(Y, lomo), 3), "brier": round(float(((lomo - Y) ** 2).mean()), 4),
                      "brier_base_rate": round(float(((const - Y) ** 2).mean()), 4)},
             "cases": cases}
    out.write_text(json.dumps(model, indent=1) + "\n")
    return model


def likelihood(m: dict, actors: dict, model: dict) -> Dict[str, float]:
    """option id -> the model's probability (a ranking score: not calibrated beyond the base rate)."""
    idx = [FEATURES.index(f) for f in model["features"]]
    mu, sd, w = (np.array(model[k]) for k in ("mean", "std", "weights"))
    return {o: float(1 / (1 + np.exp(-((np.array([x[i] for i in idx]) - mu) / sd @ w + model["intercept"]))))
            for o, x in features(m, actors).items()}


def _issue_text(m: dict, actors: dict, iss: dict) -> str:
    sim = E.IssueSim(m, actors, iss, E.CONFIG)
    lines = [f"ISSUE {iss['id']} {iss['title']}: {iss['question']} "
             f"({'exclusive: one option at most' if iss.get('exclusive', True) else 'options can coexist'})"]
    for o in iss["options"]:
        fors = sorted((c for c in sim.stake if sim.state[c]["stance"][o["id"]] > E.CONFIG["support_level"]),
                      key=lambda c: -sim.comp[c]["weight"])
        led = sorted((e for e in sim.ledger if e["option"] == o["id"]), key=lambda e: -len(e["companies"]))
        lines.append(f"{o['id']} {o['label']}\n  backers ({sim.support_of(o['id']):.0%} weighted): {', '.join(fors[:12]) or 'none'}"
                     f"\n  major objectors: {', '.join(sim.objectors(o['id'])) or 'none'}" +
                     "".join(f"\n  {e['polarity']} ({e['criterion']}, {', '.join(e['companies'][:3])}): {e['claim']}" for e in led[:4]))
    return "\n".join(lines)


def llm_chair(refs: List[pathlib.Path], llm: Callable = E._llm, workers: int = 4) -> None:
    for ref in refs:
        c = _case(ref)
        cache = ROOT / "backtest" / "runs" / c["slug"] / c["pred"]["agenda_item"] / "chair-llm"
        cache.mkdir(parents=True, exist_ok=True)

        def one(iss):
            f = cache / f"{iss['id']}.json"
            if not f.exists():
                user = f"MEETING {c['m']['meeting']}, agenda item {c['m']['agenda_item']}\n\n{_issue_text(c['m'], c['actors'], iss)}"
                out = llm([{"role": "system", "content": CHAIR_PROMPT}, {"role": "user", "content": user}], temperature=0.0)
                f.write_text(json.dumps(out, ensure_ascii=False, indent=1))
            got = json.loads(f.read_text())
            got = got.get("p") if isinstance(got, dict) else None
            ids = {o["id"] for o in iss["options"]}
            p = {o: min(1.0, max(0.0, float(v))) for o, v in (got.items() if isinstance(got, dict) else [])
                 if o in ids and isinstance(v, (int, float))}
            tot = sum(p.values())
            if iss.get("exclusive", True) and tot > 1:      # exclusive: at most one option can be agreed
                p = {o: v / tot for o, v in p.items()}
            return p
        with ThreadPoolExecutor(workers) as ex:
            p = {o: v for d in ex.map(one, c["m"]["issues"]) for o, v in d.items()}
        print(f"{c['pred']['meeting']} {c['pred']['agenda_item']}: -> {_write(c, p, 'chair-llm')}")


def candidates(issue_map: pathlib.Path) -> pathlib.Path:
    m = json.loads(issue_map.read_text())
    out = ROOT / "backtest" / "predictions" / re.sub(r"[^\w.-]", "_", m["meeting"]) / f"{m['agenda_item']}.candidates.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(E.predictions(m, [], "candidates"), ensure_ascii=False, indent=1) + "\n")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("cmd", choices=("candidates", "fit", "llm", "export"))
    ap.add_argument("refs", nargs="+", help="issue maps (candidates) or engine/candidates predictions files")
    ap.add_argument("--kinds", help="fit: label options by truth statements of these kinds only, e.g. decision")
    a = ap.parse_args()
    refs = [pathlib.Path(r) for r in a.refs]
    if a.cmd == "candidates":
        for r in refs:
            print(f"-> {candidates(r)}")
    elif a.cmd == "export":
        mdl = export(refs, a.kinds.split(",") if a.kinds else None)
        print(f"{mdl['options']} options, {mdl['positive']} positive; LOMO {mdl['lomo']} -> {MODEL_FILE}")
    else:
        fit(refs, a.kinds.split(",") if a.kinds else None) if a.cmd == "fit" else llm_chair(refs)


if __name__ == "__main__":
    main()
