"""Read-out of a meeting simulation (plan phase 6): per agenda item, issue and option what the backtest allows to claim.

  python -m backend.app.meeting.readout <simulation dir>     -> <simulation dir>/meeting/<ai>/readout.json

Per option, each labelled for what it is:
- likelihood: the support + stake model (backtest/decision_model.json) - a ranking score; on the backtest it ranks
  agreed options above the others with AUC ~0.64 and is no better calibrated than the base rate;
- simulated outcome: how the 5 engine runs ended for it (agreed, agreed with the contested part FFS, FFS, not
  discussed, settled earlier); the engine adds no predictive information over the likelihood on the backtest;
- why: the strongest Tdoc pros and cons, and the argument trail - the companies holding a position on the issue whose
  preferred option changed during a thread (companies without one forming a preference while listening are left out), with the arguments raised on those options in that round (stances move only at a round's end, from the
  arguments each company has heard, so a move is attributed to that round's arguments, not to one speaker).
Open agenda: issues no option of which the runs agree in most runs (FFS, blocked, not discussed): the next meeting's
agenda, without probabilities (the backtest covers only the meeting the Tdocs were written for).
"""
import argparse
import json
import pathlib
from collections import Counter
from typing import Dict, List

from . import app_run as R
from . import engine as E
from . import merit as M
from .issue_map import open_issue

MOVE = ("raise_pro", "raise_con", "rebut", "concede")


def trail(m: dict, actors: dict, issue: dict, cfg: dict, events: List[dict]) -> List[dict]:
    """Replays one thread: [{round, company, from, to, arguments: [{speaker, act, option, claim, strength}]}]."""
    left = open_issue(m, issue)
    if left is None:
        return []
    sim = E.IssueSim(m, actors, left, cfg)
    out, round_acts, r = [], [], 0
    for ev in events:
        before = {c: sim.preferred(c) for c in sim.stake} if ev["type"] in ("round_end", "summary") else None
        sim.apply(ev)
        if ev["type"] == "act" and ev["act"]["act"] in MOVE:
            a = ev["act"]
            opt = a.get("option") or (sim.entry(a.get("entry")) or {}).get("option")
            round_acts.append({"speaker": ev["speaker"], "act": a["act"], "option": opt,
                               "claim": a.get("claim") or a.get("evidence") or a.get("text", ""), "n": ev["n"]})
        if ev["type"] == "judge":
            for x in round_acts:
                x["strength"] = ev.get("strength", {}).get(str(x["n"]))
        if before is not None:
            for c, was in before.items():
                now = sim.preferred(c)
                if now != was:
                    args = [x for x in round_acts if x["option"] in (was, now)] if ev["type"] == "round_end" else []
                    out.append({"round": r, "company": c, "from": was, "to": now,
                                "cause": "arguments" if ev["type"] == "round_end" else "bandwagon",
                                "arguments": [{k: x.get(k) for k in ("speaker", "act", "option", "claim", "strength")}
                                              for x in args]})
        if ev["type"] == "round_end":
            r, round_acts = r + 1, []
    return out


def thread(m: dict, actors: dict, issue: dict, cfg: dict, rec: dict) -> dict:
    """One run's thread for the UI: acts in order, the weighted support per option after each round (the live tally),
    FL compromises, the outcome (None while the thread runs)."""
    left = open_issue(m, issue)
    out = {"issue": issue["id"], "acts": [], "tallies": [], "compromises": [], "outcome": rec.get("outcome")}
    if left is None:
        return out
    sim = E.IssueSim(m, actors, left, cfg)
    out["tallies"].append({"after": "opening", "support": {o: round(v, 3) for o, v in sim.support_shares().items()}})
    for ev in rec.get("events", []):
        sim.apply(ev)
        if ev["type"] == "act":
            a = ev["act"]
            out["acts"].append({"n": ev["n"], "speaker": ev["speaker"], "company": ev["company"], "act": a["act"],
                                "option": a.get("option") or (sim.entry(a.get("entry")) or {}).get("option"),
                                "sustained": a.get("sustained", False), "text": a.get("text", "")})
        elif ev["type"] == "round_end":
            out["tallies"].append({"after": f"round {ev['round'] + 1}",
                                   "support": {o: round(v, 3) for o, v in sim.support_shares().items()}})
        elif ev["type"] == "fl_compromise":
            out["compromises"].append({"label": ev["label"], "ffs": ev.get("ffs", ""), "option": ev["option"]})
    return out


def run_threads(sim_dir, ai: str, run: int) -> dict:
    """Every issue's thread of one run (finished or in progress)."""
    m, act = R._load(sim_dir, ai)
    d = R.item_dir(sim_dir, ai) / "runs"
    cfg_f = d / "config.json"
    if not cfg_f.exists():
        return {"agenda_item": ai, "run": run, "threads": []}
    cfg = E.seed_cfg(json.loads(cfg_f.read_text()), run)
    threads = []
    for iss in m["issues"]:
        f = d / f"run{run}" / f"{iss['id']}.json"
        rec = json.loads(f.read_text()) if f.exists() else {}
        threads.append({"title": iss["title"], "question": iss.get("question", ""),
                        "options": {o["id"]: o["label"] for o in iss["options"]}, "started": f.exists(),
                        **thread(m, act, iss, cfg, rec)})
    return {"agenda_item": ai, "run": run, "threads": threads}


