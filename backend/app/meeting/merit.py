"""Merit of competing options from the pros/cons ledger (plan "Social dynamics": the core is a merit comparison).

merit(option) = sum over the option's ledger entries of sign(pro/con) x status weight x criterion weight x strength,
with the group's shared criteria weights tilted per listener (company class) and per listener expertise.
Baseline (c): the option with the best merit from the Tdoc-seeded ledger alone, no discussion:

  python -m backend.app.meeting.merit <issue_map.json> [--out backtest/predictions]
"""
import argparse
import json
import math
import pathlib
import re
from typing import Dict, Iterable, Optional

from .issue_map import open_issue

ROOT = pathlib.Path(__file__).resolve().parents[3]
# Defaults, tuned on one meeting only (plan); editable per run in the engine config.
CRITERIA = {"technical": 1.0, "complexity": 0.8, "market": 0.6}        # RAN2: complexity/backward compatibility weigh
TILT = {"operator": {"market": 0.3}, "chipset": {"complexity": 0.2}, "device": {"complexity": 0.2},
        "infra_vendor": {"technical": 0.1}}
STATUS = {"raised": 0.5, "accepted": 1.0, "conceded": 1.0, "rebutted": 0.2}
AGREE_P = 0.5   # softmax share of the best option needed to predict "agreed"


def weights_for(cls: Optional[str] = None, expertise: Optional[Dict[str, float]] = None, criteria=None, tilt=None) -> Dict[str, float]:
    """Criterion weights of one listener: shared weights + class tilt, scaled by expertise (1 + share - 1/3)."""
    w = dict(criteria or CRITERIA)
    for k, v in (tilt or TILT).get(cls or "", {}).items():
        w[k] = w.get(k, 0) + v
    if expertise:
        w = {k: v * (1 + expertise.get(k, 1 / 3) - 1 / 3) for k, v in w.items()}
    return w


def merit(entries: Iterable[dict], options: Iterable[str], w: Dict[str, float], status=None,
          source_weight=None) -> Dict[str, float]:
    """option -> merit. entries: {option, criterion, polarity, status?, strength?, companies?}; source_weight(entry)
    scales an entry by who raised it (coalitions)."""
    status = status or STATUS
    out = {o: 0.0 for o in options}
    for e in entries:
        if e["option"] not in out:
            continue
        v = (1 if e["polarity"] == "pro" else -1) * status.get(e.get("status", "raised"), 0.5) * \
            w.get(e["criterion"], 0.5) * e.get("strength", 0.6)
        out[e["option"]] += v * (source_weight(e) if source_weight else 1.0)
    return out


def shares(scores: Dict[str, float], temperature: float = 1.0) -> Dict[str, float]:
    mx = max(scores.values())
    ex = {o: math.exp((s - mx) / temperature) for o, s in scores.items()}
    z = sum(ex.values())
    return {o: v / z for o, v in ex.items()}


def baseline_c(m: dict) -> dict:
    """Per issue, every option with p = its softmax share of seeded merit; the best one with p >= AGREE_P is the
    predicted agreement. Statement text = option label (and its strongest proposal) so the judge can match it."""
    w = weights_for()
    preds = []
    for iss in m["issues"]:
        opts = [o["id"] for o in iss["options"]]
        sc = merit([e for e in m["ledger"] if e["issue"] == iss["id"]], opts, w)
        if not any(sc.values()):
            continue
        left = {o["id"] for o in (open_issue(m, iss) or {"options": []})["options"]}   # carry-forward: as the engine
        sh = shares({o: sc[o] for o in opts if o in left}) if left else {}
        for o in iss["options"]:      # carried options stay listed with p 0 (same candidates for the judge)
            preds.append({"id": f"c-{o['id']}", "text": statement(m, iss, o["id"]), "status": "agreed",
                          "p": round(sh.get(o["id"], 0.0), 3), "issue": iss["id"], "option": o["id"]})
    return {"meeting": m["meeting"], "agenda_item": m["agenda_item"], "method": "merit-rule", "predictions": preds}


def statement(m: dict, iss: dict, option: str) -> str:
    """'<issue title>: <option label>' plus the most backed proposal for that option (the chair agrees proposals)."""
    label = next(o["label"] for o in iss["options"] if o["id"] == option)
    backing = [l["ref"] for l in m["links"] if l["option"] == option and l["stance"] == "for" and " P" in l["ref"]]
    text = {it["ref"]: it["text"] for it in m["items"]}
    top = max(dict.fromkeys(backing), key=backing.count) if backing else None   # ties: first in link order (a set's order varies per process)
    return f"{iss['title']}: {label}" + (f" (e.g. {text[top][:200]})" if top else "")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("issue_map"); ap.add_argument("--out", default=str(ROOT / "backtest" / "predictions"))
    a = ap.parse_args()
    m = json.loads(pathlib.Path(a.issue_map).read_text())
    pred = baseline_c(m)
    out = pathlib.Path(a.out) / re.sub(r"[^\w.-]", "_", m["meeting"]) / f"{m['agenda_item']}.merit-rule.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(pred, ensure_ascii=False, indent=1) + "\n")
    print(f"{len(pred['predictions'])} predictions, {sum(p['p'] >= AGREE_P for p in pred['predictions'])} agreed -> {out}")


if __name__ == "__main__":
    main()
