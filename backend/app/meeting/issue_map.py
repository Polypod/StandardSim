"""Issue map of one agenda item: what is argued, by whom, with which pros and cons (plan phase 2).

  python -m backend.app.meeting.issue_map <md dir> --ai 9.3.1.1 --meeting RAN2#136 [--out backtest/issue_map] [--fresh]
      [--prior <earlier truth.json>...]
  python -m backend.app.meeting.issue_map tally <issue_map.json> --tdocs R2-2608686,R2-2609212 --company Ericsson

1. Code: every available Tdoc's numbered proposals/observations (tdocs.py).
2. Model, one call: the issues the meeting must decide, each with its alternative options.
3. Model, one call per Tdoc: each item -> the (issue, option, stance) it argues; the pros/cons the Tdoc claims, typed
   by criterion (technical / market / complexity) with a verbatim quote (the ledger's seed); in a rapporteur's
   summary or email-discussion report, the views it attributes to named companies.
4. Code: quotes not found in the Tdoc are dropped (counted), reported companies must be named in the Tdoc, company
   positions per issue (a rapporteur's report takes precedence over a company's own items, as the plan's "feature
   lead tallies"). Model answers are cached per Tdoc, keyed by the issue list: a rerun only redoes what changed.
5. With --prior (carry-forward, plan phase 4): earlier meetings' agreements (truth format, e.g. backtest/truth/RAN2_135/
   *.json: the chair's decisions, known before the next meeting) -> model, one call: options an earlier agreement
   already states ("settled") or rules out ("excluded"). The engine and baseline (c) do not decide those again
   (open_issue). Positions and compromise proposals between meetings come from the new meeting's own Tdocs.
The graph is not touched: later phases read issue_map.json.
"""
import argparse
import hashlib
import json
import pathlib
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional

from . import tdocs as T

ROOT = pathlib.Path(__file__).resolve().parents[3]
STANCES = ("for", "against", "conditional")
CRITERIA = ("technical", "market", "complexity")
BODY_CHARS = 60000

ISSUES_PROMPT = """You prepare a 3GPP working group session. Below are all proposals (P) and observations (O) submitted
to one agenda item, each with its Tdoc and companies.
Group them into the ISSUES the meeting has to decide. An issue is one question with alternative answers (OPTIONS) that
companies argue for or against. Rules:
- Cover every proposal that asks the group to decide something; 6 to 20 issues; split an issue when companies could
  agree on one part and disagree on another.
- Options are mutually exclusive answers, named by the solution (e.g. "Single SN shared by PDCP and RLC", "Separate SN
  per layer"). A yes/no question gets two options: "<do X>" and "Do not <do X> / not needed now".
- 2 to 5 options per issue. Do not invent options nobody argues.
- Options must not overlap: if one option is a refinement or variant of another (e.g. "keep NR AM" and "NR AM with a
  configurable reliability target"), merge them, or make the refinement its own issue.
Answer JSON: {"issues": [{"id": "I1", "title": "<short>", "question": "<the decision>", "options": [{"id": "I1.a",
"label": "<solution>"}]}]}"""

EXCLUSIVE_PROMPT = """For each issue of a 3GPP agenda item below, decide whether its options are mutually exclusive
alternatives (the group can agree to only one, e.g. single SN vs separate SN) or a menu of mechanisms that can coexist
(e.g. rate adaptation and queue indications). Arguing for one option of an exclusive issue argues against the others.
Answer JSON: {"exclusive": {"I1": true, "I2": false}}"""

