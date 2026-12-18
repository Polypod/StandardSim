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
    for on, want in ((True, "working_assumption"), (False, "ffs")):
        c2 = cfg(); c2["effects"]["compromise"] = on
        s2 = E.IssueSim(M, ACTORS, ISSUE, c2)
        mine = "L2" if blocked == "Nokia" else "L1"
        s2.ledger[int(mine[1:]) - 1]["polarity"] = "con"
        s2.apply({"type": "act", "n": 1, "speaker": "Apple delegate 1", "company": "Apple",
                  "act": {"act": "propose_compromise", "compromise": {"label": "optional", "removes": [mine]}, "text": ""}})
        s2.apply({"type": "chair"})
        assert s2.outcome["decisions"][0]["result"] == want


def test_run_ablate_predictions(tmp_path):
    out = tmp_path / "run"
    outcomes = E.run(M, ACTORS, out, 2, cfg(), fake_llm(script))
    assert len(outcomes) == 2 and set(outcomes[0]) == {"I1"}
    ab = E.ablate(M, ACTORS, out, 2, cfg())
    assert set(ab) == {"all", "none"} | {f"no_{e}" for e in E.EFFECTS}
    assert ab["all"] == outcomes
    p = E.predictions(M, ab["all"], "engine")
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
