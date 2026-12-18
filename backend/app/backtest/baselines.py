"""Baseline predictions the simulation must beat (plan phase 1).

  python -m backend.app.backtest.baselines tally <answer.md with a tally table> --meeting RAN2#136 --ai 9.3.1.1 \
      [--md-dir ~/data/3gpp/md_files] [--out backtest/predictions]

(a) tally rule: a proposal is predicted agreed when at least MIN_ALIGNED companies are aligned, aligned outnumber
opposed MIN_RATIO to 1, and no major company (the TOP_N largest contributors to the agenda item by Tdoc count) opposes;
p = aligned / (aligned + opposed + 1), halved when a major company opposes. The rule's numbers are fixed here, before
any result is seen, and are not tuned on a test meeting. Tallies today come from spark-stack's research harness
(delegate review "Alignment Tally Table": the reviewing company's proposals only); phase 2's issue map gives full ones.
"""
import argparse
import json
import pathlib
import re
from collections import Counter
from typing import Dict, List

MIN_ALIGNED, MIN_RATIO, TOP_N = 3, 2.0, 10
ROOT = pathlib.Path(__file__).resolve().parents[3]


def _companies(cell: str) -> List[str]:
    cell = re.sub(r"\([^)]*\)", "", cell)  # (TP), (R2-...), (+ X partial), (x2 docs)
    out = []
    for c in cell.split(","):
        c = c.replace("*", "").strip()
        if c and c.lower() not in ("none", "—", "-"):
            out.append(c)
    return out


def parse_tally_table(md: str) -> List[dict]:
    """Rows of a '| Proposal | Aligned (#) | Opposed (#) | Aligned Companies | Opposed Companies |' table."""
    rows, in_table = [], False
    for line in md.split("\n"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else None
        if cells and len(cells) >= 5 and re.search(r"aligned", cells[1], re.I) and re.search(r"opposed", cells[2], re.I):
            in_table = True
            continue
        if not cells:
            in_table = False
            continue
        if in_table and len(cells) >= 5 and not set(cells[0]) <= set("-: "):
            rows.append({"label": cells[0], "aligned": _companies(cells[3]), "opposed": _companies(cells[4])})
    return rows


def contributors(md_dir: pathlib.Path, ai: str) -> Counter:
    """Company -> Tdocs it (co-)authored in the agenda item (and its sub-items), from the converted Tdocs' headers."""
    n = Counter()
    for f in md_dir.glob("*.md"):
        head = f.read_text(errors="replace").split("\n---", 1)[0]
        m_ai, m_src = re.search(r'^agenda_item: "([^"]+)"', head, re.M), re.search(r'^source: "([^"]+)"', head, re.M)
        if m_ai and m_src and (m_ai.group(1) == ai or m_ai.group(1).startswith(ai + ".")):
            for c in re.split(r",|;| and ", re.sub(r"\([^)]*\)", "", m_src.group(1))):
                if c.strip():
                    n[c.strip()] += 1
    return n


def _norm(c: str) -> str:
    return re.sub(r"[^a-z0-9]", "", c.lower().replace("corporation", "").replace("inc", "").replace("electronics", ""))


def tally_rule(rows: List[dict], major: set) -> List[dict]:
    preds = []
    for i, r in enumerate(rows, 1):
        a, o = len(r["aligned"]), len(r["opposed"])
        major_against = sorted(c for c in r["opposed"] if _norm(c) in major)
        agreed = a >= MIN_ALIGNED and a >= MIN_RATIO * o and not major_against
        p = a / (a + o + 1) * (0.5 if major_against else 1.0)
        text = re.sub(r"^(R2-\d{7}\s+)?[PO]\d+:\s*", "", r["label"])
        p = p if agreed else min(p, 0.49)
        preds.append({"id": f"t{i}", "text": text, "status": "agreed", "p": round(p, 3),
                      "tdocs": re.findall(r"R2-\d{7}", r["label"]),
                      "basis": f"aligned {a}, opposed {o}" + (f", major opposed: {', '.join(major_against)}" if major_against else "")})
    return preds


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("tally"); p.add_argument("answer"); p.add_argument("--meeting", required=True)
    p.add_argument("--ai", required=True); p.add_argument("--md-dir", default=str(pathlib.Path.home() / "data/3gpp/md_files"))
    p.add_argument("--name", default="tally-rule"); p.add_argument("--out", default=str(ROOT / "backtest" / "predictions"))
    a = ap.parse_args()
    folder = "TSGR2_" + a.meeting.split("#", 1)[1]
    counts = contributors(pathlib.Path(a.md_dir) / folder, a.ai)
    major = {_norm(c) for c, _ in counts.most_common(TOP_N)}
    rows = parse_tally_table(pathlib.Path(a.answer).read_text())
    preds = tally_rule(rows, major)
    out = pathlib.Path(a.out) / re.sub(r"[^\w.-]", "_", a.meeting) / f"{a.ai}.{a.name}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"meeting": a.meeting, "agenda_item": a.ai, "method": a.name,
                               "major_companies": [c for c, _ in counts.most_common(TOP_N)],
                               "source": str(a.answer), "predictions": preds}, ensure_ascii=False, indent=1) + "\n")
    print(f"{len(rows)} tally rows -> {sum(p['p'] >= 0.5 for p in preds)} predicted agreed -> {out}")


if __name__ == "__main__":
    main()
