"""Chair notes / meeting report (Markdown from spark-stack's ingest) -> what one agenda item decided.

  python -m backend.app.backtest.ground_truth <md file> <agenda item> --meeting RAN2#136 [--out backtest/truth]
  python -m backend.app.backtest.ground_truth tag <truth.json>...     # kind per statement (model), kept once set

Writes <out>/<meeting folder>/<ai>.json (statements + Tdoc dispositions) and <ai>.md (review sheet). Statements come
from the chair's decision blocks ("Agreements", "Agreements on X", "Working assumption(s)" as a bold or plain line, an
indented line, or a Word table cell), item by item ("1 ...", "1. ...", "- ...", sub-bullets attached). Each statement
keeps the chair's sub-topic (the bold heading above it) and the Tdocs treated since the previous block. Parsing is
deterministic and the text is the chair's verbatim, so a statement counts as confirmed (`confirmed: true`); a reviewer
rejects one with `confirmed: false` and a `note` (plan decision D6).

Kind (tag, one model call per file): "decision" settles a technical question (supported / not supported, a baseline, a
choice between alternatives, an agreed behaviour, also as a working assumption or with details FFS), "scope" frames the
study without settling a choice (what to study, scenarios, assumptions on the study's scope, options to be studied),
"procedural" (LS, postponement, email discussion, TR/TP handling, FFS only). Outcome prediction is scored on decisions
(score --kinds decision); early study meetings decide little. A set kind is never overwritten (a reviewer corrects it
in the JSON; re-extraction keeps it like confirmed).

--bullets (meeting-report drafts without decision headers, e.g. RAN2#135): every top-level unescaped "- " line outside
a table is the chair's decision too, unless it is a Tdoc disposition or an email discussion ("- [POST..."); company
comments in these reports are escaped ("\\- Nokia thinks ...") and do not count.
"""
import argparse
import html
import json
import pathlib
import re
from dataclasses import asdict, replace, dataclass, field
from typing import List, Optional

TDOC = re.compile(r"\bR2-\d{7}\b")
HEADER = re.compile(r"^(agreements?|working assumptions?|agreements? \(working assumptions?\))(\s+on\s+.+?)?\s*:?$", re.I)
NUMBERED = re.compile(r"^(\d{1,2})[.)]?\s+(\S.*)$")
BULLET = re.compile(r"^(?:\\-|[-*•])\s+(\S.*)$")
DISPOSITION = re.compile(r"^(?:\\-|-)\s+(Noted|Agreed|Endorsed|Approved|Revised(?: to| in)?\b.*|Withdrawn|Not treated|"
                         r"Postponed|Merged.*|Treated.*|Continued.*|Superseded.*|Not pursued|Not agreed|Rejected)\s*$", re.I)


@dataclass
class Statement:
    id: str
    agenda_item: str
    topic: str
    status: str            # agreed | working_assumption
    ffs: bool              # part of it is explicitly left for further study
    text: str
    subitems: List[str] = field(default_factory=list)
    header: str = ""
    context_tdocs: List[str] = field(default_factory=list)
    line: int = 0
    confirmed: Optional[bool] = True   # verbatim chair text; a reviewer sets False with a note to reject it
    note: str = ""
    kind: Optional[str] = None         # decision | scope | procedural (tag), a reviewer may correct it


def _plain(line: str) -> str:
    """Markdown/HTML decoration off: bold, italics, quote markers, tags, escaped dashes."""
    s = re.sub(r"<[^>]+>", " ", line)
    s = html.unescape(s).replace(" ", " ")
    s = re.sub(r"^\s*>\s?", "", s)
    s = s.replace("**", "").strip()
    s = re.sub(r"^\*(.+)\*$", r"\1", s).strip()
    return re.sub(r"\s+", " ", s)


def _lines(md: str) -> List[tuple]:
    """(line number, text, in a table) with Word tables flattened: every <p>/<li>/<th>/<td> becomes its own line
    (<li> as '- ')."""
    out, in_table = [], False
    for no, raw in enumerate(md.split("\n"), 1):
        if re.search(r"<table\b", raw):
            in_table = True
        if "<" in raw and re.search(r"<(p|li|th|td|tr|table|ul|ol)\b|</", raw):
            raw = re.sub(r"<li>\s*<p>", "<li>", raw)
            for part in re.split(r"(?=<li\b)|(?=<p\b)|(?=<th\b)|(?=<td\b)", raw):
                bullet = part.startswith("<li")
                text = _plain(part)
                if text:
                    out.append((no, ("- " if bullet and not BULLET.match(text) else "") + text, in_table))
        else:
            out.append((no, raw, in_table))
        if re.search(r"</table>", raw):
            in_table = False
    return out


