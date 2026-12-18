"""A simulation that outlives its backend (a logout's SIGHUP ends the backend, not the simulation, which runs
in its own session) is taken over by the next backend: run_state rebuilt from the action logs, graph memory
resumed where the old backend stopped, the process monitored to its end."""
import json
import os
import subprocess
import sys
import time

import pytest

from backend.app.services import simulation_runner as sr

R = sr.SimulationRunner


def _action(round_num, agent_id):
    return {"round": round_num, "timestamp": "t", "agent_id": agent_id, "agent_name": f"a{agent_id}",
            "action_type": "CREATE_POST", "action_args": {"content": "x"}}


def _write(path, lines):
    with open(path, "a", encoding="utf-8") as f:
        for d in lines:
            f.write(json.dumps(d) + "\n")


class _FakeUpdater:
    """Filters by the cursor file like the real one; records what it would send."""
    def __init__(self):
        self.sent = []
        self.cursor = {}

    def load(self, cursor_path):
        self.cursor = json.load(open(cursor_path)) if cursor_path and os.path.exists(cursor_path) else {}
        return self

    def add_activity_from_dict(self, d, platform, log_offset=-1):
        if 0 <= log_offset <= self.cursor.get(platform, -1):
            return
        self.sent.append((platform, d["agent_id"]))


@pytest.fixture
def sim(tmp_path, monkeypatch):
    updater = _FakeUpdater()
    monkeypatch.setattr(R, "RUN_STATE_DIR", str(tmp_path))
    for attr in ("_run_states", "_processes", "_monitor_threads", "_graph_memory_enabled"):
        monkeypatch.setattr(R, attr, {})
    monkeypatch.setattr(sr.ZepGraphMemoryManager, "create_updater",
                        staticmethod(lambda sid, gid, cursor_path=None: updater.load(cursor_path)))
    monkeypatch.setattr(sr.ZepGraphMemoryManager, "get_updater", staticmethod(lambda sid: updater))
    monkeypatch.setattr(sr.ZepGraphMemoryManager, "stop_updater", staticmethod(lambda sid: None))
    monkeypatch.setattr(sr, "GRAPH_CURSOR", True)

    sim_dir = tmp_path / "sim_x"
    for p in ("twitter", "reddit"):
        (sim_dir / p).mkdir(parents=True)
    config = sim_dir / "simulation_config.json"
    config.write_text("{}")
    # Stands in for the simulation: alive, its command line names the config
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", str(config)],
                            start_new_session=True)
    tw, rd = sim_dir / "twitter" / "actions.jsonl", sim_dir / "reddit" / "actions.jsonl"
    _write(tw, [_action(1, 1), {"round": 1, "event_type": "round_end"}, _action(2, 2), _action(2, 3)])
    _write(rd, [_action(1, 10), _action(1, 11)])
    # The old backend sent the first twitter and the first reddit action to the graph, then died (it may have
    # queued more: the cursor counts what was sent, not what was queued)
    line_end = lambda d: len(json.dumps(d) + "\n")
    (sim_dir / "graph_cursor.json").write_text(json.dumps({"twitter": line_end(_action(1, 1)),
                                                           "reddit": line_end(_action(1, 10))}))
    (sim_dir / "run_state.json").write_text(json.dumps({
        "runner_status": "running", "current_round": 1, "total_rounds": 10, "twitter_running": True,
        "reddit_running": True, "twitter_actions_count": 3, "reddit_actions_count": 2,
        "process_pid": proc.pid, "graph_memory_update": True, "graph_id": "g"}))
    yield proc, tw, rd, updater
    if proc.poll() is None:
        proc.kill()
    proc.wait()


def _wait(cond, timeout=10):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.1)


