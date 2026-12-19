"""Meeting runner: status judged from process + files (valid across backend restarts); API threads and read-out."""
import json
import subprocess
import sys

from flask import Flask

from backend.app.api import meeting_bp
from backend.app.services import meeting_runner as MR
from backend.tests.test_engine import M
from backend.tests.test_readout import _sim


def _state(root, sim_id, **kw):
    d = root / sim_id / "meeting"
    d.mkdir(parents=True, exist_ok=True)
    st = {"simulation_id": sim_id, "kind": "meeting", "project_id": "proj_x", "items": [M["agenda_item"]], "runs": 2,
          "status": "preparing", "pid": None, "unit": None, "phase": "prepare", "error": None} | kw
    (d / "state.json").write_text(json.dumps(st))
    return d.parent


def test_finished_processes_are_judged_from_files(tmp_path, monkeypatch):
    monkeypatch.setattr(MR, "SIM_ROOT", tmp_path)
    d = _state(tmp_path, "sim_a")
    (d / "meeting" / "prepare.log").write_text("Traceback\nValueError: boom\n")
    st = MR.state("sim_a")
    assert st["status"] == "failed" and "boom" in st["error"]
    b = _state(tmp_path, "sim_b", status="running", phase="run")
    _sim(b)                                                             # all threads finished, no report yet
    st = MR.state("sim_b")
    assert st["status"] == "failed" and st["error"].startswith("read-out/report")
    monkeypatch.setattr(MR, "_start", lambda st, phase: dict(st, phase=phase))
    assert MR.retry("sim_b")["phase"] == "report"
    _sim(_state(tmp_path, "sim_b2", status="running", phase="run"))
    (tmp_path / "sim_b2" / "meeting" / "report.md").write_text("# r")
    assert MR.state("sim_b2")["status"] == "completed"
    c = _state(tmp_path, "sim_c", status="running", phase="run", stop_requested=True)
    _sim(c)
    next((c / "meeting" / M["agenda_item"] / "runs" / "run1").glob("*.json")).unlink()   # one thread missing
    st = MR.state("sim_c")
    assert st["status"] == "stopped" and st["progress"]["done"] == 1 and st["progress"]["total"] == 2


def test_live_process_stays_active_and_stop_ends_it(tmp_path, monkeypatch):
    monkeypatch.setattr(MR, "SIM_ROOT", tmp_path)
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    d = _state(tmp_path, "sim_d", status="running", phase="run", pid=p.pid)
    _sim(d)
    next((d / "meeting" / M["agenda_item"] / "runs" / "run1").glob("*.json")).unlink()
    assert MR.state("sim_d")["status"] == "running"
    st = MR.stop("sim_d")
    p.wait(5)
    assert st["status"] == "stopped" and st["pid"] is None


def test_one_run_at_a_time_and_bad_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(MR, "SIM_ROOT", tmp_path)
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    try:
        _state(tmp_path, "sim_e", status="running", phase="run", pid=p.pid)
        _sim(_state(tmp_path, "sim_f", status="prepared", phase="prepare"))
        try:
            MR.start_run("sim_f")
            assert False
        except ValueError as e:
            assert "sim_e" in str(e)
    finally:
        p.kill()
    try:
        MR.state("../etc")
        assert False
    except ValueError:
        pass


def test_api_threads_and_readout(tmp_path, monkeypatch):
    monkeypatch.setattr(MR, "SIM_ROOT", tmp_path)
    _sim(_state(tmp_path, "sim_g", status="running", phase="run"))
    from backend.app.meeting import readout as RO
    RO.build(tmp_path / "sim_g")
    (tmp_path / "sim_g" / "meeting" / "report.md").write_text("# report")
    app = Flask(__name__)
    app.register_blueprint(meeting_bp, url_prefix="/api/meeting")
    c = app.test_client()
    r = c.get(f"/api/meeting/sim_g/threads?ai={M['agenda_item']}&run=1").get_json()
    assert r["success"] and r["data"]["threads"][0]["acts"]
    assert c.get("/api/meeting/sim_g/threads?run=7").status_code == 400
    r = c.get("/api/meeting/sim_g/readout").get_json()
    assert r["success"] and r["data"][M["agenda_item"]]["issues"][0]["id"] == "I1"
    assert c.get("/api/meeting/sim_g/report").get_json()["data"]["markdown"] == "# report"
    assert c.get("/api/meeting/sim_zz").status_code == 404
