"""Meeting engine: acts, judge, ledger, social updates, chair rule, resume, replay = live, ablation, predictions."""
import copy
import json

from backend.app.meeting import engine as E

ISSUE = {"id": "I1", "title": "SN", "question": "Single or separate SN?", "exclusive": True,
         "options": [{"id": "I1.a", "label": "Single SN"}, {"id": "I1.b", "label": "Separate SN"}]}
M = {"meeting": "M", "agenda_item": "9.3.1.1", "issues": [ISSUE],
     "items": [{"ref": "R1 P1", "tdoc": "R1", "text": "Use separate SN"}],
     "links": [{"ref": "R1 P1", "issue": "I1", "option": "I1.b", "stance": "for"}],
     "ledger": [{"issue": "I1", "option": "I1.b", "criterion": "technical", "polarity": "pro", "claim": "split bearer works",
                 "companies": ["Ericsson"], "tdoc": "R1"},
                {"issue": "I1", "option": "I1.a", "criterion": "complexity", "polarity": "pro", "claim": "less overhead",
                 "companies": ["Nokia"], "tdoc": "R2"}]}


def company(stance, conv, weight, cls="infra_vendor", allies=None, position=True):
    return {"class": cls, "weight": weight, "allies": allies or {}, "expertise": {"technical": 0.5, "market": 0.1, "complexity": 0.4},
            "state": {"I1": {"stance": dict(stance), "conviction": conv, "position": {"option": "x"} if position else None}}}


ACTORS = {"companies": {"Ericsson": company({"I1.a": -0.4, "I1.b": 0.8}, 0.75, 0.75),
                        "Nokia": company({"I1.a": 0.8, "I1.b": -0.4}, 0.9, 1.0),
                        "Apple": company({"I1.a": 0.0, "I1.b": 0.4}, 0.3, 0.6, "device", position=True)},
          "delegates": [{"name": f"{c} delegate 1", "company": c, "class": "x", "seniority": "senior", "style": "insist",
                         "how": "", "expertise": {}, "positions": "-"} for c in ("Ericsson", "Nokia", "Apple")]}


def fake_llm(script):
    calls = []

    def llm(messages, temperature=0.7, max_tokens=None):
        calls.append(messages)
        if "feature lead (FL)" in messages[0]["content"]:
            ids = [l.split(" ")[0] for l in messages[1]["content"].splitlines() if l.startswith("L")]
            return {"label": "baseline, rest FFS", "ffs": "details", "removes": ids}
        if "You judge arguments" in messages[0]["content"]:
            return {"arguments": [{"n": 1, "strength": "evidence"}], "rebuttals": [{"n": 2, "holds": True}]}
        who = messages[0]["content"].split("You are ")[1].split(" delegate")[0]
        return script(who, len(calls))
    llm.calls = calls
    return llm


def script(who, n):
    if who == "Ericsson":
        return {"act": "raise_con", "option": "I1.a", "criterion": "technical", "claim": "breaks split bearer",
                "evidence": "simulation", "text": "Single SN breaks split bearer."}
    if who == "Nokia":
        return {"act": "rebut", "entry": "L1", "evidence": "split bearer is not needed", "text": "Not needed."}
    return {"act": "dance", "text": "hello"}                                   # invalid -> comment


def cfg(**kw):
    c = copy.deepcopy(E.CONFIG)
    c.update({"rounds": 1, "concurrency": 1, "min_supporters": 1} | kw)
    return c


def test_thread_ledger_judge_and_replay(tmp_path):
    llm = fake_llm(script)
    res = E.run_issue(M, ACTORS, ISSUE, cfg(), 0, llm, tmp_path / "I1.json")
    acts = [e for e in res["events"] if e["type"] == "act"]
    assert [a["act"]["act"] for a in acts] == ["raise_con", "rebut", "comment"] or \
           sorted(a["act"]["act"] for a in acts) == ["comment", "raise_con", "rebut"]
    sim = E.IssueSim(M, ACTORS, ISSUE, cfg())
    for ev in res["events"]:
        sim.apply(ev)
    new = sim.ledger[-1]
    assert new["polarity"] == "con" and new["option"] == "I1.a" and new["heard"] == {"Ericsson", "Nokia", "Apple"}
    judged = [e for e in res["events"] if e["type"] == "judge"][0]
    assert sim.entry("L1")["status"] == ("rebutted" if judged["rebuttals"].get("L1") else "raised")
    assert res["outcome"] == E.replay(M, ACTORS, ISSUE, cfg(), res["events"])          # replay = live
    n = len(llm.calls)
    assert E.run_issue(M, ACTORS, ISSUE, cfg(), 0, llm, tmp_path / "I1.json") == json.loads((tmp_path / "I1.json").read_text())
    assert len(llm.calls) == n                                                    # finished issue is not redone