def test_reattach_rebuilds_state_resumes_graph_and_follows(sim):
    proc, tw, rd, updater = sim
    R.reattach_running_simulations()
    state = R.get_run_state("sim_x")
    assert (state.runner_status, state.current_round) == (sr.RunnerStatus.RUNNING, 2)
    assert (state.twitter_actions_count, state.reddit_actions_count) == (3, 2)
    assert sorted(updater.sent) == [("reddit", 11), ("twitter", 2), ("twitter", 3)]  # only what was not sent

    _write(tw, [_action(3, 4)])
    _wait(lambda: R.get_run_state("sim_x").twitter_actions_count == 4)
    assert ("twitter", 4) in updater.sent

    _write(tw, [{"event_type": "simulation_end"}])
    _write(rd, [{"event_type": "simulation_end"}])
    proc.kill()
    _wait(lambda: R.get_run_state("sim_x").runner_status == sr.RunnerStatus.COMPLETED)


def test_process_gone_without_end_is_failed(sim):
    proc, _, _, updater = sim
    proc.kill()
    proc.wait()
    R.reattach_running_simulations()
    state = R.get_run_state("sim_x")
    assert state.runner_status == sr.RunnerStatus.FAILED
    assert state.twitter_actions_count == 3
    assert sorted(updater.sent) == [("reddit", 11), ("twitter", 2), ("twitter", 3)]  # its graph backlog still goes out
    assert json.load(open(os.path.join(R.RUN_STATE_DIR, "sim_x", "run_state.json")))["runner_status"] == "failed"


@pytest.mark.parametrize("supervised", [True, False])
def test_backend_shutdown_leaves_simulation_running_only_when_supervised(sim, monkeypatch, supervised):
    proc, _, _, _ = sim
    monkeypatch.setattr(sr, "SIMULATION_SYSTEMD_SCOPE", supervised)
    monkeypatch.setattr(R, "_cleanup_done", False, raising=False)
    monkeypatch.setattr(R, "_stdout_files", {})
    monkeypatch.setattr(R, "_stderr_files", {})
    monkeypatch.setattr(R, "_save_run_state", classmethod(lambda cls, s: None))
    R.reattach_running_simulations()
    R.cleanup_all_simulations()
    time.sleep(0.5)
    assert (proc.poll() is None) == supervised  # unsupervised (a terminal's dev run): no orphan left behind


def test_without_cursor_replay_sends_nothing_to_the_graph(sim):
    os.remove(os.path.join(R.RUN_STATE_DIR, "sim_x", "graph_cursor.json"))  # a simulation from before cursors
    _, _, _, updater = sim
    R.reattach_running_simulations()
    assert R.get_run_state("sim_x").twitter_actions_count == 3 and not updater.sent


def test_ended_simulation_sends_its_backlog(sim):
    proc, tw, rd, updater = sim
    proc.kill()
    proc.wait()
    state_file = os.path.join(R.RUN_STATE_DIR, "sim_x", "run_state.json")
    saved = json.load(open(state_file))
    saved["runner_status"] = "stopped"
    json.dump(saved, open(state_file, "w"))
    R.reattach_running_simulations()
    assert sorted(updater.sent) == [("reddit", 11), ("twitter", 2), ("twitter", 3)]
    assert json.load(open(state_file))["runner_status"] == "stopped"  # run state untouched


def test_partial_last_line_is_read_once_complete(sim, tmp_path):
    _, tw, _, _ = sim
    state = sr.SimulationRunState(simulation_id="sim_x")
    pos = R._read_action_log(str(tw), 0, state, "twitter")
    with open(tw, "a") as f:
        f.write(json.dumps(_action(3, 9))[:10])  # mid-write
    assert R._read_action_log(str(tw), pos, state, "twitter") == pos
    with open(tw, "a") as f:
        f.write(json.dumps(_action(3, 9))[10:] + "\n")
    R._read_action_log(str(tw), pos, state, "twitter")
    assert state.twitter_actions_count == 4


def test_create_app_does_not_adopt(sim):
    from backend.app import create_app
    create_app()
    assert "sim_x" not in R._processes
