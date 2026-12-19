"""A meeting simulation in the app (plan phase 6): a project's Tdocs -> per agenda item issue map, actors, merit rule and
likelihood (prepare); engine runs (run); progress from disk (status). The backtest CLIs stay as they are.

  python -m backend.app.meeting.app_run items <project files dir>
  python -m backend.app.meeting.app_run prepare <project files dir> <simulation dir> <agenda item>...
  python -m backend.app.meeting.app_run run <simulation dir>          (run count from prepare, default 5)
  python -m backend.app.meeting.app_run report <simulation dir>        (read-out + report again, e.g. after a failure)
  python -m backend.app.meeting.app_run status <simulation dir>

Input: ingest Markdown with front matter (meeting, agenda_item, source); files without it cannot be placed in an agenda
item and are listed as refused. Output per agenda item in <simulation dir>/meeting/<ai>/: issue_map.json, actors.json,
merit.json, likelihood.json, runs/run<s>/<issue>.json (the engine's records, written after every turn; a rerun resumes
at the first unfinished thread), plan.json (the items, their titles and the run count, written last by prepare), progress.json (prepare's current
step); after the runs readout.json per item and meeting/report.md (run ends with them).
"""
import argparse
import copy
import json
import pathlib
import re
from collections import Counter
from typing import Callable, Dict, List, Optional

from . import actors as A
from . import engine as E
from . import issue_map as IM
from . import merit as M
from ..backtest import decision as D

_FIELD = re.compile(r'^(\w+): "(.*)"$')
MIN_TDOCS = 5


def _meta(f: pathlib.Path) -> Optional[dict]:
    text = f.read_text(errors="replace")
    if not text.startswith("---\n"):
        return None
    head = text[4:].partition("\n---\n")[0]
    meta = {m.group(1): m.group(2) for m in map(_FIELD.match, head.splitlines()) if m}
    return meta if meta.get("tdoc") and meta.get("agenda_item") and meta.get("meeting") else None


def items(files_dir) -> dict:
    """{"items": {ai: {meeting, title, tdocs, default}}, "refused": [file names without usable front matter]}."""
    found, refused = {}, []
    for f in sorted(pathlib.Path(files_dir).glob("*")):
        meta = _meta(f) if f.suffix == ".md" else None
        if meta is None:
            refused.append(f.name)
            continue
        it = found.setdefault(meta["agenda_item"], {"meetings": Counter(), "title": meta.get("agenda_title", ""), "tdocs": 0})
        it["meetings"][meta["meeting"]] += 1
        it["tdocs"] += 1
    out = {}
    for ai, it in sorted(found.items()):
        meetings = list(it["meetings"])
        out[ai] = {"meeting": meetings[0] if len(meetings) == 1 else None, "meetings": meetings, "title": it["title"],
                   "tdocs": it["tdocs"], "default": it["tdocs"] >= MIN_TDOCS and len(meetings) == 1}
    return {"items": out, "refused": refused}


def item_dir(sim_dir, ai: str) -> pathlib.Path:
    return pathlib.Path(sim_dir) / "meeting" / ai


def prepare(files_dir, sim_dir, ais: List[str], runs: int = 5, progress: Callable = lambda *a: None,
            model_file: pathlib.Path = D.MODEL_FILE) -> None:
    """Per agenda item: issue map, actors, merit rule (c), likelihood; progress(step, done, total, message)."""
    found = items(files_dir)["items"]
    bad = [ai for ai in ais if ai not in found or not found[ai]["meeting"]]
    if bad:
        raise ValueError(f"agenda items without Tdocs of one meeting: {bad}")
    model = json.loads(pathlib.Path(model_file).read_text())
    steps = ["issue map", "actors", "merit rule and likelihood"]
    for k, ai in enumerate(ais):
        d = item_dir(sim_dir, ai)
        d.mkdir(parents=True, exist_ok=True)
        progress(f"{ai}: {steps[0]}", 3 * k, 3 * len(ais), f"{found[ai]['tdocs']} Tdocs")
        m = IM.build(files_dir, ai, found[ai]["meeting"], d / "issue_map")
        (d / "issue_map.json").write_text(json.dumps(m, ensure_ascii=False, indent=1) + "\n")
        progress(f"{ai}: {steps[1]}", 3 * k + 1, 3 * len(ais), f"{len(m['issues'])} issues")
        act = A.build(m, d / "actors")
        (d / "actors.json").write_text(json.dumps(act, ensure_ascii=False, indent=1) + "\n")
        progress(f"{ai}: {steps[2]}", 3 * k + 2, 3 * len(ais), f"{len(act['delegates'])} delegates")
        (d / "merit.json").write_text(json.dumps(M.baseline_c(m), ensure_ascii=False, indent=1) + "\n")
        lk = {"model": {k2: model[k2] for k2 in ("features", "labels", "options", "positive", "lomo", "cases")},
              "p": {o: round(p, 4) for o, p in D.likelihood(m, act, model).items()}}
        (d / "likelihood.json").write_text(json.dumps(lk, indent=1) + "\n")
    (pathlib.Path(sim_dir) / "meeting" / "plan.json").write_text(json.dumps(
        {"items": ais, "titles": {ai: found[ai]["title"] for ai in ais}, "runs": runs}, indent=1) + "\n")
    progress("prepared", 3 * len(ais), 3 * len(ais), "")


