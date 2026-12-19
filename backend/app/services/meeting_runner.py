"""Meeting simulations in the app (plan phase 6): state on disk, prepare and run as subprocesses.

A simulation is uploads/simulations/<sim_id>/meeting/ (state.json + app_run's files). Prepare and run are each one
subprocess (`python -m backend.app.meeting.app_run prepare|run`); supervised (SIMULATION_SYSTEMD_SCOPE=true, the
backend runs as a systemd user unit) it gets its own scope standardsim-sim-<id>-<phase> that wants the backend, so a
backend restart leaves it running and an on-demand backend stays up while it runs. Status is read from the process and
the files on every request: nothing to reattach, nothing lost when the backend restarts. The run phase ends with the
read-out and the report (phase "report" alone redoes them after a failure). One run at a time across all
simulations (the engine already uses 8 parallel model calls on the shared lane).
"""
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from ..config import Config
from ..meeting import app_run as R
from ..models.project import ProjectManager
from ..utils.logger import get_logger

logger = get_logger('standardsim.meeting')
ROOT = Path(__file__).resolve().parents[3]
SIM_ROOT = Path(Config.UPLOAD_FOLDER) / "simulations"
SCOPE = os.environ.get('SIMULATION_SYSTEMD_SCOPE', 'false').lower() == 'true'
ACTIVE = ("preparing", "running")


def _own_unit() -> Optional[str]:
    """The systemd unit this backend runs in (last part of its cgroup), e.g. standardsim-backend.service."""
    try:
        unit = Path('/proc/self/cgroup').read_text().strip().rsplit('/', 1)[-1]
    except OSError:
        return None
    return unit if unit.endswith('.service') else None


def _alive(pid: Optional[int]) -> bool:
    """True while pid exists and is not a zombie."""
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


def _dir(sim_id: str) -> Path:
    if not sim_id.startswith("sim_") or "/" in sim_id or ".." in sim_id:
        raise ValueError(f"bad simulation id {sim_id!r}")
    return SIM_ROOT / sim_id


def _save(st: dict) -> dict:
    st["updated_at"] = datetime.now().isoformat()
    f = _dir(st["simulation_id"]) / "meeting" / "state.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    tmp.replace(f)
    return st


def _tail(f: Path, n=20) -> str:
    try:
        return "\n".join(f.read_text(errors="replace").splitlines()[-n:])
    except OSError:
        return ""


def files_dir(project_id: str) -> Path:
    return Path(ProjectManager._get_project_files_dir(project_id))


def is_meeting(sim_id: str) -> bool:
    try:
        return (_dir(sim_id) / "meeting" / "state.json").exists()
    except ValueError:
        return False


def create(project_id: str, items: List[str], runs: int = 5) -> dict:
    if not ProjectManager.get_project(project_id):
        raise ValueError(f"no project {project_id}")
    found = R.items(files_dir(project_id))["items"]
    bad = [ai for ai in items if ai not in found or not found[ai]["meeting"]]
    if not items or bad:
        raise ValueError(f"choose agenda items with Tdocs of one meeting (refused: {bad or 'none chosen'})")
    if not 1 <= runs <= 10:
        raise ValueError("runs: 1-10")
    sim_id = f"sim_{uuid.uuid4().hex[:12]}"
    (_dir(sim_id) / "meeting").mkdir(parents=True)
    st = {"simulation_id": sim_id, "kind": "meeting", "project_id": project_id, "items": items, "runs": runs,
          "meeting": found[items[0]]["meeting"], "status": "created", "pid": None, "unit": None, "phase": None,
          "created_at": datetime.now().isoformat(), "error": None}
    _save(st)
    return _start(st, "prepare")


def _start(st: dict, phase: str) -> dict:
    sim_dir = _dir(st["simulation_id"])
    cmd = [sys.executable, "-m", "backend.app.meeting.app_run", phase]
    cmd += [str(files_dir(st["project_id"])), str(sim_dir), *st["items"], "--runs", str(st["runs"])] \
        if phase == "prepare" else [str(sim_dir)]           # run | report
    unit = None
    if SCOPE:
        unit = f"standardsim-sim-{st['simulation_id']}-{phase}-{int(time.time())}"
        scope = ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit={unit}"]
        backend = _own_unit()
        if backend:
            scope += [f"--property=Wants={backend}", f"--property=After={backend}"]
        cmd = scope + cmd
    log = open(sim_dir / "meeting" / f"{phase}.log", "a", encoding="utf-8")
    proc = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                            env=os.environ | {"PYTHONUTF8": "1"})
    log.close()
    st.update(status="preparing" if phase == "prepare" else "running", phase=phase, pid=proc.pid, unit=unit,
              error=None, stop_requested=False)
    logger.info(f"{st['simulation_id']}: {phase} started (pid {proc.pid}{', unit ' + unit if unit else ''})")
    return _save(st)