DOC_PROMPT = """You read one 3GPP contribution (Tdoc) against the issue list of its agenda item.
ISSUES (ids are fixed):
{issues}

Tasks:
1. "links": for EVERY numbered item of the Tdoc (P = proposal, O = observation; listed below), the issue options it
   argues: stance "for" (argues for the option, also in other words), "against" (argues against it or for an
   alternative that excludes it), "conditional" (for it only with a condition or a narrower scope). An item may argue
   on several issues; an item on none of the issues gets an empty list.
2. "ledger": the pros and cons the Tdoc claims for an option or against another one: criterion "technical"
   (performance, robustness, latency, overhead), "market" (deployment, operator or vendor need, ecosystem, timeline),
   or "complexity" (specification, implementation, testing effort); polarity "pro" or "con" for that option; a
   one-line claim; and a quote copied EXACTLY from the Tdoc (one sentence or clause, no ellipsis). At most 12.
3. "reported" (ONLY if the Tdoc is a summary or email-discussion report by a rapporteur/feature lead): the views it
   attributes to named companies: companies (exactly as written), issue, option, stance, and an exact quote.
Answer JSON: {{"links": [{{"item": "P1", "issue": "I1", "option": "I1.a", "stance": "for"}}], "ledger": [{{"issue": "I1",
"option": "I1.a", "criterion": "technical", "polarity": "pro", "claim": "...", "quote": "..."}}],
"reported": [{{"companies": ["..."], "issue": "I1", "option": "I1.a", "stance": "for", "quote": "..."}}]}}"""


PRIOR_PROMPT = """A 3GPP agenda item continues from earlier meetings. Below are the ISSUES of the coming meeting (each with its
options) and the AGREEMENTS earlier meetings already made (numbered). For each option decide, only in clear cases:
"settled": an earlier agreement already states this option (same content and direction; the meeting would not agree it
again), "excluded": an earlier agreement rules this option out (agreeing it would reverse that agreement). A related
but narrower, broader or merely compatible agreement is neither; an agreement to study, discuss further or consider
something (FFS, study scenario) settles nothing. Most options are neither: leave them out.
Answer JSON: {"settled": {"I1.a": [3]}, "excluded": {"I2.b": [1]}}"""


STANCE_PROMPT = """A 3GPP proposal or observation (TARGET) and, per company, that company's own numbered items on the
same issue. For each company decide its stance on TARGET: "aligned" (an item proposes or argues the same, fully or
partially, also in other words), "opposed" (an item argues against it or for an alternative that excludes it), or
"none" (its items are on the issue but do not address TARGET). Cite the item ref that decides it.
Answer JSON: {"stances": [{"company": "...", "stance": "aligned"|"opposed"|"none", "ref": "<item ref>"}]}"""


def _llm(messages, max_tokens=16384) -> dict:
    from ..utils.llm_client import LLMClient
    return LLMClient().chat_json_with_retry(messages, temperature=0.2, max_tokens=max_tokens)


def _ref(doc: dict, item: dict) -> str:
    return f"{doc['tdoc']} {item['kind'][0].upper()}{item['n']}"


def derive_issues(docs: List[dict], ai: str, llm: Callable = _llm) -> List[dict]:
    lines = [f"[{_ref(d, it)}] ({', '.join(d['companies'])}) {it['text'][:400]}" for d in docs for it in d["items"]]
    out = llm([{"role": "system", "content": ISSUES_PROMPT},
               {"role": "user", "content": f"Agenda item {ai}. {len(lines)} items:\n" + "\n".join(lines)}])
    issues = []
    for i, iss in enumerate(out.get("issues", []), 1):
        opts = [o for o in iss.get("options", []) if o.get("label")]
        if len(opts) >= 2:
            issues.append({"id": f"I{i}", "title": iss.get("title", ""), "question": iss.get("question", ""),
                           "options": [{"id": f"I{i}.{chr(97 + j)}", "label": o["label"]} for j, o in enumerate(opts)]})
    return issues


def mark_exclusive(issues: List[dict], llm: Callable = _llm) -> List[dict]:
    out = llm([{"role": "system", "content": EXCLUSIVE_PROMPT}, {"role": "user", "content": _issue_text(issues)}],
              max_tokens=4096).get("exclusive", {})
    return [i | {"exclusive": bool(out.get(i["id"], True))} for i in issues]


def _issue_text(issues: List[dict]) -> str:
    return "\n".join(f"{i['id']} {i['title']}: {i['question']}\n" + "\n".join(f"  {o['id']} {o['label']}" for o in i["options"])
                     for i in issues)


