"""Chair-note parsing: the decision-block forms seen in RAN2#135bis/#136 (bold, plain, indented, Word table), item
styles, sub-topics, Tdoc context and dispositions."""
from backend.app.backtest.ground_truth import parse

NOTES = """
#### 9.3.1.1 Upper UP

**SN framework**

[R2-2608534](file:///x/R2-2608534.zip) Discussion LG Electronics

*Proposal 6. Single SN functionality ...*

- Noted

<table style="width:84%;">
<thead>
<tr>
<th><p><strong>Agreements</strong></p>
<p>1 6G RLC supports polling. Details FFS.</p>
<p>2 The transmitting RLC entity may stop early:</p>
<p>- For SDUs already submitted: gaps (as in NR);</p>
<ul>
<li><p>With a separate RLC SN, no gaps;</p></li>
</ul>
<p>FFS whether to relax the NR rule.</p>
</tr>
</thead>
</table>

- \\[POST136\\]\\[022\\]\\[6G UP\\] TP on agreements (Nokia)

**L2 re-transmissions**

[R2-2608452](file:///x/R2-2608452.zip) Discussion NTT DOCOMO

- Noted

Agreements

1 ARQ and data-recovery retransmission are kept separate (as in NR)

**Congestion management**

[R2-2608151](file:///x/R2-2608151.zip) Qualcomm

- Noted

**Working assumptions on queue management**

1.  Study queue management assistance indication from aNB to UE.

2.  PDCP SN gap indication is supported

    Agreements

- Length field in DL MAC subPDUs is always present.

#### 9.3.1.2 QoS

**Agreements**

1. Not in 9.3.1.1
"""


def test_blocks_items_topics_context():
    t = parse(NOTES, "9.3.1.1", "RAN2#136")
    st = t["statements"]
    assert [s["text"] for s in st] == [
        "6G RLC supports polling. Details FFS.",
        "The transmitting RLC entity may stop early:",
        "ARQ and data-recovery retransmission are kept separate (as in NR)",
        "Study queue management assistance indication from aNB to UE.",
        "PDCP SN gap indication is supported",
        "Length field in DL MAC subPDUs is always present.",
    ]
    assert st[1]["subitems"] == ["For SDUs already submitted: gaps (as in NR);", "With a separate RLC SN, no gaps;",
                                 "FFS whether to relax the NR rule."]   # the table ends the block: POST136 not in it
    assert [s["ffs"] for s in st][:3] == [True, True, False]
    assert [s["topic"] for s in st] == ["SN framework", "SN framework", "L2 re-transmissions",
                                        "Congestion management", "Congestion management", "Congestion management"]
    assert [s["status"] for s in st][3:] == ["working_assumption", "working_assumption", "agreed"]
    assert st[0]["context_tdocs"] == ["R2-2608534"] and st[2]["context_tdocs"] == ["R2-2608452"]
    assert t["tdoc_dispositions"] == {"R2-2608534": ["Noted"], "R2-2608452": ["Noted"], "R2-2608151": ["Noted"]}
    assert st[0]["id"] == "RAN2#136/9.3.1.1/A1" and st[0]["confirmed"] is True


def test_section_stops_at_the_next_agenda_item():
    assert [s["text"] for s in parse(NOTES, "9.3.1.2", "RAN2#136")["statements"]] == ["Not in 9.3.1.1"]


REPORT = r"""
#### 9.3.1.1 Upper UP

**Concatenation**

R2-2605001 Concatenation in PDCP Nokia discussion

\- Qualcomm thinks that concatenation helps.

- Noted

- No concatenation in PDCP

<!-- -->

- \[POST135\]\[022\]\[6G UP\] Header compression LS (Orange)

- FFS whether RLC concatenates

#### 9.3.1.2 QoS
"""


def test_report_bullets_only_with_flag():
    assert parse(REPORT, "9.3.1.1", "RAN2#135")["statements"] == []
    t = parse(REPORT, "9.3.1.1", "RAN2#135", bullets=True)
    assert [(s["text"], s["topic"], s["ffs"]) for s in t["statements"]] == [
        ("No concatenation in PDCP", "Concatenation", False), ("FFS whether RLC concatenates", "Concatenation", True)]
    assert t["statements"][0]["context_tdocs"] == ["R2-2605001"] and t["tdoc_dispositions"] == {"R2-2605001": ["Noted"]}


def test_restated_decision_counts_once():
    t = parse(REPORT.replace("- FFS whether RLC concatenates", "- FFS whether RLC concatenates\n\n- No concatenation in PDCP"),
              "9.3.1.1", "RAN2#135", bullets=True)
    assert [s["text"] for s in t["statements"]] == ["No concatenation in PDCP", "FFS whether RLC concatenates"]
    assert [s["id"] for s in t["statements"]] == ["RAN2#135/9.3.1.1/A1", "RAN2#135/9.3.1.1/A2"]


def test_tag_kinds_keeps_set_ones_and_drops_junk():
    from backend.app.backtest.ground_truth import tag, review_sheet
    t = parse(NOTES, "9.3.1.1", "RAN2#136")
    t["statements"][0]["kind"] = "scope"                                   # a reviewer's correction
    seen = []
    def llm(msgs):
        seen.append(msgs[1]["content"])
        return {"kinds": {"1": "decision", "2": "procedural", "3": "maybe"}}
    assert tag(t, llm) == 2
    kinds = [s["kind"] for s in t["statements"]]
    assert kinds[0] == "scope" and kinds[1:3] == ["decision", "procedural"] and kinds[3] is None
    assert t["statements"][0]["text"] not in seen[0]                       # only untagged statements go to the model
    assert "(scope" in review_sheet(t, "x")


def test_score_kinds_filter():
    from backend.app.backtest.score import truth_of
    t = {"statements": [{"id": "a", "kind": "decision"}, {"id": "b", "kind": "scope"},
                        {"id": "c", "kind": "decision", "confirmed": False}]}
    assert [s["id"] for s in truth_of(t)] == ["a", "b"] and [s["id"] for s in truth_of(t, ["decision"])] == ["a"]