def _load(sim_dir, ai: str):
    d = item_dir(sim_dir, ai)
    return json.loads((d / "issue_map.json").read_text()), json.loads((d / "actors.json").read_text())


def run(sim_dir, llm: Callable = E._llm) -> None:
    """Every planned agenda item, one after the other (each with the engine's concurrency and gate defaults), then the
    read-out and the report."""
    plan = json.loads((pathlib.Path(sim_dir) / "meeting" / "plan.json").read_text())
    for ai in plan["items"]:
        m, act = _load(sim_dir, ai)
        E.run(m, act, item_dir(sim_dir, ai) / "runs", plan["runs"], copy.deepcopy(E.CONFIG), llm)
    report(sim_dir)


def report(sim_dir) -> pathlib.Path:
    from . import readout, report as REP           # they import this module
    readout.build(sim_dir)
    return REP.build(sim_dir)


def outcomes(sim_dir, ai: str, runs: int) -> List[Dict[str, dict]]:
    """Finished threads per run (issue -> outcome); unfinished ones are missing."""
    out = []
    for s in range(runs):
        r = {}
        for f in sorted((item_dir(sim_dir, ai) / "runs" / f"run{s}").glob("*.json")):
            rec = json.loads(f.read_text())
            if rec.get("outcome"):
                r[rec["issue"]] = rec["outcome"]
        out.append(r)
    return out


def status(sim_dir) -> dict:
    """Threads finished per agenda item and in total (from disk: valid across backend restarts)."""
    plan = json.loads((pathlib.Path(sim_dir) / "meeting" / "plan.json").read_text())
    per = {}
    for ai in plan["items"]:
        m, _ = _load(sim_dir, ai)
        done = sum(len(r) for r in outcomes(sim_dir, ai, plan["runs"]))
        per[ai] = {"done": done, "total": len(m["issues"]) * plan["runs"]}
    return {"items": per, "done": sum(v["done"] for v in per.values()), "total": sum(v["total"] for v in per.values())}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("items").add_argument("files_dir")
    p = sub.add_parser("prepare")
    p.add_argument("files_dir"); p.add_argument("sim_dir"); p.add_argument("ais", nargs="+")
    p.add_argument("--runs", type=int, default=5)
    sub.add_parser("run").add_argument("sim_dir")
    sub.add_parser("report").add_argument("sim_dir")
    sub.add_parser("status").add_argument("sim_dir")
    a = ap.parse_args()
    if a.cmd == "items":
        print(json.dumps(items(a.files_dir), indent=1))
    elif a.cmd == "prepare":
        prog = pathlib.Path(a.sim_dir) / "meeting" / "progress.json"
        prog.parent.mkdir(parents=True, exist_ok=True)

        def progress(step, done, total, msg):        # on disk: the backend reads it, also after its own restart
            prog.write_text(json.dumps({"step": step, "done": done, "total": total, "message": msg}))
            print(f"[{done}/{total}] {step} {msg}", flush=True)
        prepare(a.files_dir, a.sim_dir, a.ais, a.runs, progress=progress)
    elif a.cmd == "run":
        run(a.sim_dir)
    elif a.cmd == "report":
        print(f"-> {report(a.sim_dir)}")
    else:
        print(json.dumps(status(a.sim_dir), indent=1))


if __name__ == "__main__":
    main()
