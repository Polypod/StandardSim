"""Score predicted outcomes of one agenda item against its ground truth.

  python -m backend.app.backtest.score <predictions.json> [--truth backtest/truth] [--out <report.md>]

Predictions (any method: baseline, simulation): {"meeting", "agenda_item", "method", "predictions": [{"id", "text",
"status": "agreed"|"working_assumption", "p": 0..1, "topic"?, "tdocs"?}]}.
Agreements are reworded proposals with no shared ids, so an LLM judge decides per truth statement which predictions
state the same decision (same content and direction). Verdicts are cached (backtest/judge_cache.json, keyed by both
texts), so a rerun is offline and deterministic. Truth statements a reviewer rejected (confirmed: false) are left out.

Metrics (threshold p >= 0.5): recall (truth statements found), precision (predictions that match a truth statement),
F1, status accuracy (agreed vs working assumption, over found statements), Brier over predictions (y = matched) plus
one term per truth statement no prediction covers (p = 0, y = 1). --kinds decision scores against the truth statements
of those kinds only (ground_truth tag); verdicts are per statement, so a filter needs no new judge call.
"""
import argparse
import hashlib
import json
import pathlib
import re
from typing import Callable, Dict, List

ROOT = pathlib.Path(__file__).resolve().parents[3]
JUDGE_PROMPT = """You compare decisions of a 3GPP working group meeting.
TRUTH is one decision the meeting recorded. CANDIDATES are predicted decisions, each with an id.
A candidate matches when it states the same decision: the same technical content and the same direction (supporting,
excluding, deferring). Wording, detail level and examples may differ; a candidate that covers TRUTH as one part of a
broader statement matches. A candidate on the same topic with a different or opposite outcome does not match.
Answer JSON: {"matches": [numbers of matching candidates], "reason": "<one sentence>"}"""


def _key(truth: str, cands: List[dict]) -> str:
    blob = json.dumps([truth, sorted((c["id"], c["text"]) for c in cands)], ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


def llm_judge(truth: str, cands: List[dict]) -> dict:
    """Candidates go out numbered 1..n (models answer with bare numbers whatever the id looks like) and come back
    as their ids; anything that is not a candidate's number is dropped."""
    from ..utils.llm_client import LLMClient
    msg = "TRUTH: " + truth + "\n\nCANDIDATES:\n" + "\n".join(f"[{i}] {c['text']}" for i, c in enumerate(cands, 1))
    v = LLMClient().chat_json([{"role": "system", "content": JUDGE_PROMPT}, {"role": "user", "content": msg}],
                              temperature=0, max_tokens=2048)
    return {"matches": _numbers_to_ids(v.get("matches", []), cands), "reason": v.get("reason", ""), "raw": v}


def _numbers_to_ids(raw, cands: List[dict]) -> List[str]:
    out = []
    for m in raw if isinstance(raw, list) else [raw]:
        digits = re.sub(r"\D", "", str(m))
        if digits and 1 <= int(digits) <= len(cands) and cands[int(digits) - 1]["id"] not in out:
            out.append(cands[int(digits) - 1]["id"])
    return out


def _truth_text(s: dict) -> str:
    return " ".join([s["text"]] + s.get("subitems", []))


def match(truth: List[dict], preds: List[dict], judge: Callable = llm_judge, cache_path=None) -> Dict[str, dict]:
    """truth id -> {"matches": [prediction ids], "reason"}; judged once per (truth text, candidate set)."""
    cache_path = pathlib.Path(cache_path or ROOT / "backtest" / "judge_cache.json")
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    ids = {p["id"] for p in preds}
    out = {}
    for s in truth:
        k = _key(_truth_text(s), preds)
        if k not in cache:
            v = judge(_truth_text(s), preds) if preds else {"matches": [], "reason": "no predictions"}
            cache[k] = {"matches": [m for m in v.get("matches", []) if m in ids], "reason": v.get("reason", ""),
                        "raw": v.get("raw")}
            cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=1))
        out[s["id"]] = cache[k]
    return out


