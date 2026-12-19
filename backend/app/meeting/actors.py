"""Grounded actors of one agenda item: companies, delegates, weights, personas, initial social state (plan phase 3).

  python -m backend.app.meeting.actors <issue_map.json> [--out backtest/actors] [--fresh]

- Companies come from the issue map. A company that leads a Tdoc (first-listed source) speaks, with delegates in
  proportion to its lead Tdocs (D3, cap 3); a company that only co-signs is a silent supporter (counts in camps and
  tallies, does not take the floor).
- Weights (D4): class base (companies.json) x contribution volume; written to <ai>.weights.json, edits there win on
  every rebuild, shown in the report.
- Persona = positions rendered by code from the issue map (option, stance, evidence refs) + expertise profile by code
  (criteria of the company's own ledger entries) + seniority, style and a short "how" text by the model from the
  company's own items. The audit checks that every position equals the issue map's and that the model's text states
  none (no option label or issue title in it) and fits the budget.
- Initial social state per delegate and issue (D7): stance per option in [-1, 1], conviction in [0, 1], the company
  anchor (stubbornness target), allies from co-signed Tdocs.
"""
import argparse
import hashlib
import json
import math
import pathlib
import re
from collections import Counter, defaultdict
from typing import Callable, Dict, List

from . import tdocs as T

ROOT = pathlib.Path(__file__).resolve().parents[3]
STYLES = ("insist", "bridge", "concede", "object")
SENIORITY = ("senior", "mid", "junior")
DEFAULTS = {"delegates_cap": 3, "delegates_at_lead_tdocs": [2, 4], "volume_saturation_tdocs": 4,
            "persona_budget_chars": 3000}

STYLE_PROMPT = """You describe how a company's delegates argue in a 3GPP working group, from the company's own
contributions below. Each delegate's seniority and style are given (style "insist": holds its line and repeats
evidence; "bridge": seeks compromise text; "concede": yields on details when a strong argument stands; "object":
raises sustained objections). Write per delegate "how": 1-2 sentences on the way it argues in that style (the kind of
evidence it relies on - only kinds its contributions below actually use, e.g. simulation results, analysis,
specification effort; tone; when it yields). Never attribute field trials, prototypes, deployments, measurements or
customer data unless the contributions below report them: the delegate would claim them in the meeting.
Describe MANNER, never content: name no technical position, option, proposal or mechanism (the delegate gets its
positions separately).
Answer JSON: {"delegates": [{"how": "..."}]}"""


def _llm(messages, max_tokens=4096) -> dict:
    from ..utils.llm_client import LLMClient
    return LLMClient().chat_json_with_retry(messages, temperature=0.4, max_tokens=max_tokens)


def style_of(state: Dict[str, dict], co_signed_share: float, lead: int) -> str:
    """From the company's own record: opposes a lot -> object; conditional positions or mostly joint Tdocs -> bridge;
    small contributor with few positions -> concede; otherwise insist."""
    ps = [s["position"]["stance"] for s in state.values() if s["position"]]
    if ps and ps.count("oppose") / len(ps) >= 0.3:
        return "object"
    if (ps and ps.count("conditional") / len(ps) >= 0.3) or co_signed_share > 0.5:
        return "bridge"
    if len(ps) <= 2 and lead <= 1:
        return "concede"
    return "insist"


def seniority_of(i: int, cls: str) -> str:
    """The lead delegate of a heavy-weight class (class base >= 0.9: vendors, chipsets, operators) is senior; further
    delegates are mid, then junior."""
    return ("senior" if T.registry()["classes"].get(cls, 0.5) >= 0.9 else "mid") if i == 0 else ("mid" if i == 1 else "junior")


def contribution(m: dict) -> Dict[str, dict]:
    """company -> {lead: Tdocs it leads, total: Tdocs it is on, tdocs: [...]}; rapporteur reports left out."""
    out = defaultdict(lambda: {"lead": 0, "total": 0, "tdocs": []})
    for d in m["documents"]:
        if d["summary"] or not d["companies"]:
            continue
        out[d["companies"][0]]["lead"] += 1
        for c in d["companies"]:
            out[c]["total"] += 1
            out[c]["tdocs"].append(d["tdoc"])
    return dict(out)


def weights(contrib: Dict[str, dict], path: pathlib.Path) -> dict:
    """{params, companies: {name: {class, weight, lead, total}}}; values already in the file (edited) are kept."""
    reg = T.registry()
    old = json.loads(path.read_text()) if path.exists() else {}
    params = DEFAULTS | old.get("params", {})
    comps = {}
    for c, n in sorted(contrib.items()):
        cls = reg["companies"].get(c, {}).get("class", "other")
        w = reg["classes"][cls] * (0.5 + 0.5 * min(1.0, n["total"] / params["volume_saturation_tdocs"]))
        comps[c] = {"class": cls, "weight": round(w, 3), "lead": n["lead"], "total": n["total"]} | \
            {k: v for k, v in old.get("companies", {}).get(c, {}).items() if k in ("class", "weight")}
    out = {"_doc": "D4 weights: class base (companies.json) x (0.5 + 0.5 x min(1, Tdocs / volume_saturation_tdocs)). "
                   "Edit class/weight per company or params; a rebuild keeps them.", "params": params, "companies": comps}
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n")
    return out