def section(md: str, ai: str) -> List[tuple]:
    """The lines under the agenda item's heading up to the next heading of the same or a higher level."""
    lines = md.split("\n")
    for i, l in enumerate(lines):
        m = re.match(r"^(#+)\s+" + re.escape(ai) + r"\b", l)
        if m:
            level = len(m.group(1))
            end = next((j for j in range(i + 1, len(lines)) if re.match(r"^#{1,%d}\s" % level, lines[j])), len(lines))
            return [(i + 1 + no, t, tab) for no, t, tab in _lines("\n".join(lines[i + 1:end]))]
    raise SystemExit(f"agenda item {ai} not found")


def parse(md: str, ai: str, meeting: str, bullets: bool = False) -> dict:
    rows = section(md, ai)
    statements: List[Statement] = []
    dispositions: dict = {}
    topic, recent, last_tdoc = "", [], None
    i = 0
    while i < len(rows):
        no, raw, in_tab = rows[i]
        plain = _plain(raw)
        m_tdoc = re.match(r"^\[?(R2-\d{7})\]?", plain)
        if m_tdoc:
            last_tdoc = m_tdoc.group(1)
            if last_tdoc not in recent:
                recent.append(last_tdoc)
        elif last_tdoc and DISPOSITION.match(raw.strip()):
            d = DISPOSITION.match(raw.strip()).group(1)
            if d not in dispositions.setdefault(last_tdoc, []):
                dispositions[last_tdoc].append(d)
        elif re.fullmatch(r"\*\*[^*]+\*\*", raw.strip()) and not HEADER.match(plain):
            topic = plain
        if HEADER.match(plain):
            header = plain
            wa = "working assumption" in header.lower()
            items, j, block_in_table = [], i + 1, rows[i][2]
            while j < len(rows):
                n2, r2, in_table = rows[j]
                if block_in_table and not in_table:
                    break  # the table cell held the whole block
                p2 = _plain(r2)
                if not p2:
                    j += 1
                    continue
                if (r2.lstrip().startswith("#") or TDOC.match(p2.lstrip("[")) or HEADER.match(p2)
                        or re.fullmatch(r"\*\*[^*]+\*\*", r2.strip())):
                    break
                num, bul = NUMBERED.match(p2), BULLET.match(p2)
                if num and (not items or items[-1]["kind"] == "num"):
                    items.append({"kind": "num", "text": num.group(2), "sub": [], "line": n2})
                elif bul and items and items[-1]["kind"] == "num":
                    items[-1]["sub"].append(bul.group(1))
                elif bul:
                    items.append({"kind": "bul", "text": bul.group(1), "sub": [], "line": n2})
                elif items and (r2.startswith((" ", "\t")) or in_table):
                    items[-1]["sub"].append(p2)       # continuation: indented, or within the same table cell
                elif not items:
                    items.append({"kind": "num", "text": p2, "sub": [], "line": n2})  # unnumbered single agreement
                else:
                    break
                j += 1
            for it in items:
                text = it["text"]
                whole = " ".join([text] + it["sub"])
                statements.append(Statement(
                    id=f"{meeting}/{ai}/A{len(statements) + 1}", agenda_item=ai, topic=topic,
                    status="working_assumption" if wa or "working assumption" in whole.lower() else "agreed",
                    ffs=bool(re.search(r"\bFFS\b|further stud", whole, re.I)), text=text, subitems=it["sub"],
                    header=header, context_tdocs=list(recent), line=it["line"]))
            recent = []
            i = j
            continue
        if bullets and raw.startswith("- ") and not in_tab and not DISPOSITION.match(raw.strip()) \
                and not re.match(r"- \\?\[", raw):
            text = _plain(raw[2:])
            statements.append(Statement(
                id=f"{meeting}/{ai}/A{len(statements) + 1}", agenda_item=ai, topic=topic,
                status="working_assumption" if "working assumption" in text.lower() else "agreed",
                ffs=bool(re.search(r"\bFFS\b|further stud", text, re.I)), text=text, header="report bullet",
                context_tdocs=list(recent), line=no))
            recent = []
        i += 1
    seen, unique = set(), []
    for s in statements:            # a block the chair restates later (RAN2#135bis 9.3.1.3.3) is one decision each
        if s.text not in seen:
            seen.add(s.text)
            unique.append(replace(s, id=f"{meeting}/{ai}/A{len(unique) + 1}"))
    return {"meeting": meeting, "agenda_item": ai, "statements": [asdict(s) for s in unique],
            "tdoc_dispositions": dispositions}


