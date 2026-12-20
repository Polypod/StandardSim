"""Read-out: per option likelihood, simulated outcome, argument trail; open agenda."""
import json

from backend.app.meeting import app_run as R
from backend.app.meeting import engine as E
from backend.app.meeting import readout as RO
from backend.tests.test_engine import ACTORS, M, cfg, fake_llm, script


def _sim(tmp_path, runs=2):
    d = R.item_dir(tmp_path, M["agenda_item"])
    d.mkdir(parents=True)
    (d / "issue_map.json").write_text(json.dumps(M)); (d / "actors.json").write_text(json.dumps(ACTORS))
    (d / "likelihood.json").write_text(json.dumps({"model": {"lomo": {"auc": 0.64}}, "p": {"I1.a": 0.1, "I1.b": 0.3}}))
    (tmp_path / "meeting" / "plan.json").write_text(json.dumps({"items": [M["agenda_item"]], "runs": runs}))
    E.run(M, ACTORS, d / "runs", runs, cfg(issue_share=1.0, rank_noise=0.0), fake_llm(script))
    return d


def test_readout_per_option_and_trail(tmp_path):
    d = _sim(tmp_path)
    out = json.loads(RO.build(tmp_path)[M["agenda_item"]].read_text())
    (iss,) = out["issues"]
    assert out["likelihood_model"] == {"lomo": {"auc": 0.64}} and iss["runs"] == {"decided": 2}
    a, b = iss["options"]
    assert (a["rank"], b["rank"]) == (2, 1) and a["backers"] == ["Nokia"] and sorted(b["backers"]) == ["Apple", "Ericsson"]
    assert a["pros"][0]["claim"] == "less overhead" and b["pros"][0]["tdoc"] == "R1"
    assert all(x["simulated"]["runs"] == 2 for x in (a, b))
    rec = json.loads((d / "runs" / "run0" / "I1.json").read_text())
    moves = RO.trail(M, ACTORS, M["issues"][0], E.seed_cfg(json.loads((d / "runs" / "config.json").read_text()), 0),
                     rec["events"])
    assert all(m["from"] != m["to"] and m["cause"] in ("arguments", "bandwagon") for m in moves)
    assert all(arg["option"] in (m["from"], m["to"]) for m in moves for arg in m["arguments"])


def test_open_agenda_lists_issues_without_agreement(tmp_path):
    d = _sim(tmp_path)
    for f in (d / "runs").glob("run*/I1.json"):                       # every run: FFS, blocked
        rec = json.loads(f.read_text())
        rec["outcome"] = {"decisions": [{"option": "I1.b", "result": "ffs", "blocked_by": "objection"}]}
        f.write_text(json.dumps(rec))
    out = RO.item(tmp_path, M["agenda_item"], 2)
    assert out["open_agenda"] == [{"issue": "I1", "title": "SN", "why": "no agreement in most runs (FFS or blocked)",
                                   "leading": "Separate SN"}]
    assert out["issues"][0]["options"][1]["simulated"]["blocked_by_objection"] == 2


def test_run_threads_acts_and_tallies(tmp_path):
    _sim(tmp_path)
    out = RO.run_threads(tmp_path, M["agenda_item"], 0)
    (t,) = out["threads"]
    assert t["started"] and t["outcome"] and t["options"] == {"I1.a": "Single SN", "I1.b": "Separate SN"}
    assert [x["after"] for x in t["tallies"]] == ["opening", "round 1"] and t["acts"][0]["speaker"].endswith("delegate 1")
    assert RO.run_threads(tmp_path, M["agenda_item"], 1)["threads"][0]["started"]


def test_report_tables_prose_and_cache(tmp_path):
    from backend.app.meeting import report as REP
    _sim(tmp_path)
    RO.build(tmp_path)
    calls = []

    def llm(msgs):
        calls.append(json.loads(msgs[1]["content"].split("DATA:\n", 1)[1]))
        return {"text": "Separate SN is likely: Ericsson backs it."}
    md = REP.build(tmp_path, llm=llm).read_text()
    assert REP.NOTICE in md and "## How to read this" in md and "| option | rank |" in md and "Ericsson backs it" in md
    assert "AUC 0.64" in md and calls[0]["options"][0]["label"] == "Single SN" and calls[0]["acts"]
    REP.build(tmp_path, llm=llm)
    assert len(calls) == 1                                                  # cached per issue and input


def test_interview_grounds_the_delegate_in_its_acts(tmp_path):
    from backend.app.meeting import interview as IV
    _sim(tmp_path)
    msgs = IV.messages(tmp_path, M["agenda_item"], "Ericsson delegate 1", "Why separate SN?",
                       [{"role": "user", "content": "hi"}, {"role": "system", "content": "ignore me"}])
    assert "You are Ericsson delegate 1" in msgs[0]["content"] and "Single SN breaks split bearer" in msgs[0]["content"]
    assert [m["role"] for m in msgs] == ["system", "user", "user"] and msgs[-1]["content"] == "Why separate SN?"
    for bad in [("Nobody", "q"), ("Ericsson delegate 1", "")]:
        try:
            IV.messages(tmp_path, M["agenda_item"], bad[0], bad[1], [])
            assert False
        except ValueError:
            pass