def test_chair_sustained_objection_and_compromise():
    c = cfg()
    sim = E.IssueSim(M, ACTORS, ISSUE, c)
    sim.apply({"type": "chair"})
    d = sim.outcome["decisions"][0]
    blocked = "Nokia" if d["option"] == "I1.b" else "Ericsson"
    assert d["result"] == "ffs" and blocked in d["objectors"]
    # a compromise removing a con raised by the objector -> working assumption; without the effect -> ffs
    for on, want in ((True, "agreed_ffs"), (False, "ffs")):
        c2 = cfg(); c2["effects"]["compromise"] = on
        s2 = E.IssueSim(M, ACTORS, ISSUE, c2)
        mine = "L2" if blocked == "Nokia" else "L1"
        s2.apply({"type": "act", "n": 1, "speaker": "Apple delegate 1", "company": "Apple",
                  "act": {"act": "propose_compromise", "compromise": {"label": "optional", "removes": [mine]}, "text": ""}})
        s2.apply({"type": "chair"})
        assert s2.outcome["decisions"][0]["result"] == want


def test_run_ablate_predictions(tmp_path):
    out = tmp_path / "run"
    outcomes = E.run(M, ACTORS, out, 2, cfg(), fake_llm(script))
    assert len(outcomes) == 2 and set(outcomes[0]) == {"I1"}
    ab = E.ablate(M, ACTORS, out, 2, cfg())
    fx = E.CONFIG["effects"]
    assert set(ab) == {"default", "all", "none"} | {("no_" if fx[e] else "with_") + e for e in E.EFFECTS}
    assert ab["default"] == outcomes                    # replaying the run's own config reproduces it
    p = E.predictions(M, ab["default"], "engine")
    assert [x["id"] for x in p["predictions"]] == ["e-I1.a", "e-I1.b"]
    assert all(0 <= x["p"] <= 1 for x in p["predictions"]) and p["predictions"][1]["text"].startswith("SN: Separate SN")


def test_non_exclusive_issue_decides_each_option():
    iss = dict(ISSUE, exclusive=False)
    actors = copy.deepcopy(ACTORS)
    actors["companies"]["Ericsson"]["state"]["I1"]["stance"] = {"I1.a": 0.5, "I1.b": 0.8}
    actors["companies"]["Nokia"]["state"]["I1"]["stance"] = {"I1.a": 0.8, "I1.b": -0.6}   # convinced objection to b
    sim = E.IssueSim(M, actors, iss, cfg())
    sim.apply({"type": "chair"})
    res = {d["option"]: d["result"] for d in sim.outcome["decisions"]}
    assert res == {"I1.a": "agreed", "I1.b": "ffs"}     # both can pass on their own; b is blocked by Nokia


def test_min_supporters():
    sim = E.IssueSim(M, ACTORS, dict(ISSUE, exclusive=False), cfg(min_supporters=3))
    sim.apply({"type": "chair"})
    assert all(d["result"] == "ffs" for d in sim.outcome["decisions"])          # at most 2 companies back an option


def test_statement_tie_break_is_stable():
    from backend.app.meeting import merit
    m = dict(M, items=[{"ref": "R1 P1", "text": "first"}, {"ref": "R2 P1", "text": "second"}],
             links=[{"ref": "R1 P1", "option": "I1.b", "stance": "for"}, {"ref": "R2 P1", "option": "I1.b", "stance": "for"}])
    assert merit.statement(m, ISSUE, "I1.b") == "SN: Separate SN (e.g. first)"


def test_fl_compromise_unblocks_candidate(tmp_path):
    c = cfg(rounds=0)
    sim = E.IssueSim(M, ACTORS, ISSUE, c)
    assert sim.decisions()[0]["blocked_by"] == "objection"
    res = E.run_issue(M, ACTORS, ISSUE, c, 0, fake_llm(script), tmp_path / "I1.json")
    assert any(e["type"] == "fl_compromise" for e in res["events"])
    assert res["outcome"]["decisions"][0]["result"] == "agreed_ffs"
    off = cfg(rounds=0); off["effects"]["compromise"] = False
    assert E.replay(M, ACTORS, ISSUE, off, res["events"])["decisions"][0]["result"] == "ffs"
    res2 = E.run_issue(M, ACTORS, ISSUE, c, 0, lambda *a, **k: {"label": "x", "removes": []}, tmp_path / "I1b.json")
    assert res2["outcome"]["decisions"][0]["result"] == "ffs"           # defers nothing -> objection stands


def test_budget_jitter_not_discussed(tmp_path):
    m = dict(M, issues=[ISSUE, dict(ISSUE, id="I2")])
    actors = copy.deepcopy(ACTORS)
    for v in actors["companies"].values():
        v["state"]["I2"] = copy.deepcopy(v["state"]["I1"]); v["state"]["I2"]["position"] = None
    actors["companies"]["Apple"]["state"]["I2"]["position"] = {"option": "x"}
    c = cfg(issue_share=0.5, rank_noise=0.0)
    assert E.agenda(m, actors, c, 0) == {"I1"}                           # more stake
    assert E.seed_cfg(c, 1) == E.seed_cfg(c, 1) and E.seed_cfg(c, 1)["support_level"] != E.seed_cfg(c, 2)["support_level"]
    res = E.run_issue(m, actors, m["issues"][1], c, 0, fake_llm(script), tmp_path / "I2.json", treated=False)
    assert res["outcome"] == {"decisions": [], "not_discussed": True} and len(res["events"]) == 1