def metrics(truth: List[dict], preds: List[dict], matches: Dict[str, dict], threshold: float = 0.5) -> dict:
    by_id = {p["id"]: p for p in preds}
    positive = {p["id"] for p in preds if p["p"] >= threshold}
    matched_preds = {m for v in matches.values() for m in v["matches"]}
    found = [s for s in truth if set(matches[s["id"]]["matches"]) & positive]
    status_ok = [s for s in found
                 if any(by_id[m]["status"] == s["status"] for m in matches[s["id"]]["matches"] if m in positive)]
    recall = len(found) / len(truth) if truth else None
    precision = len(positive & matched_preds) / len(positive) if positive else None
    f1 = (2 * precision * recall / (precision + recall)) if precision and recall else 0.0
    uncovered = [s for s in truth if not matches[s["id"]]["matches"]]
    terms = [(p["p"] - (1.0 if p["id"] in matched_preds else 0.0)) ** 2 for p in preds] + [1.0] * len(uncovered)
    return {"truth": len(truth), "predictions": len(preds), "positive": len(positive), "found": len(found),
            "recall": recall, "precision": precision, "f1": f1,
            "status_accuracy": len(status_ok) / len(found) if found else None,
            "brier": sum(terms) / len(terms) if terms else None}


def load_truth(meeting: str, ai: str, truth_dir=None) -> dict:
    path = pathlib.Path(truth_dir or ROOT / "backtest" / "truth") / re.sub(r"[^\w.-]", "_", meeting) / f"{ai}.json"
    return json.loads(path.read_text())


def truth_of(t: dict, kinds=None) -> List[dict]:
    """Statements that count: not rejected by a reviewer, and of the given kinds (all when None)."""
    return [s for s in t["statements"] if s.get("confirmed") is not False and (not kinds or s.get("kind") in kinds)]


def score(pred_file, truth_dir=None, judge: Callable = llm_judge, cache_path=None, kinds=None) -> dict:
    pred = json.loads(pathlib.Path(pred_file).read_text())
    t = load_truth(pred["meeting"], pred["agenda_item"], truth_dir)
    truth = truth_of(t, kinds)
    m = match(truth, pred["predictions"], judge, cache_path)
    res = metrics(truth, pred["predictions"], m)
    res.update(method=pred.get("method", ""), meeting=pred["meeting"], agenda_item=pred["agenda_item"],
               unconfirmed=sum(1 for s in truth if s.get("confirmed") is None), matches=m)
    return res


def report(res: dict, truth: List[dict], preds: List[dict]) -> str:
    f = lambda x: "-" if x is None else f"{x:.2f}"
    by_id = {p["id"]: p for p in preds}
    out = [f"# Backtest {res['meeting']} AI {res['agenda_item']}: {res['method']}", "",
           f"Truth statements {res['truth']} ({res['unconfirmed']} not yet confirmed); predictions {res['predictions']} "
           f"({res['positive']} with p >= 0.5).", "",
           "| recall | precision | F1 | status acc. | Brier |", "|---|---|---|---|---|",
           f"| {f(res['recall'])} | {f(res['precision'])} | {f(res['f1'])} | {f(res['status_accuracy'])} | {f(res['brier'])} |",
           "", "## Truth statements and the predictions the judge matched", ""]
    for s in truth:
        v = res["matches"][s["id"]]
        hit = ", ".join(f"{m} (p {by_id[m]['p']:.2f})" for m in v["matches"]) or "none"
        out.append(f"- **{s['id'].rsplit('/', 1)[1]}** {s['text'][:160]}  \n  -> {hit}. _{v['reason']}_")
    matched = {m for v in res["matches"].values() for m in v["matches"]}
    out += ["", "## Predictions with p >= 0.5 that match no truth statement", ""]
    out += [f"- {p['id']} (p {p['p']:.2f}): {p['text'][:160]}" for p in preds if p["p"] >= 0.5 and p["id"] not in matched]
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("predictions"); ap.add_argument("--truth"); ap.add_argument("--out")
    ap.add_argument("--kinds", help="comma list, e.g. decision (ground_truth tag)")
    a = ap.parse_args()
    kinds = a.kinds.split(",") if a.kinds else None
    res = score(a.predictions, a.truth, kinds=kinds)
    pred = json.loads(pathlib.Path(a.predictions).read_text())
    truth = truth_of(load_truth(pred["meeting"], pred["agenda_item"], a.truth), kinds)
    text = report(res, truth, pred["predictions"])
    out = pathlib.Path(a.out or pathlib.Path(a.predictions).with_suffix(".score.md"))
    out.write_text(text)
    print(text.split("## Truth")[0].strip())
    print(f"-> {out}")


if __name__ == "__main__":
    main()
