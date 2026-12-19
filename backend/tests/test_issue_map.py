"""Issue map: Tdoc loading, checks on the model's answers, positions (report precedence), benchmark tally."""
import json

from backend.app.meeting import issue_map as IM
from backend.app.meeting import tdocs as T

DOC = '''---
tdoc: "{tdoc}"
source: "{source}"
title: "{title}"
agenda_item: "9.3.1.1"
status: "{status}"
---
{body}
'''
ISSUES = [{"id": "I1", "title": "SN", "question": "Single or separate SN?",
           "options": [{"id": "I1.a", "label": "Single SN"}, {"id": "I1.b", "label": "Separate SN"}]}]


def write(tmp_path):
    files = {
        "R2-1.md": dict(tdoc="R2-1", source="Ericsson", title="SN design", status="available",
                        body="Separate SNs keep split bearers simple.\n\nProposal 1: Use separate SN spaces.\n\nObservation 2: A single SN saves header bits."),
        "R2-2.md": dict(tdoc="R2-2", source="Nokia, Huawei Inc.", title="Unified RLC", status="available",
                        body="Proposal 1: Use one SN shared by PDCP and RLC."),
        "R2-3.md": dict(tdoc="R2-3", source="Apple (Rapporteur)", title="Report of email discussion 008", status="available",
                        body="Samsung and vivo prefer separate SN. Nokia supports a single SN."),
        "R2-4.md": dict(tdoc="R2-4", source="Sony", title="old", status="revised", body="Proposal 1: x"),
    }
    for name, f in files.items():
        (tmp_path / name).write_text(DOC.format(**f))


def fake_llm(messages, max_tokens=None):
    user = messages[1]["content"]
    if "ids are fixed" not in messages[0]["content"]:
        return {"issues": [{"title": "SN", "question": "q", "options": [{"label": "Single SN"}, {"label": "Separate SN"}]},
                           {"title": "one option only", "options": [{"label": "x"}]}]}
    if user.startswith("Tdoc R2-1"):
        return {"links": [{"item": "P1", "issue": "I1", "option": "I1.b", "stance": "for"},
                          {"item": "O2", "issue": "I1", "option": "I1.a", "stance": "conditional"},
                          {"item": "P9", "issue": "I1", "option": "I1.a", "stance": "for"},       # no such item
                          {"item": "P1", "issue": "I1", "option": "I2.a", "stance": "for"}],     # option of no issue
                "ledger": [{"issue": "I1", "option": "I1.b", "criterion": "complexity", "polarity": "pro", "claim": "c",
                            "quote": "Separate SNs keep split bearers simple."},
                           {"issue": "I1", "option": "I1.b", "criterion": "market", "polarity": "pro", "claim": "c",
                            "quote": "Operators demand separate SNs everywhere."}]}               # invented quote
    if user.startswith("Tdoc R2-2"):
        return {"links": [{"item": "P1", "issue": "I1", "option": "I1.a", "stance": "for"}]}
    return {"links": [], "reported": [
        {"companies": ["Samsung", "vivo", "Oppo"], "issue": "I1", "option": "I1.b", "stance": "for",
         "quote": "Samsung and vivo prefer separate SN."},                                        # Oppo not named
        {"companies": ["Nokia"], "issue": "I1", "option": "I1.a", "stance": "for", "quote": "Nokia supports a single SN."}]}


def test_build_checks_positions_and_tally(tmp_path):
    write(tmp_path)
    docs = T.load(tmp_path, "9.3.1")
    assert [d["tdoc"] for d in docs] == ["R2-1", "R2-2", "R2-3"]          # revised left out; sub-items included
    assert docs[1]["companies"] == ["Nokia", "Huawei"] and docs[2]["summary"]
    m = IM.build(tmp_path, "9.3.1", "M", tmp_path / "out", llm=fake_llm, workers=1)
    assert [i["id"] for i in m["issues"]] == ["I1"]
    assert len(m["links"]) == 3 and len(m["ledger"]) == 1
    assert m["dropped"] == {"bad_option": 1, "quote_not_found": 1, "company_not_named": 1}
    assert m["reported"][0]["companies"] == ["Samsung", "vivo"]
    pos = m["positions"]["I1"]
    assert pos["Ericsson"]["option"] in ("I1.a", "I1.b") and pos["Huawei"]["option"] == "I1.a"
    assert pos["Nokia"] == {"option": "I1.a", "stance": "support", "evidence": ["R2-3 (report)"]}  # report wins
    rows = {r["ref"]: r for r in IM.tally(m, ["R2-1"], "Ericsson")}
    assert rows["R2-1 P1"]["aligned"] == ["Samsung", "vivo"]
    assert rows["R2-1 P1"]["opposed"] == ["Huawei", "Nokia"]
    assert "Ericsson" not in rows["R2-1 O2"]["aligned"]
    md = IM.tally_markdown(list(rows.values()), "Ericsson")
    assert "| R2-1 P1: Use separate SN spaces. | 2 | 2 | Samsung, vivo | Huawei, Nokia |" in md
    calls = []
    IM.build(tmp_path, "9.3.1", "M", tmp_path / "out", llm=lambda msg, **kw: calls.append(1) or fake_llm(msg), workers=1)
    assert calls == []                                                    # all from the cache