def classify(doc: dict, issues: List[dict], llm: Callable = _llm) -> dict:
    """The model's raw answer for one Tdoc (checked later by `check`)."""
    items = "\n".join(f"{it['kind'][0].upper()}{it['n']}: {it['text']}" for it in doc["items"]) or "(none)"
    body = doc["body"][:BODY_CHARS]
    user = (f"Tdoc {doc['tdoc']} ({doc['source']}): {doc['title']}"
            f"{' [rapporteur summary / report]' if doc['summary'] else ''}\n\nNUMBERED ITEMS:\n{items}\n\nTDOC TEXT:\n{body}")
    return llm([{"role": "system", "content": DOC_PROMPT.format(issues=_issue_text(issues))},
                {"role": "user", "content": user}])


def check(doc: dict, raw: dict, issues: List[dict]) -> dict:
    """Keep what is consistent with the issue list and the Tdoc text; count what was dropped and why."""
    opts = {o["id"]: i["id"] for i in issues for o in i["options"]}
    refs = {f"{it['kind'][0].upper()}{it['n']}" for it in doc["items"]}
    body_norm = T.normalize(doc["body"])
    dropped = Counter()

    def valid(e):
        ok = opts.get(e.get("option")) == e.get("issue") and e.get("stance", "for") in STANCES
        dropped["bad_option"] += not ok
        return ok
    links = [{"ref": f"{doc['tdoc']} {e['item']}", "issue": e["issue"], "option": e["option"], "stance": e["stance"]}
             for e in raw.get("links", []) if e.get("item") in refs and valid(e)]
    ledger = []
    for e in raw.get("ledger", []):
        if not valid(e) or e.get("criterion") not in CRITERIA or e.get("polarity") not in ("pro", "con"):
            continue
        if not T.quote_in(e.get("quote", ""), doc["body"]):
            dropped["quote_not_found"] += 1
            continue
        ledger.append({k: e[k] for k in ("issue", "option", "criterion", "polarity", "claim", "quote")} |
                      {"tdoc": doc["tdoc"], "companies": doc["companies"]})
    reported = []
    for e in raw.get("reported", []) if doc["summary"] else []:
        if not valid(e):
            continue
        if not T.quote_in(e.get("quote", ""), doc["body"]):
            dropped["quote_not_found"] += 1
            continue
        named = list(dict.fromkeys(T.canonical(c) for c in e.get("companies", []) if c and T.normalize(c) in body_norm))
        dropped["company_not_named"] += len(e.get("companies", [])) - len(named)
        if named:
            reported.append({"companies": named, "issue": e["issue"], "option": e["option"], "stance": e["stance"],
                             "quote": e["quote"], "tdoc": doc["tdoc"]})
    return {"links": links, "ledger": ledger, "reported": reported, "dropped": dict(+dropped)}


def positions(docs: List[dict], per_doc: Dict[str, dict], issues: List[dict]) -> Dict[str, dict]:
    """issue -> company -> {option, stance, evidence}: the option the company argues for most; a rapporteur's report
    replaces the company's own items for that issue."""
    votes = defaultdict(lambda: defaultdict(list))      # (issue, company) -> source -> [(option, stance, evidence)]
    comp = {d["tdoc"]: d["companies"] for d in docs}
    for tdoc, r in per_doc.items():
        for l in r["links"]:
            for c in comp[tdoc]:
                votes[(l["issue"], c)]["own"].append((l["option"], l["stance"], l["ref"]))
        for e in r["reported"]:
            for c in e["companies"]:
                votes[(e["issue"], c)]["reported"].append((e["option"], e["stance"], e["tdoc"] + " (report)"))
    out = defaultdict(dict)
    for (issue, company), src in votes.items():
        vs = src.get("reported") or src["own"]
        backing = Counter(o for o, s, _ in vs if s in ("for", "conditional"))
        if backing:
            option = backing.most_common(1)[0][0]
            stance = "support" if any(o == option and s == "for" for o, s, _ in vs) else "conditional"
        else:
            option, stance = Counter(o for o, _, _ in vs).most_common(1)[0][0], "oppose"
        out[issue][company] = {"option": option, "stance": stance, "evidence": sorted({e for _, _, e in vs})}
    return dict(out)


def load_prior(files) -> List[dict]:
    """Agreements from earlier meetings' truth files (statements a reviewer rejected are left out)."""
    return [{"id": s["id"], "text": " ".join([s["text"]] + s.get("subitems", []))}
            for f in files for s in json.loads(pathlib.Path(f).read_text())["statements"] if s.get("confirmed") is not False]


