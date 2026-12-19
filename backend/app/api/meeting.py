"""Meeting simulation API (plan phase 6): agenda items, prepare, run, threads, read-out.

  GET  /api/meeting/items/<project_id>        agenda items from the project's Tdoc front matter (+ refused files)
  POST /api/meeting/create                    {project_id, items: [ai], runs: 5} -> state; prepare starts at once
  GET  /api/meeting/list[?project_id=]        states, newest first
  GET  /api/meeting/history                   home page records: meeting simulations + earlier feed reports
  GET  /api/meeting/<sim_id>                  state (+ progress)
  GET  /api/meeting/<sim_id>/setup            per item: issues, options, backers; companies and delegates
  POST /api/meeting/<sim_id>/start|stop|retry run (resumes), stop, after a failure: prepare or read-out + report
  GET  /api/meeting/<sim_id>/threads?ai=&run= one run's threads: acts, tallies per round, outcome
  GET  /api/meeting/<sim_id>/readout          per item read-out (completed simulations)
  GET  /api/meeting/<sim_id>/report           the report (Markdown)
  POST /api/meeting/<sim_id>/interview        {ai, delegate, message, history} -> the delegate's answer
"""
import json

from flask import jsonify, request

from . import meeting_bp
from ..meeting import app_run as R
from ..meeting import engine as E
from ..meeting import readout as RO
from ..services import meeting_runner as MR
from ..utils.logger import get_logger

logger = get_logger('standardsim.api.meeting')


def _ok(data):
    return jsonify({"success": True, "data": data})


def _err(e, code=400):
    return jsonify({"success": False, "error": str(e)}), code


def _guard(fn):
    def wrapper(*a, **k):
        try:
            return fn(*a, **k)
        except (ValueError, KeyError) as e:
            return _err(e)
        except FileNotFoundError as e:
            return _err(f"not found: {e.filename}", 404)
        except Exception as e:                      # logged with traceback; the client gets the message only
            logger.exception(f"{fn.__name__} failed")
            return _err(e, 500)
    wrapper.__name__ = fn.__name__
    return wrapper


@meeting_bp.route('/items/<project_id>', methods=['GET'])
@_guard
def items(project_id):
    return _ok(R.items(MR.files_dir(project_id)))


@meeting_bp.route('/create', methods=['POST'])
@_guard
def create():
    body = request.get_json(silent=True) or {}
    return _ok(MR.create(body.get("project_id", ""), list(body.get("items") or []), int(body.get("runs", 5))))


@meeting_bp.route('/list', methods=['GET'])
@_guard
def list_():
    return _ok(MR.list_all(request.args.get("project_id")))


@meeting_bp.route('/<sim_id>', methods=['GET'])
@_guard
def get(sim_id):
    return _ok(MR.state(sim_id))


@meeting_bp.route('/<sim_id>/setup', methods=['GET'])
@_guard
def setup(sim_id):
    st = MR.state(sim_id)
    sim_dir = MR._dir(sim_id)
    out = []
    for ai in st["items"]:
        d = R.item_dir(sim_dir, ai)
        if not (d / "actors.json").exists():
            out.append({"agenda_item": ai, "ready": False})
            continue
        m, act = R._load(sim_dir, ai)
        lk = json.loads((d / "likelihood.json").read_text())["p"]
        issues = []
        for iss in m["issues"]:
            sim = E.IssueSim(m, act, iss, E.CONFIG)
            issues.append({"id": iss["id"], "title": iss["title"], "question": iss.get("question", ""),
                           "exclusive": iss.get("exclusive", True),
                           "options": [{"id": o["id"], "label": o["label"], "likelihood": lk.get(o["id"]),
                                        "support": round(sim.support_of(o["id"]), 3),
                                        "backers": sorted(c for c in sim.stake if sim.preferred(c) == o["id"])}
                                       for o in iss["options"]]})
        out.append({"agenda_item": ai, "ready": True, "meeting": m["meeting"], "tdocs": len(m["documents"]),
                    "issues": issues,
                    "companies": [{"name": c, "class": v["class"], "weight": v["weight"], "tdocs": len(v["tdocs"]),
                                   "delegates": v["delegates"]} for c, v in act["companies"].items()],
                    "delegates": [{k: x[k] for k in ("name", "company", "class", "seniority", "style", "how")}
                                  for x in act["delegates"]],
                    "audit": act.get("audit", [])})
    return _ok({"state": st, "items": out})


