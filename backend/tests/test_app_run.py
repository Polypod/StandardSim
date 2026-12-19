"""App meeting simulation: agenda items from front matter, prepare outputs, progress from the engine's records."""
import json

from backend.app.meeting import app_run as R
from backend.tests.test_engine import ACTORS, M


def _tdoc(d, name, ai, meeting="RAN2#136"):
    (d / name).write_text(f'---\ntdoc: "{name[:-3]}"\nmeeting: "{meeting}"\nagenda_item: "{ai}"\n'
                          f'agenda_title: "UP"\nsource: "Nokia"\n---\nbody\n')


def test_items_from_front_matter(tmp_path):
    for i in range(5):
        _tdoc(tmp_path, f"R2-1{i}.md", "9.3.1.1")
    _tdoc(tmp_path, "R2-20.md", "9.3.1.2"); _tdoc(tmp_path, "R2-21.md", "9.3.1.2", "RAN2#135")
    (tmp_path / "notes.md").write_text("no front matter"); (tmp_path / "x.pdf").write_bytes(b"%PDF")
    got = R.items(tmp_path)
    assert got["refused"] == ["notes.md", "x.pdf"]
    assert got["items"]["9.3.1.1"] == {"meeting": "RAN2#136", "meetings": ["RAN2#136"], "title": "UP", "tdocs": 5,
                                       "default": True}
    assert got["items"]["9.3.1.2"]["meeting"] is None and not got["items"]["9.3.1.2"]["default"]   # mixed meetings


def test_prepare_writes_item_outputs_and_status_counts_finished_threads(tmp_path, monkeypatch):
    files, sim = tmp_path / "files", tmp_path / "sim"
    files.mkdir()
    for i in range(5):
        _tdoc(files, f"R2-1{i}.md", "9.3.1.1")
    monkeypatch.setattr(R.IM, "build", lambda *a, **k: M)
    monkeypatch.setattr(R.A, "build", lambda *a, **k: ACTORS)
    model = tmp_path / "model.json"
    model.write_text(json.dumps({"features": ["support", "stake_rank"], "mean": [0, 0], "std": [1, 1], "weights": [1, 0],
                                 "intercept": 0, "labels": ["decision"], "options": 1, "positive": 0, "lomo": {}, "cases": []}))
    steps = []
    R.prepare(files, sim, ["9.3.1.1"], runs=2, progress=lambda *a: steps.append(a[0]), model_file=model)
    d = R.item_dir(sim, "9.3.1.1")
    assert {f.name for f in d.glob("*.json")} == {"issue_map.json", "actors.json", "merit.json", "likelihood.json"}
    assert set(json.loads((d / "likelihood.json").read_text())["p"]) == {"I1.a", "I1.b"} and steps[-1] == "prepared"
    (d / "runs" / "run0").mkdir(parents=True)
    (d / "runs" / "run0" / "I1.json").write_text(json.dumps({"issue": "I1", "outcome": {"decisions": []}}))
    (d / "runs" / "run1").mkdir()
    (d / "runs" / "run1" / "I1.json").write_text(json.dumps({"issue": "I1", "outcome": None}))   # mid-thread
    assert R.status(sim) == {"items": {"9.3.1.1": {"done": 1, "total": 2}}, "done": 1, "total": 2}


def test_prepare_refuses_items_without_one_meeting(tmp_path):
    _tdoc(tmp_path, "R2-1.md", "9.3.1.1")
    try:
        R.prepare(tmp_path, tmp_path / "sim", ["9.3.1.9"])
        assert False
    except ValueError as e:
        assert "9.3.1.9" in str(e)