def state(sim_id: str) -> dict:
    """The simulation's state, refreshed: an active phase whose process ended is judged from its files."""
    f = _dir(sim_id) / "meeting" / "state.json"
    st = json.loads(f.read_text())
    if st["status"] in ACTIVE and not _alive(st["pid"]):
        sim_dir = _dir(sim_id)
        if st["phase"] == "prepare":
            ok = (sim_dir / "meeting" / "plan.json").exists()
            st.update(status="prepared" if ok else "failed",
                      error=None if ok else _tail(sim_dir / "meeting" / "prepare.log") or "prepare ended")
        else:
            s = R.status(sim_dir)
            log = sim_dir / "meeting" / f"{st['phase']}.log"
            if s["done"] == s["total"] and (sim_dir / "meeting" / "report.md").exists():
                st.update(status="completed", error=None)
            elif s["done"] == s["total"]:         # runs complete, read-out or report failed: retry = phase report
                st.update(status="failed", error="read-out/report: " + (_tail(log) or "ended"))
            else:
                st.update(status="stopped" if st.get("stop_requested") else "failed",
                          error=None if st.get("stop_requested") else _tail(log) or "run ended")
        st["pid"] = None
        _save(st)
    out = dict(st)
    prog = _dir(sim_id) / "meeting" / "progress.json"
    if st["status"] == "preparing" and prog.exists():
        out["progress"] = json.loads(prog.read_text())
    if st["status"] in ("running", "stopped", "failed", "completed") and (_dir(sim_id) / "meeting" / "plan.json").exists():
        out["progress"] = R.status(_dir(sim_id))
    return out


def start_run(sim_id: str) -> dict:
    st = state(sim_id)
    if st["status"] not in ("prepared", "stopped", "failed") or not (_dir(sim_id) / "meeting" / "plan.json").exists():
        raise ValueError(f"cannot start a run in status {st['status']}")
    busy = [s for s in list_all() if s["status"] == "running" and s["simulation_id"] != sim_id]
    if busy:
        raise ValueError(f"another meeting simulation is running ({busy[0]['simulation_id']}): one at a time")
    return _start(st, "run")       # a restart resumes at the first unfinished thread


def retry(sim_id: str) -> dict:
    """After a failure: prepare again (no plan yet), or the read-out and report (runs complete); a failed run is
    resumed with start_run. Cached model answers are reused."""
    st = state(sim_id)
    if st["status"] != "failed":
        raise ValueError(f"nothing to retry in status {st['status']}")
    if not (_dir(sim_id) / "meeting" / "plan.json").exists():
        return _start(st, "prepare")
    s = st.get("progress") or R.status(_dir(sim_id))
    if s["done"] != s["total"]:
        raise ValueError("the run is incomplete: start it again (it resumes)")
    return _start(st, "report")


def stop(sim_id: str) -> dict:
    st = state(sim_id)
    if st["status"] not in ACTIVE:
        return st
    st["stop_requested"] = True
    _save(st)
    if st.get("unit"):
        subprocess.run(["systemctl", "--user", "stop", f"{st['unit']}.scope"], timeout=60, capture_output=True)
    if _alive(st["pid"]):
        try:
            os.killpg(st["pid"], signal.SIGTERM)
        except ProcessLookupError:
            pass
    for _ in range(50):
        if not _alive(st["pid"]):
            break
        time.sleep(0.2)
    return state(sim_id)


def list_all(project_id: Optional[str] = None) -> List[dict]:
    out = []
    for d in sorted(SIM_ROOT.glob("sim_*/meeting/state.json"), key=lambda f: f.stat().st_mtime, reverse=True):
        try:
            st = state(d.parent.parent.name)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if project_id is None or st["project_id"] == project_id:
            out.append(st)
    return out