def n_delegates(lead: int, params: dict) -> int:
    return min(params["delegates_cap"], 1 + sum(lead >= t for t in params["delegates_at_lead_tdocs"])) if lead else 0


def expertise(m: dict, tdocs: List[str]) -> Dict[str, float]:
    """Share of the company's own ledger entries per criterion, smoothed (one pseudo-count each)."""
    c = Counter(e["criterion"] for e in m["ledger"] if e["tdoc"] in tdocs)
    total = sum(c.values()) + 3
    return {k: round((c[k] + 1) / total, 2) for k in ("technical", "market", "complexity")}


def initial_state(m: dict, company: str) -> Dict[str, dict]:
    """issue -> {stance: {option: [-1, 1]}, conviction, position}: from the company's issue-map position; no position =
    undecided (all 0, low conviction). Conviction grows with the evidence behind the position."""
    out = {}
    for iss in m["issues"]:
        p = m["positions"].get(iss["id"], {}).get(company)
        stance = {o["id"]: 0.0 for o in iss["options"]}
        if not p:
            out[iss["id"]] = {"stance": stance, "conviction": 0.1, "position": None}
            continue
        if p["stance"] == "oppose":
            stance[p["option"]] = -0.7
        else:
            stance[p["option"]] = 0.8 if p["stance"] == "support" else 0.4
            if iss.get("exclusive", True):
                for o in stance:
                    if o != p["option"]:
                        stance[o] = -0.4 if p["stance"] == "support" else -0.2
        out[iss["id"]] = {"stance": stance, "conviction": round(min(0.9, 0.3 + 0.15 * min(4, len(p["evidence"]))), 2),
                          "position": p}
    return out


def allies(m: dict) -> Dict[str, Dict[str, int]]:
    """company -> {co-signer: co-signed Tdocs}."""
    out = defaultdict(Counter)
    for d in m["documents"]:
        for a in d["companies"]:
            for b in d["companies"]:
                if a != b:
                    out[a][b] += 1
    return {a: dict(c.most_common()) for a, c in out.items()}


def positions_text(m: dict, company: str) -> str:
    lab = {o["id"]: o["label"] for i in m["issues"] for o in i["options"]}
    word = {"support": "supports", "conditional": "supports with conditions", "oppose": "opposes"}
    lines = []
    for iss in m["issues"]:
        p = m["positions"].get(iss["id"], {}).get(company)
        if p:
            ev = ", ".join(p["evidence"][:3]) + (" ..." if len(p["evidence"]) > 3 else "")
            lines.append(f"- {iss['title']}: {word[p['stance']]} \"{lab[p['option']]}\" ({ev})")
    return "\n".join(lines) or "- (no position of its own in this agenda item)"


def persona_text(d: dict, m: dict) -> str:
    """The delegate's system context (also for interviews)."""
    ex = ", ".join(f"{k} {v:.0%}" for k, v in d["expertise"].items())
    return (f"You are {d['name']}, a {d['seniority']} delegate of {d['company']} ({d['class']}) in {m['meeting']}, agenda "
            f"item {m['agenda_item']}. You argue for your company's positions:\n{d['positions']}\n"
            f"Your arguments draw on: {ex}. Style: {d['style']}. {d['how']}")


CLAIMED = re.compile(r"field[- ]trial|prototyp|deploy|measurement|customer|commercial|operator data|real[- ]world", re.I)


def _claimed(how: str, own: str) -> set:
    """Evidence words in a style text that the company's own contributions never use."""
    return {x.group(0).lower() for x in CLAIMED.finditer(how)} - {x.group(0).lower() for x in CLAIMED.finditer(own)}


def audit(actors: dict, m: dict) -> List[str]:
    """Problems found (empty = passes): positions differ from the issue map, the model's text states a position, the
    style text claims evidence (trials, prototypes, deployments ...) the company's contributions never mention, or a
    persona exceeds the budget."""
    problems = []
    labels = [o["label"].lower() for i in m["issues"] for o in i["options"]] + [i["title"].lower() for i in m["issues"]]
    budget = actors["params"]["persona_budget_chars"]
    for d in actors["delegates"]:
        state = actors["companies"][d["company"]]["state"]
        for iss, s in state.items():
            if s["position"] != m["positions"].get(iss, {}).get(d["company"]):
                problems.append(f"{d['name']}: position on {iss} differs from the issue map")
        if d["positions"] != positions_text(m, d["company"]):
            problems.append(f"{d['name']}: positions text is not the issue map's")
        hit = [l for l in labels if len(l) >= 8 and l in d["how"].lower()]
        if hit:
            problems.append(f"{d['name']}: style text states a position ({hit[0]!r})")
        own = " ".join(it["text"] for it in m["items"] if it["tdoc"] in actors["companies"][d["company"]]["tdocs"])
        claimed = _claimed(d["how"], own)
        if claimed:
            problems.append(f"{d['name']}: style text claims evidence its contributions do not mention ({sorted(claimed)[0]!r})")
        if len(persona_text(d, m)) > budget:
            problems.append(f"{d['name']}: persona {len(persona_text(d, m))} chars > budget {budget}")
    return problems