KINDS = ("decision", "scope", "procedural")
KIND_PROMPT = """You classify the decisions a 3GPP RAN2 meeting recorded for one agenda item (numbered STATEMENTS).
"decision": settles a technical question: something is supported or not supported, adopted as a baseline, chosen
  between alternatives, or a behaviour/function is agreed (also as a working assumption, or with details FFS; an
  assumption that fixes a design choice counts).
"scope": frames the study without settling a choice: what to study or consider, study scenarios, assumptions about the
  study's scope or deployment, lists of options or candidates to be studied, problem statements, aims.
"procedural": LS sent or approved, postponement or waiting for another group, email discussions, TR/TP handling, a
  statement that only leaves something FFS.
Answer JSON: {"kinds": {"1": "decision"}}"""


def tag(truth: dict, llm=None) -> int:
    """Kind for every statement without one (one model call); returns how many were tagged."""
    todo = [s for s in truth["statements"] if s.get("kind") not in KINDS]
    if not todo:
        return 0
    if llm is None:
        from ..utils.llm_client import LLMClient
        llm = lambda msgs: LLMClient().chat_json(msgs, temperature=0, max_tokens=4096)
    text = "\n".join(f"[{n}] {s['text']}" + "".join(f"\n    - {x}" for x in s.get("subitems", []))
                     for n, s in enumerate(todo, 1))
    got = llm([{"role": "system", "content": KIND_PROMPT}, {"role": "user", "content": "STATEMENTS:\n" + text}])
    got = got.get("kinds") if isinstance(got, dict) else None
    n = 0
    for i, s in enumerate(todo, 1):
        k = got.get(str(i)) if isinstance(got, dict) else None
        if k in KINDS:
            s["kind"], n = k, n + 1
    return n


def review_sheet(truth: dict, source: str) -> str:
    out = [f"# Ground truth {truth['meeting']} AI {truth['agenda_item']}", "",
           f"Source: `{source}`. Statements are the chair's text verbatim and count as confirmed; to reject one set "
           f"`confirmed: false` with a `note` in the JSON. Kind (decision / scope / procedural) is the model's tag: correct "
           f"`kind` in the JSON.", ""]
    topic = None
    for s in truth["statements"]:
        if s["topic"] != topic:
            topic = s["topic"]
            out += ["", f"## {topic or '(no sub-topic)'}", ""]
        flags = ", ".join(f for f in (s.get("kind") or "", ("WA" if s["status"] == "working_assumption" else ""),
                                      ("FFS" if s["ffs"] else "")) if f)
        out.append(f"- **{s['id'].rsplit('/', 1)[1]}**{' (' + flags + ')' if flags else ''}: {s['text']}")
        out += [f"  - {x}" for x in s["subitems"]]
        out.append(f"  - <sub>line {s['line']}; after {', '.join(s['context_tdocs']) or '-'}</sub>")
    out += ["", "## Tdoc dispositions", ""] + [f"- {t}: {', '.join(d)}" for t, d in sorted(truth["tdoc_dispositions"].items())]
    return "\n".join(out) + "\n"


def main():
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "tag":
        for f in sys.argv[2:]:
            path = pathlib.Path(f)
            truth = json.loads(path.read_text())
            n = tag(truth)
            path.write_text(json.dumps(truth, ensure_ascii=False, indent=1) + "\n")
            path.with_suffix(".md").write_text(review_sheet(truth, truth.get("source", "")))
            print(f"{f}: tagged {n}; " + ", ".join(f"{k} {sum(s.get('kind') == k for s in truth['statements'])}" for k in KINDS))
        return
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("md"); ap.add_argument("ai"); ap.add_argument("--meeting", required=True)
    ap.add_argument("--bullets", action="store_true", help="report format: unescaped top-level bullets are decisions")
    ap.add_argument("--out", default=str(pathlib.Path(__file__).resolve().parents[3] / "backtest" / "truth"))
    a = ap.parse_args()
    truth = parse(pathlib.Path(a.md).read_text(), a.ai, a.meeting, a.bullets)
    truth["source"] = pathlib.Path(a.md).name
    folder = pathlib.Path(a.out) / re.sub(r"[^\w.-]", "_", a.meeting)
    folder.mkdir(parents=True, exist_ok=True)
    js = folder / f"{a.ai}.json"
    if js.exists():  # keep a reviewer's decisions for statements that are still there
        old = {s["text"]: s for s in json.loads(js.read_text())["statements"]}
        for s in truth["statements"]:
            if s["text"] in old:
                s["confirmed"], s["note"] = old[s["text"]]["confirmed"], old[s["text"]]["note"]
                s["kind"] = old[s["text"]].get("kind")
    js.write_text(json.dumps(truth, ensure_ascii=False, indent=1) + "\n")
    (folder / f"{a.ai}.md").write_text(review_sheet(truth, truth["source"]))
    print(f"{len(truth['statements'])} statements, {len(truth['tdoc_dispositions'])} Tdoc dispositions -> {js}")


if __name__ == "__main__":
    main()