def item(sim_dir, ai: str, runs: int) -> dict:
    m, act = R._load(sim_dir, ai)
    d = R.item_dir(sim_dir, ai)
    lk = json.loads((d / "likelihood.json").read_text())
    cfg = json.loads((d / "runs" / "config.json").read_text())
    rank = {o: k + 1 for k, o in enumerate(sorted(lk["p"], key=lambda o: -lk["p"][o]))}
    recs = {s: {f.stem: json.loads(f.read_text()) for f in (d / "runs" / f"run{s}").glob("*.json")} for s in range(runs)}
    issues, open_agenda = [], []
    for iss in m["issues"]:
        start = E.IssueSim(m, act, iss, E.CONFIG)
        ms = M.shares(start.neutral_merit())
        ends, moves, comps = Counter(), [], Counter()
        per_opt = {o["id"]: Counter() for o in iss["options"]}
        for s in range(runs):
            rec = recs[s].get(iss["id"])
            out = (rec or {}).get("outcome")
            if not out:
                ends["unfinished"] += 1
                continue
            end = "settled" if out.get("settled") else "not_discussed" if out.get("not_discussed") else "decided"
            ends[end] += 1
            for dec in out["decisions"]:
                per_opt[dec["option"]][dec["result"]] += 1
                if dec["result"] == "ffs":
                    per_opt[dec["option"]]["blocked_by_" + (dec["blocked_by"] or "?")] += 1
            if end == "decided":
                moves += [dict(x, run=s) for x in trail(m, act, iss, E.seed_cfg(cfg, s), rec["events"])]
                comps.update(ev["label"] for ev in rec["events"] if ev["type"] == "fl_compromise")
        finished = sum(v for k, v in ends.items() if k != "unfinished")
        opts = []
        for o in iss["options"]:
            agreed = per_opt[o["id"]]["agreed"] + per_opt[o["id"]]["agreed_ffs"]
            led = [e for e in start.ledger if e["option"] == o["id"]]
            top = lambda pol: [{"claim": e["claim"], "criterion": e["criterion"], "companies": e["companies"],
                                "tdoc": e["source"]} for e in sorted((e for e in led if e["polarity"] == pol),
                                                                      key=lambda e: -len(e["companies"]))[:3]]
            opts.append({"id": o["id"], "label": o["label"], "statement": M.statement(m, iss, o["id"]),
                         "likelihood": lk["p"].get(o["id"]), "rank": rank.get(o["id"]),
                         "simulated": {"runs": finished, "agreed_share": round(agreed / finished, 3) if finished else None,
                                       **dict(per_opt[o["id"]])},
                         "backers": sorted(c for c in start.stake if start.preferred(c) == o["id"]),
                         "objectors": start.objectors(o["id"]), "merit_share": round(ms[o["id"]], 3),
                         "pros": top("pro"), "cons": top("con")})
        entry = {"id": iss["id"], "title": iss["title"], "question": iss.get("question", ""),
                 "exclusive": iss.get("exclusive", True), "runs": dict(ends), "options": opts,
                 "compromises": [{"label": k, "runs": v} for k, v in comps.most_common()],
                 "moves": [{"company": c, "from": f, "to": t, "runs": n} for (c, f, t), n in
                           Counter((x["company"], x["from"], x["to"]) for x in moves).most_common()],
                 "trail": moves}
        issues.append(entry)
        if finished and ends["settled"] < finished and not any(
                (x["simulated"]["agreed_share"] or 0) > 0.5 for x in opts):
            open_agenda.append({"issue": iss["id"], "title": iss["title"],
                                "why": "not discussed in most runs" if ends["not_discussed"] > finished / 2 else
                                "no agreement in most runs (FFS or blocked)",
                                "leading": max(opts, key=lambda x: x["likelihood"] or 0)["label"]})
    return {"meeting": m["meeting"], "agenda_item": ai, "runs": runs, "likelihood_model": lk["model"],
            "issues": issues, "open_agenda": open_agenda}


def build(sim_dir) -> Dict[str, pathlib.Path]:
    plan = json.loads((pathlib.Path(sim_dir) / "meeting" / "plan.json").read_text())
    out = {}
    for ai in plan["items"]:
        f = R.item_dir(sim_dir, ai) / "readout.json"
        f.write_text(json.dumps(item(sim_dir, ai, plan["runs"]), ensure_ascii=False, indent=1) + "\n")
        out[ai] = f
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("sim_dir")
    for ai, f in build(ap.parse_args().sim_dir).items():
        print(f"{ai} -> {f}")


if __name__ == "__main__":
    main()