def build(m: dict, out_dir: pathlib.Path, llm: Callable = _llm, fresh=False) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    ai = m["agenda_item"]
    contrib = contribution(m)
    w = weights(contrib, out_dir / f"{ai}.weights.json")
    text = {it["ref"]: it["text"] for it in m["items"]}
    al = allies(m)
    cache = out_dir / f"{ai}.cache"
    cache.mkdir(exist_ok=True)
    companies, delegates = {}, []
    for c, n in sorted(contrib.items(), key=lambda x: (-x[1]["lead"], x[0])):
        k = n_delegates(n["lead"], w["params"])
        own = [r for r in text if r.split()[0] in n["tdocs"]]
        state = initial_state(m, c)
        joint = sum(1 for d in m["documents"] if d["tdoc"] in n["tdocs"] and len(d["companies"]) > 1) / max(1, len(n["tdocs"]))
        style = style_of(state, joint, n["lead"])
        roles = [(seniority_of(i, w["companies"][c]["class"]), style) for i in range(k)]
        companies[c] = {"class": w["companies"][c]["class"], "weight": w["companies"][c]["weight"], "lead_tdocs": n["lead"],
                        "tdocs": n["tdocs"], "speaks": k > 0, "delegates": k, "allies": al.get(c, {}),
                        "expertise": expertise(m, n["tdocs"]), "state": state}
        if not k:
            continue
        user = f"Company {c} ({companies[c]['class']}), N = {k} delegates: " + \
            "; ".join(f"delegate {i + 1}: {sn}, {st}" for i, (sn, st) in enumerate(roles)) + ". Its contributions' items:\n" + \
            "\n".join(f"[{r}] {text[r][:300]}" for r in own[:40])
        own_text = " ".join(text[r] for r in own)
        prof = []
        for attempt in range(2):          # a style that claims evidence the contributions lack is asked for again once
            f = cache / (hashlib.sha256((STYLE_PROMPT + user).encode()).hexdigest()[:16] + ".json")
            if fresh or not f.exists():
                f.write_text(json.dumps(llm([{"role": "system", "content": STYLE_PROMPT}, {"role": "user", "content": user}]),
                                        ensure_ascii=False, indent=1))
            prof = json.loads(f.read_text()).get("delegates", [])
            bad = sorted({w for p in prof for w in _claimed(p.get("how", ""), own_text)})
            if not bad:
                break
            user += (f"\nYour previous answer claimed {', '.join(bad)}; the contributions above report none of that. "
                     "Describe only evidence they use.")
        prof = [p if not _claimed(p.get("how", ""), own_text) else {**p, "how": ""} for p in prof]   # still claimed: no style text
        for i in range(k):
            p = prof[i] if i < len(prof) else {}
            delegates.append({"name": f"{c} delegate {i + 1}", "company": c, "class": companies[c]["class"],
                              "lead": i == 0, "seniority": roles[i][0], "style": roles[i][1],
                              "how": re.sub(r"\s+", " ", p.get("how", "")).strip()[:500],
                              "expertise": companies[c]["expertise"], "positions": positions_text(m, c)})
    actors = {"meeting": m["meeting"], "agenda_item": ai, "params": w["params"], "companies": companies,
              "delegates": delegates}
    actors["audit"] = audit(actors, m)
    return actors


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("issue_map"); ap.add_argument("--out", default=str(ROOT / "backtest" / "actors"))
    ap.add_argument("--fresh", action="store_true")
    a = ap.parse_args()
    m = json.loads(pathlib.Path(a.issue_map).read_text())
    out_dir = pathlib.Path(a.out) / re.sub(r"[^\w.-]", "_", m["meeting"])
    actors = build(m, out_dir, fresh=a.fresh)
    path = out_dir / f"{m['agenda_item']}.json"
    path.write_text(json.dumps(actors, ensure_ascii=False, indent=1) + "\n")
    sp = [c for c, v in actors["companies"].items() if v["speaks"]]
    print(f"{len(actors['companies'])} companies ({len(sp)} speak, {len(actors['companies']) - len(sp)} supporters), "
          f"{len(actors['delegates'])} delegates; audit: {len(actors['audit'])} problems -> {path}")
    for p in actors["audit"]:
        print("  ", p)


if __name__ == "__main__":
    main()