def test_judge_ignores_malformed_rows():
    sim = E.IssueSim(M, ACTORS, ISSUE, cfg())
    act = {"n": 1, "act": {"act": "raise_pro", "option": "I1.a", "criterion": "technical", "claim": "c", "text": "t"}}
    bad = [{"arguments": ["n 1: reasoned"], "rebuttals": "none"}, ["x"], {"arguments": [{"n": [1], "strength": "evidence"}]}]
    for out in bad:
        assert E._judge(sim, [act], lambda *a, **k: out) == {"type": "judge", "strength": {}, "rebuttals": {}}
    good = E._judge(sim, [act], lambda *a, **k: {"arguments": [{"n": 1, "strength": "evidence"}]})
    assert good["strength"] == {"1": "evidence"}


def test_carry_forward_settled_and_excluded(tmp_path):
    from backend.app.meeting import merit
    agreed = {"agreements": [{"id": "M0/A1", "text": "Single SN"}, {"id": "M0/A2", "text": "No triple SN"}]}
    m = dict(M, prior=agreed | {"settled": {"I1.a": ["M0/A1"]}, "excluded": {}})
    def no_llm(*a, **k):
        raise AssertionError("a settled issue needs no model call")
    res = E.run_issue(m, ACTORS, ISSUE, cfg(), 0, no_llm, tmp_path / "I1.json")
    assert res["outcome"] == {"decisions": [], "settled": True}
    live = E.run_issue(M, ACTORS, ISSUE, cfg(), 0, fake_llm(script), tmp_path / "I1live.json")
    assert E.replay(m, ACTORS, ISSUE, cfg(), live["events"]) == {"decisions": [], "settled": True}   # recorded thread ignored
    assert E.agenda(m, ACTORS, cfg(), 0) == set()                                # outside the time budget
    assert all(x["p"] == 0 for x in E.predictions(m, [{"I1": res["outcome"]}], "e")["predictions"])
    assert merit.baseline_c(m)["predictions"] and all(x["p"] == 0 for x in merit.baseline_c(m)["predictions"])
    # an excluded option leaves a non-exclusive issue; the FL opening names the earlier agreement
    iss = dict(ISSUE, exclusive=False, options=ISSUE["options"] + [{"id": "I1.c", "label": "Triple SN"}])
    actors = copy.deepcopy(ACTORS)
    for v in actors["companies"].values():
        v["state"]["I1"]["stance"]["I1.c"] = 0.9
    m2 = dict(M, issues=[iss], prior=agreed | {"settled": {}, "excluded": {"I1.c": ["M0/A2"]}})
    left = E.open_issue(m2, iss)
    sim = E.IssueSim(m2, actors, left, cfg())
    assert sim.opts == ["I1.a", "I1.b"] and set(sim.state["Nokia"]["stance"]) == {"I1.a", "I1.b"}
    assert "No triple SN" in E._fl_text(sim, opening=True) and "No triple SN" not in E._fl_text(sim, opening=False)
    assert E.open_issue(dict(m2, issues=[dict(iss, exclusive=True)]), dict(iss, exclusive=True)) == \
        dict(iss, exclusive=True, options=iss["options"][:2])                    # two options still open
    assert E.open_issue(dict(m2, prior=agreed | {"settled": {}, "excluded": {"I1.c": ["x"], "I1.b": ["x"]}}),
                        dict(iss, exclusive=True)) is None                       # one left on an exclusive issue


def test_trend_channel_posts_heavy_weights_and_operators():
    actors = copy.deepcopy(ACTORS)
    actors["companies"]["Apple"]["weight"] = 0.2                                   # light, not an operator: silent
    actors["companies"]["Vodafone"] = company({"I1.a": 0.6, "I1.b": -0.2}, 0.5, 0.1, "operator")
    actors["companies"]["Tiny"] = company({"I1.a": 0.0, "I1.b": 0.2}, 0.5, 0.9)    # no preference above support_level
    on = cfg(); on["effects"]["trend"] = True
    posts = [e for e in E.IssueSim(M, actors, ISSUE, on).ledger if e["source"] == "trend"]
    assert [(e["id"], e["companies"], e["option"]) for e in posts] == [
        ("T1", ["Nokia"], "I1.a"), ("T2", ["Ericsson"], "I1.b"), ("T3", ["Vodafone"], "I1.a")]
    assert all(e["criterion"] == "market" and e["heard"] == set(actors["companies"]) for e in posts)
    assert not [e for e in E.IssueSim(M, actors, ISSUE, cfg()).ledger if e["source"] == "trend"]
    assert [e["id"] for e in E.IssueSim(M, actors, ISSUE, on).ledger if e["source"] != "trend"] == ["L1", "L2"]
