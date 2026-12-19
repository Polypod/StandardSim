"""Actors: delegates per lead Tdoc (D3), supporters, weights kept across rebuilds (D4), initial state, audit."""
import json

from backend.app.meeting import actors as A

M = {"meeting": "M", "agenda_item": "9.3.1.1",
     "issues": [{"id": "I1", "title": "SN framework", "exclusive": True,
                 "options": [{"id": "I1.a", "label": "Single SN shared by PDCP and RLC"}, {"id": "I1.b", "label": "Separate SN"}]},
                {"id": "I2", "title": "Queue management", "exclusive": False,
                 "options": [{"id": "I2.a", "label": "Rate adaptation"}, {"id": "I2.b", "label": "Queue indication in L2"}]}],
     "documents": [{"tdoc": f"R{i}", "companies": ["Nokia"], "summary": False} for i in range(6)] +
                  [{"tdoc": "R9", "companies": ["Ericsson", "Apple", "KDDI"], "summary": False},
                   {"tdoc": "R10", "companies": ["Apple"], "summary": True}],
     "items": [{"ref": "R0 P1", "tdoc": "R0", "text": "single SN"}, {"ref": "R9 P1", "tdoc": "R9", "text": "queue indication"}],
     "ledger": [{"tdoc": "R0", "criterion": "complexity"}, {"tdoc": "R0", "criterion": "complexity"},
                {"tdoc": "R9", "criterion": "technical"}],
     "positions": {"I1": {"Nokia": {"option": "I1.a", "stance": "support", "evidence": ["R0 P1", "R1 P1", "R2 P1"]}},
                   "I2": {"Ericsson": {"option": "I2.b", "stance": "conditional", "evidence": ["R9 P1"]}}}}


def llm(messages, max_tokens=None):
    n = int(messages[1]["content"].split("N = ")[1].split()[0])
    return {"delegates": [{"how": "Relies on simulation results."}] + [{"how": "Seeks compromise."}] * (n - 1)}


def test_build(tmp_path):
    a = A.build(M, tmp_path, llm)
    c = a["companies"]
    assert (c["Nokia"]["delegates"], c["Ericsson"]["delegates"], c["Apple"]["delegates"], c["KDDI"]["delegates"]) == (3, 1, 0, 0)
    assert not c["Apple"]["speaks"] and c["Apple"]["allies"] == {"Ericsson": 1, "KDDI": 1}
    assert [d["name"] for d in a["delegates"]] == ["Nokia delegate 1", "Nokia delegate 2", "Nokia delegate 3", "Ericsson delegate 1"]
    assert [(d["seniority"], d["style"]) for d in a["delegates"]] == [
        ("senior", "insist"), ("mid", "insist"), ("junior", "insist"), ("senior", "bridge")]  # Ericsson: joint Tdoc
    s = c["Nokia"]["state"]
    assert s["I1"]["stance"] == {"I1.a": 0.8, "I1.b": -0.4} and s["I1"]["conviction"] == 0.75
    assert s["I2"] == {"stance": {"I2.a": 0.0, "I2.b": 0.0}, "conviction": 0.1, "position": None}
    assert c["Ericsson"]["state"]["I2"]["stance"] == {"I2.a": 0.0, "I2.b": 0.4}   # non-exclusive: others untouched
    assert c["Nokia"]["expertise"] == {"technical": 0.2, "market": 0.2, "complexity": 0.6}
    assert c["Nokia"]["class"] == "infra_vendor" and c["Nokia"]["weight"] == 1.0
    assert a["audit"] == []
    assert 'supports "Single SN shared by PDCP and RLC" (R0 P1, R1 P1, R2 P1)' in a["delegates"][0]["positions"]
    # an edited weight survives a rebuild
    wf = tmp_path / "9.3.1.1.weights.json"
    w = json.loads(wf.read_text()); w["companies"]["KDDI"]["weight"] = 0.95; wf.write_text(json.dumps(w))
    assert A.build(M, tmp_path, llm)["companies"]["KDDI"]["weight"] == 0.95


def test_audit_flags_positions_in_style_text_and_budget(tmp_path):
    a = A.build(M, tmp_path, llm)
    a["delegates"][0]["how"] = "Always pushes a single SN shared by PDCP and RLC."
    a["params"]["persona_budget_chars"] = 100
    problems = A.audit(a, M)
    assert any("style text states a position" in p for p in problems)
    assert any("> budget 100" in p for p in problems)


def test_style_rules():
    st = lambda *ps: {f"I{i}": {"position": {"stance": p} if p else None} for i, p in enumerate(ps)}
    assert A.style_of(st("oppose", "support", "support"), 0, 3) == "object"
    assert A.style_of(st("conditional", "support", "support"), 0, 3) == "bridge"
    assert A.style_of(st("support", "support", "support"), 0.6, 3) == "bridge"
    assert A.style_of(st("support", None), 0, 1) == "concede"
    assert A.style_of(st("support", "support", "support"), 0, 2) == "insist"


def test_style_claiming_unreported_evidence_is_asked_again_then_dropped(tmp_path):
    asked = []

    def claims(messages, max_tokens=None):
        asked.append(messages[1]["content"])
        n = int(messages[1]["content"].split("N = ")[1].split()[0])
        nokia_retry = "Nokia" in messages[1]["content"] and "previous answer claimed" in messages[1]["content"]
        how = "Relies on simulation results." if nokia_retry else "Cites field-trial data and prototypes."
        return {"delegates": [{"how": how}] * n}
    a = A.build(M, tmp_path, claims)
    how = {d["name"]: d["how"] for d in a["delegates"]}
    assert how["Nokia delegate 1"] == "Relies on simulation results."     # fixed on the second ask
    assert how["Ericsson delegate 1"] == ""                                # still claims: style text dropped
    assert sum("previous answer claimed field-trial, prototyp" in x for x in asked) == 2 and a["audit"] == []
    d = dict(a["delegates"][0], how="Leans on deployment experience.")
    assert any("claims evidence" in p for p in A.audit(dict(a, delegates=[d]), M))
