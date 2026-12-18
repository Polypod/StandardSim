"""Converted Tdocs (Markdown with the ingest's YAML front matter) -> metadata and numbered proposals/observations.

The item parser is a copy of spark-stack rlm/skills/3gpp/helpers.py (tdoc_items, companies), the parser the
research harness is measured with; keep the two in step when one changes.
"""
import functools
import json
import pathlib
import re
from typing import Dict, List

_ITEM = re.compile(r"^[\s>*_\-•]*\**\s*(?P<kind>Proposal|Observation)\s*(?P<n>\d+(?:\.\d+)*(?:\s*-\s*\d+)?)\s*\**"
                   r"(?P<suffix>(?:\.\d+)*(?:-\d+)?)\s*\**\s*[:：.)\-]?\s*\**\s*(?P<text>.*)$", re.I)
_COMPANY_SUFFIX = re.compile(r"\s*(\(Rapporteur\)|,?\s*(Inc\.?|Incorporated|Corporation|Corp\.?|Ltd\.?|Co\.,? Ltd\.?|"
                             r"GmbH|AB|Oy|S\.A\.|LLC|Limited|Japan))\s*$", re.I)
_FIELD = re.compile(r'^(\w+): "(.*)"$')


@functools.lru_cache(maxsize=1)
def registry() -> dict:
    """companies.json: canonical names, aliases, classes."""
    return json.loads((pathlib.Path(__file__).with_name("companies.json")).read_text())


@functools.lru_cache(maxsize=1)
def _canon_map() -> Dict[str, str]:
    m = {}
    for name, c in registry()["companies"].items():
        for n in [name] + c.get("aliases", []):
            m[n.lower()] = name
    return m


def canonical(name: str) -> str:
    """One spelling per company ('Interdigital' -> 'InterDigital', 'Philipps' -> 'Philips'); unknown names unchanged."""
    return _canon_map().get(name.lower(), name)


def companies(source: str) -> List[str]:
    """'Huawei, HiSilicon' -> ['Huawei', 'HiSilicon']; 'Nokia (Rapporteur)' -> ['Nokia']; legal suffixes dropped;
    names made canonical (companies.json)."""
    out = []
    for part in re.split(r",\s*(?![^()]*\))|\s+and\s+|;", source or ""):
        part = part.strip()
        while True:
            new = _COMPANY_SUFFIX.sub("", part).strip(" ,")
            if new == part:
                break
            part = new
        if part and canonical(part) not in out:
            out.append(canonical(part))
    return out


def clean(s: str) -> str:
    s = re.sub(r"</?u>|\*\*|__|(?<!\w)_(?=\S)|(?<=\S)_(?!\w)|\\(?=[\[\]()*_#.>-])", "", s)
    s = re.sub(r"(?<![\w*])\*(?=\S)|(?<=\S)\*(?![\w*])", "", s)
    return re.sub(r"\s+", " ", s).strip()


def items(body: str) -> List[dict]:
    """[{kind, n, text}] verbatim (markup removed); an item listed twice keeps its last occurrence (the conclusion)."""
    lines = body.splitlines()
    found, cur = {}, None

    def close():
        if cur:
            k = (cur["kind"], cur["n"])
            cur["text"] = clean(" ".join(cur["text"]))
            if cur["text"]:
                found.pop(k, None)
                found[k] = cur
    for i, line in enumerate(lines):
        m = _ITEM.match(re.sub(r"</?u>", "", line))
        if m and not re.match(r"^\s*\|", line):
            close()
            n, text = re.sub(r"\s+", "", m.group("n") + m.group("suffix")), m.group("text")
            sub = re.match(r"^\**([a-z])\**\s*[:)]\s*(.*)$", text)
            if sub:
                n, text = n + sub.group(1), sub.group(2)
            cur = {"kind": m.group("kind").lower(), "n": n, "text": [text]}
            continue
        if cur is None:
            continue
        s = line.strip()
        if not s:
            nxt = next((l.strip() for l in lines[i + 1:] if l.strip()), "")
            if not re.match(r"^([-*•>]|\d+[.)]|[a-z][.)])\s", nxt):
                close()
                cur = None
            continue
        if s.startswith("#") or s.startswith("|"):
            close()
            cur = None
            continue
        cur["text"].append(s)
    close()
    return list(found.values())


def load(md_dir, agenda_item: str) -> List[dict]:
    """Every available Tdoc of the agenda item (and its sub-items): {tdoc, source, companies, title, type, status,
    summary, body, items}. Revised/withdrawn versions are left out (their revision carries the position)."""
    docs = []
    for f in sorted(pathlib.Path(md_dir).glob("*.md")):
        text = f.read_text(errors="replace")
        if not text.startswith("---\n"):
            continue
        head, _, body = text[4:].partition("\n---\n")
        meta = {m.group(1): m.group(2) for m in map(_FIELD.match, head.splitlines()) if m}
        ai = meta.get("agenda_item", "")
        if not meta.get("tdoc") or not (ai == agenda_item or ai.startswith(agenda_item + ".")):
            continue
        if meta.get("status", "available") not in ("available", "agreed", "approved", "noted", "endorsed"):
            continue
        docs.append({"tdoc": meta["tdoc"], "source": meta.get("source", ""), "companies": companies(meta.get("source", "")),
                     "title": meta.get("title", ""), "type": meta.get("type", ""), "agenda_item": ai,
                     "summary": bool(re.search(r"\b(summary|report of)\b", meta.get("title", ""), re.I)),
                     "body": body, "items": items(body)})
    return docs


def normalize(s: str) -> str:
    """For quote checks: markup, quotes/dashes variants and whitespace folded."""
    s = clean(s).lower()
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"[‐-―]", "-", s)
    return re.sub(r"\s+", " ", s)


def quote_in(quote: str, body: str) -> bool:
    q = normalize(quote).strip(" .\"'…")
    return len(q) >= 12 and q in normalize(body)


def by_tdoc(docs: List[dict]) -> Dict[str, dict]:
    return {d["tdoc"]: d for d in docs}