def carry_forward(issues: List[dict], prior: List[dict], llm: Callable = _llm) -> dict:
    """option id -> earlier agreements (ids) that settle or exclude it; ambiguous answers (both) and unknown ids dropped."""
    opts = {o["id"] for i in issues for o in i["options"]}
    raw = llm([{"role": "system", "content": PRIOR_PROMPT},
               {"role": "user", "content": "ISSUES:\n" + _issue_text(issues) + "\n\nAGREEMENTS:\n" +
                "\n".join(f"[{n}] {p['text']}" for n, p in enumerate(prior, 1))}])
    out = {}
    for kind in ("settled", "excluded"):
        got = raw.get(kind) if isinstance(raw, dict) else None
        out[kind] = {o: [prior[n - 1]["id"] for n in ns if isinstance(n, int) and 1 <= n <= len(prior)]
                     for o, ns in (got.items() if isinstance(got, dict) else []) if o in opts and isinstance(ns, list)}
        out[kind] = {o: ids for o, ids in out[kind].items() if ids}
    for o in set(out["settled"]) & set(out["excluded"]):
        del out["settled"][o], out["excluded"][o]
    return out


def open_issue(m: dict, issue: dict) -> Optional[dict]:
    """The issue as the meeting still has to decide it: options earlier agreements settled or excluded removed (m
    "prior"); None when nothing is left to decide (an exclusive issue with a settled option or one option left)."""
    pr = m.get("prior") or {}
    done = set(pr.get("settled", {})) | set(pr.get("excluded", {}))
    left = [o for o in issue["options"] if o["id"] not in done]
    if not left or issue.get("exclusive", True) and (set(pr.get("settled", {})) & {o["id"] for o in issue["options"]}
                                                     or len(left) == 1 < len(issue["options"])):
        return None
    return issue if len(left) == len(issue["options"]) else {**issue, "options": left}


def build(md_dir, ai: str, meeting: str, out_dir: pathlib.Path, fresh=False, llm: Callable = _llm, workers=4,
          prior: Optional[List[dict]] = None) -> dict:
    docs = T.load(md_dir, ai)
    out_dir.mkdir(parents=True, exist_ok=True)
    issues_file = out_dir / f"{ai}.issues.json"
    if fresh or not issues_file.exists():
        issues_file.write_text(json.dumps(derive_issues(docs, ai, llm), ensure_ascii=False, indent=1))
    issues = json.loads(issues_file.read_text())
    if any("exclusive" not in i for i in issues):
        issues = mark_exclusive(issues, llm)
        issues_file.write_text(json.dumps(issues, ensure_ascii=False, indent=1))
    key = hashlib.sha256((DOC_PROMPT + _issue_text(issues)).encode()).hexdigest()[:12]   # what the classifier sees
    cache = out_dir / f"{ai}.cache"
    cache.mkdir(exist_ok=True)

    def one(doc):
        f = cache / f"{doc['tdoc']}.{key}.json"
        if fresh or not f.exists():
            f.write_text(json.dumps(classify(doc, issues, llm), ensure_ascii=False, indent=1))
        return doc["tdoc"], check(doc, json.loads(f.read_text()), issues)
    with ThreadPoolExecutor(workers) as ex:
        per_doc = dict(ex.map(one, docs))
    dropped = Counter()
    for r in per_doc.values():
        dropped.update(r["dropped"])
    m = {"meeting": meeting, "agenda_item": ai, "issues": issues,
         "documents": [{k: d[k] for k in ("tdoc", "source", "companies", "title", "agenda_item", "summary")} for d in docs],
         "items": [{"ref": _ref(d, it), "tdoc": d["tdoc"], "kind": it["kind"], "text": it["text"]} for d in docs for it in d["items"]],
         "links": [l for r in per_doc.values() for l in r["links"]],
         "ledger": [e for r in per_doc.values() for e in r["ledger"]],
         "reported": [e for r in per_doc.values() for e in r["reported"]],
         "positions": positions(docs, per_doc, issues), "dropped": dict(dropped)}
    if prior:
        f = cache / f"prior.{hashlib.sha256(json.dumps([PRIOR_PROMPT, _issue_text(issues), prior]).encode()).hexdigest()[:12]}.json"
        if fresh or not f.exists():
            f.write_text(json.dumps(carry_forward(issues, prior, llm), ensure_ascii=False, indent=1))
        m["prior"] = {"agreements": prior} | json.loads(f.read_text())
    return m