@meeting_bp.route('/<sim_id>/start', methods=['POST'])
@_guard
def start(sim_id):
    return _ok(MR.start_run(sim_id))


@meeting_bp.route('/<sim_id>/stop', methods=['POST'])
@_guard
def stop(sim_id):
    return _ok(MR.stop(sim_id))


@meeting_bp.route('/<sim_id>/retry', methods=['POST'])
@_guard
def retry(sim_id):
    return _ok(MR.retry(sim_id))


@meeting_bp.route('/<sim_id>/threads', methods=['GET'])
@_guard
def threads(sim_id):
    st = MR.state(sim_id)
    ai = request.args.get("ai") or st["items"][0]
    if ai not in st["items"]:
        raise ValueError(f"agenda item {ai} is not in this simulation")
    run = int(request.args.get("run", 0))
    if not 0 <= run < st["runs"]:
        raise ValueError(f"run: 0-{st['runs'] - 1}")
    return _ok(RO.run_threads(MR._dir(sim_id), ai, run))


@meeting_bp.route('/<sim_id>/readout', methods=['GET'])
@_guard
def readout(sim_id):
    st = MR.state(sim_id)
    if st["status"] != "completed":
        raise ValueError(f"no read-out in status {st['status']}")
    return _ok({ai: json.loads((R.item_dir(MR._dir(sim_id), ai) / "readout.json").read_text()) for ai in st["items"]})


@meeting_bp.route('/<sim_id>/report', methods=['GET'])
@_guard
def report(sim_id):
    st = MR.state(sim_id)
    if st["status"] != "completed":
        raise ValueError(f"no report in status {st['status']}")
    return _ok({"markdown": (MR._dir(sim_id) / "meeting" / "report.md").read_text()})


@meeting_bp.route('/<sim_id>/interview', methods=['POST'])
@_guard
def interview(sim_id):
    from ..meeting import interview as IV
    st = MR.state(sim_id)
    if st["status"] != "completed":
        raise ValueError(f"interviews need a completed simulation (status {st['status']})")
    body = request.get_json(silent=True) or {}
    ai = body.get("ai") or st["items"][0]
    if ai not in st["items"]:
        raise ValueError(f"agenda item {ai} is not in this simulation")
    return _ok({"answer": IV.answer(MR._dir(sim_id), ai, body.get("delegate", ""), body.get("message", ""),
                                    list(body.get("history") or []))})


@meeting_bp.route('/history', methods=['GET'])
@_guard
def history():
    """Home page records: meeting simulations, and reports of the earlier feed simulations (read-only)."""
    from ..models.project import ProjectManager
    from ..services.report_manager import ReportManager
    names = {}

    def name(pid):
        if pid not in names:
            p = ProjectManager.get_project(pid) if pid else None
            names[pid] = p.name if p else ""
        return names[pid]
    out = [{"kind": "meeting", "simulation_id": s["simulation_id"], "project_id": s["project_id"],
            "project_name": name(s["project_id"]), "title": f"{s.get('meeting', '')} {', '.join(s['items'])}",
            "status": s["status"], "created_at": s["created_at"]} for s in MR.list_all()]
    for r in ReportManager.list_reports(limit=100):
        if not r.report_id.startswith("report_"):
            continue                                  # backtest scratch reports
        out.append({"kind": "report", "report_id": r.report_id, "simulation_id": r.simulation_id,
                    "title": (r.simulation_requirement or "")[:120], "status": getattr(r.status, "value", r.status),
                    "created_at": r.created_at})
    out.sort(key=lambda x: x["created_at"] or "", reverse=True)
    return _ok(out)