def test_quote_check_folds_markup_and_typography():
    body = "We **observe** that the “single SN”\nreduces   overhead – clearly."
    assert T.quote_in('the "single SN" reduces overhead - clearly', body)
    assert not T.quote_in("short", body) and not T.quote_in("the double SN reduces overhead", body)


def test_tally_multi_issue_items_and_non_exclusive_options():
    m = {"documents": [{"tdoc": "B", "companies": ["Ericsson"]}, {"tdoc": "X", "companies": ["CATT"]},
                       {"tdoc": "Y", "companies": ["Apple"]}, {"tdoc": "Z", "companies": ["Intel"]}],
         "issues": [{"id": "I1", "exclusive": True, "options": [{"id": "I1.a"}, {"id": "I1.b"}]},
                    {"id": "I2", "exclusive": True, "options": [{"id": "I2.a"}, {"id": "I2.b"}]},
                    {"id": "I3", "exclusive": False, "options": [{"id": "I3.a"}, {"id": "I3.b"}]}],
         "items": [{"ref": "B P1", "tdoc": "B", "text": "If split bearer, separate SN"},
                   {"ref": "B P2", "tdoc": "B", "text": "Queue indication"}],
         "links": [{"ref": "B P1", "issue": "I1", "option": "I1.b", "stance": "for"},     # separate SN
                   {"ref": "B P1", "issue": "I2", "option": "I2.a", "stance": "for"},     # split bearer
                   {"ref": "B P2", "issue": "I3", "option": "I3.a", "stance": "for"},
                   {"ref": "X P1", "issue": "I1", "option": "I1.a", "stance": "for"},     # CATT: single SN ...
                   {"ref": "X P2", "issue": "I2", "option": "I2.a", "stance": "for"},     # ... and split bearer
                   {"ref": "Y P1", "issue": "I1", "option": "I1.b", "stance": "for"},
                   {"ref": "Z P1", "issue": "I3", "option": "I3.b", "stance": "for"}],    # Intel: another mechanism
         "reported": []}
    rows = {r["ref"]: r for r in IM.tally(m, ["B"], "Ericsson")}
    assert rows["B P1"]["aligned"] == ["Apple"] and rows["B P1"]["opposed"] == ["CATT"]
    assert rows["B P2"]["aligned"] == [] and rows["B P2"]["opposed"] == []   # coexisting options: no opposition


def test_proposal_stances_keep_only_own_cited_items(tmp_path):
    m = {"documents": [{"tdoc": "B", "companies": ["Ericsson"]}, {"tdoc": "X", "companies": ["CATT"]},
                       {"tdoc": "Y", "companies": ["Apple", "KDDI"]}],
         "items": [{"ref": "B P1", "tdoc": "B", "text": "separate SN"}, {"ref": "X P1", "tdoc": "X", "text": "single SN"},
                   {"ref": "Y P3", "tdoc": "Y", "text": "separate SN too"}],
         "links": [{"ref": "B P1", "issue": "I1", "option": "I1.b", "stance": "for"},
                   {"ref": "X P1", "issue": "I1", "option": "I1.a", "stance": "for"},
                   {"ref": "Y P3", "issue": "I1", "option": "I1.b", "stance": "for"}]}
    seen = []

    def llm(messages, max_tokens=None):
        seen.append(messages[1]["content"])
        return {"stances": [{"company": "CATT", "stance": "opposed", "ref": "X P1"},
                            {"company": "Apple", "stance": "aligned", "ref": "Y P3"},
                            {"company": "KDDI", "stance": "aligned", "ref": "X P1"},     # not KDDI's item: dropped
                            {"company": "Nokia", "stance": "aligned", "ref": "Y P3"}]}   # not a candidate
    rows = IM.tally_checked(m, ["B"], "Ericsson", tmp_path, llm)
    assert rows == [{"ref": "B P1", "text": "separate SN", "aligned": ["Apple"], "opposed": ["CATT"]}]
    assert "COMPANY CATT:\n[X P1] single SN" in seen[0] and "Ericsson" not in seen[0].split("TARGET")[1].split("\n\n", 1)[1]
    IM.tally_checked(m, ["B"], "Ericsson", tmp_path, llm)
    assert len(seen) == 1                                                  # cached


def test_carry_forward_keeps_only_clear_valid_answers():
    prior = [{"id": "M0/A1", "text": "Single SN"}, {"id": "M0/A2", "text": "Separate SN is not pursued"}]
    raw = {"settled": {"I1.a": [1], "I9.z": [1], "I1.b": [5]}, "excluded": {"I1.a": [2], "I1.b": [2, "x"]}}
    out = IM.carry_forward(ISSUES, prior, lambda *a, **k: raw)
    assert out == {"settled": {}, "excluded": {"I1.b": ["M0/A2"]}}     # I1.a both -> dropped; unknown ids/numbers dropped
    assert IM.carry_forward(ISSUES, prior, lambda *a, **k: ["junk"]) == {"settled": {}, "excluded": {}}