def proposal_stances(m: dict, refs: List[str], cache_dir: pathlib.Path, llm: Callable = _llm, workers=4) -> Dict[str, dict]:
    """ref -> {"aligned": [companies], "opposed": [...], "evidence": {company: item ref}}: which companies react to one
    proposal, judged on their own items on the proposal's issues (the issue map gives the candidates, the model the
    stance; a cited item must be the company's own). Cached per (prompt, target, evidence)."""
    comp = {d["tdoc"]: d["companies"] for d in m["documents"]}
    text = {it["ref"]: it["text"] for it in m["items"]}
    issues_of = defaultdict(set)
    for l in m["links"]:
        issues_of[l["ref"]].add(l["issue"])
    cache_dir.mkdir(parents=True, exist_ok=True)

    def one(ref):
        own = set(comp[ref.split()[0]])
        cand = defaultdict(set)
        for l in m["links"]:
            if l["issue"] in issues_of[ref] and l["ref"] != ref:
                for c in comp[l["ref"].split()[0]]:
                    if c not in own:
                        cand[c].add(l["ref"])
        if not cand:
            return ref, {"aligned": [], "opposed": [], "evidence": {}}
        user = f"TARGET [{ref}]: {text[ref]}\n\n" + "\n\n".join(
            f"COMPANY {c}:\n" + "\n".join(f"[{r}] {text[r][:600]}" for r in sorted(rs)) for c, rs in sorted(cand.items()))
        f = cache_dir / (hashlib.sha256((STANCE_PROMPT + user).encode()).hexdigest()[:16] + ".json")
        if not f.exists():
            f.write_text(json.dumps(llm([{"role": "system", "content": STANCE_PROMPT}, {"role": "user", "content": user}],
                                        max_tokens=8192), ensure_ascii=False, indent=1))
        out = {"aligned": [], "opposed": [], "evidence": {}}
        for e in json.loads(f.read_text()).get("stances", []):
            c, st, r = e.get("company"), e.get("stance"), e.get("ref")
            if c in cand and st in ("aligned", "opposed") and r in cand[c] and c not in out["evidence"]:
                out[st].append(c)
                out["evidence"][c] = r
        return ref, out
    with ThreadPoolExecutor(workers) as ex:
        return dict(ex.map(one, refs))


def tally_checked(m: dict, bench_tdocs: List[str], company: str, cache_dir: pathlib.Path, llm: Callable = _llm) -> List[dict]:
    """The benchmark tally from proposal-level stances; co-signers of a benchmark Tdoc are aligned with its items."""
    own = {T.normalize(company)}
    comp = {d["tdoc"]: d["companies"] for d in m["documents"]}
    items = [it for it in m["items"] if it["tdoc"] in bench_tdocs]
    st = proposal_stances(m, [it["ref"] for it in items], cache_dir, llm)
    drop = lambda s: sorted(c for c in s if T.normalize(c) not in own)
    rows = []
    for it in items:
        aligned = set(st[it["ref"]]["aligned"]) | set(comp[it["tdoc"]])
        rows.append({"ref": it["ref"], "text": it["text"], "aligned": drop(aligned),
                     "opposed": drop(set(st[it["ref"]]["opposed"]) - aligned)})
    return rows


def tally(m: dict, bench_tdocs: List[str], company: str) -> List[dict]:
    """Per benchmark item: companies arguing for the same option (aligned) or for another option of the same issue /
    against it (opposed). Co-signers of a benchmark Tdoc are aligned with its items; the reviewing company is left out."""
    own = {T.normalize(company)}
    comp = {d["tdoc"]: d["companies"] for d in m["documents"]}
    by_opt = defaultdict(lambda: defaultdict(set))       # option -> stance -> companies
    for l in m["links"]:
        for c in comp[l["ref"].split()[0]]:
            by_opt[l["option"]][l["stance"]].add(c)
    for e in m["reported"]:
        for c in e["companies"]:
            by_opt[e["option"]][e["stance"]].add(c)
    issue = {i["id"]: i for i in m["issues"]}
    rows = []
    for it in m["items"]:
        if it["tdoc"] not in bench_tdocs:
            continue
        aligned, opposed = set(), set()
        for l in (l for l in m["links"] if l["ref"] == it["ref"]):
            same = by_opt[l["option"]]
            # backing another option is opposition only where the options exclude each other
            others = set().union(*(by_opt[o["id"]]["for"] for o in issue[l["issue"]]["options"] if o["id"] != l["option"])) \
                if issue[l["issue"]].get("exclusive", True) else set()
            backers = same["for"] | same["conditional"]
            if l["stance"] == "against":   # the item argues against the option: who backs it opposes the item
                agree, disagree = same["against"] | others, backers
            else:
                agree, disagree = backers, same["against"] | others
            aligned |= agree - disagree
            opposed |= disagree - agree
        aligned -= opposed               # disagreeing on any of the item's issues outweighs agreeing on another
        aligned |= set(comp[it["tdoc"]])
        opposed -= aligned
        drop = lambda s: sorted(c for c in s if T.normalize(c) not in own)
        rows.append({"ref": it["ref"], "text": it["text"], "aligned": drop(aligned), "opposed": drop(opposed)})
    return rows


def tally_markdown(rows: List[dict], company: str, main: str = "") -> str:
    """The delegate-review template's tally table; items of the main benchmark Tdoc unprefixed ("P1"), co-signed ones
    with their Tdoc ("R2-2609212 P1")."""
    out = [f"### Alignment Tally Table", "", f"| {company} Proposal / Observation | Aligned (#) | Opposed (#) | Aligned Companies | Opposed Companies |",
           "|----|----|----|----|----|"]
    for r in rows:
        label = r["ref"].removeprefix(main + " ") + ": " + re.sub(r"\s+", " ", r["text"])[:150].replace("|", "/")
        out.append(f"| {label} | {len(r['aligned'])} | {len(r['opposed'])} | {', '.join(r['aligned']) or 'none'} | "
                   f"{', '.join(r['opposed']) or 'none'} |")
    return "\n".join(out) + "\n"


def main():
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "tally":
        ap = argparse.ArgumentParser()
        ap.add_argument("cmd"); ap.add_argument("issue_map"); ap.add_argument("--tdocs", required=True)
        ap.add_argument("--company", required=True)
        ap.add_argument("--options-only", action="store_true", help="option-level tally, no proposal-level check")
        a = ap.parse_args()
        path = pathlib.Path(a.issue_map)
        m = json.loads(path.read_text())
        tdocs = a.tdocs.split(",")
        rows = tally(m, tdocs, a.company) if a.options_only else \
            tally_checked(m, tdocs, a.company, path.with_suffix(".stances"))
        print(tally_markdown(rows, a.company, main=tdocs[0]))
        return
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("md_dir"); ap.add_argument("--ai", required=True); ap.add_argument("--meeting", required=True)
    ap.add_argument("--out", default=str(ROOT / "backtest" / "issue_map")); ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--prior", nargs="*", default=[], help="earlier meetings' truth files (their agreements carry forward)")
    a = ap.parse_args()
    out_dir = pathlib.Path(a.out) / re.sub(r"[^\w.-]", "_", a.meeting)
    m = build(a.md_dir, a.ai, a.meeting, out_dir, a.fresh, prior=load_prior(a.prior))
    path = out_dir / f"{a.ai}.json"
    path.write_text(json.dumps(m, ensure_ascii=False, indent=1) + "\n")
    print(f"{len(m['issues'])} issues, {len(m['links'])} links of {len(m['items'])} items, {len(m['ledger'])} ledger entries, "
          f"{len(m['reported'])} reported views, dropped {m['dropped']}" +
          (f", carried forward: {len(m['prior']['settled'])} options settled, {len(m['prior']['excluded'])} excluded"
           if "prior" in m else "") + f" -> {path}")


if __name__ == "__main__":
    main()
