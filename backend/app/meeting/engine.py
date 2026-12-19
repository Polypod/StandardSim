"""Meeting engine: one agenda item, one meeting, n runs (plan phase 4).

  python -m backend.app.meeting.engine <issue_map.json> <actors.json> [--runs 5] [--label NAME] [--config cfg.json]
      [--replay RUNS_LABEL]   (no model calls: predictions from the recorded runs of RUNS_LABEL, current issue map)

Per issue a thread: the feature lead (FL) opens it (options, tally), k rounds of delegate turns (one model call each,
a schema-checked act), one judge call per round (argument strength, does a rebuttal hold), code updates (ledger,
merit, social state), offline exchanges between rounds, FL summary, bandwagon, then positions (by code, from the
state) and the chair rule. When the chair's candidate is blocked only by sustained objections, the FL drafts the
narrowest common ground (one model call: what is agreed, what stays FFS, which objections the FFS part answers); code
accepts it when it answers every objector, and the result is "agreed_ffs". Issues where fewer than `min_debaters`
companies hold a position are decided by the chair rule without a thread.

Trend channel (effect "trend", off by default): heavy-weight companies and operators publicly back their preferred
option per issue (market pros everyone hears, as background; positions are the only source, no public requirement
documents are ingested).

Carry-forward: options earlier meetings' agreements settled or excluded (issue map "prior") are not decided again: an
issue with nothing left is "settled" (no thread, outside the time budget), otherwise the thread covers the open options
and the FL opening names the earlier agreements.

Time budget: per run the chair treats only the top `issue_share` of issues by stake (summed weight of the companies
holding a position, with per-run noise); the rest are "not discussed" (no thread, no agreement). Run diversity: per
run the thresholds in `jitter` vary uniformly around their defaults, and the speaker order is noisy.

All state changes go through IssueSim.apply(event); a run records its events per issue (on disk after every turn:
an interrupted run resumes at the first unfinished issue). `ablate` replays the recorded events with effects switched
off (same acts and ratings, different code layer): the table measures the code effects; in a real ablated run the
delegates would also see a different state and might speak differently.

Outputs under backtest/runs/<meeting>/<ai>/<label>/: run<n>/<issue>.json (events, outcome), predictions in the backtest
format (p = share of runs in which an option was agreed), ablation.md.
"""
import argparse
import copy
import hashlib
import json
import math
import pathlib
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional

from . import merit as M
from .actors import persona_text
from .issue_map import open_issue

ROOT = pathlib.Path(__file__).resolve().parents[3]
EFFECTS = ("info_spread", "persuasion", "anchoring", "coalitions", "bandwagon", "compromise", "trend")
CONFIG = {
    "rounds": 2, "speakers_per_round": 6, "thread_tail": 6, "ledger_view": 20, "min_debaters": 2,
    "concurrency": 8, "temperature": 0.7,
    # Defaults from the phase-4 gate (ablation pooled over RAN2#136 + #135bis, 6 cases, 48 statements): info_spread
    # off (F1 0.33 vs 0.30 with it on: all delegates read the whole thread), coalitions and bandwagon off (no effect).
    "effects": {"info_spread": False, "persuasion": True, "anchoring": True, "coalitions": False, "bandwagon": False,
                "compromise": True, "trend": False},
    "persuasion_rate": 0.5, "merit_scale": 1.5, "anchor_rate": 0.3, "anchor_floor": -0.3,
    "conviction_step": 0.05, "camp_bonus": 0.3, "harden_step": 0.02,
    "offline_pairs": 3, "ally_pair_share": 0.6,
    "bandwagon_share": 0.6, "bandwagon_conviction": 0.5, "bandwagon_step": 0.3,
    "support_level": 0.3, "object_level": -0.4, "sustained_conviction": 0.6, "block_weight": 0.6,
    "chair_merit_share": 0.5, "min_support_share": 0.4, "min_supporters": 3,
    "issue_share": 0.7, "rank_noise": 0.3, "speaker_noise": 1.0,
    "jitter": {"support_level": 0.1, "min_support_share": 0.05},
    "criteria": M.CRITERIA, "tilt": M.TILT, "status": M.STATUS,
}
ACTS = ("raise_pro", "raise_con", "rebut", "concede", "support", "object", "conditional", "propose_compromise", "comment")
STRENGTH = {"assertion": 0.3, "reasoned": 0.6, "evidence": 1.0}

TURN_RULES = """You take part in a 3GPP online discussion thread on ONE issue. Reply with exactly one act as JSON.
Acts: "raise_pro"/"raise_con" (a pro or con of an option: option, criterion technical|market|complexity, claim,
evidence; to bring up a listed ledger entry instead give its id as "entry"), "rebut" (entry: a ledger id, evidence:
why it does not hold), "concede" (entry: a ledger id you accept although it hurts your option), "support" / "object"
(option; "sustained": true only if your company cannot accept it), "conditional" (option, condition),
"propose_compromise" (compromise: {"label": "...", "removes": [ledger ids of cons it answers]}), "comment".
Stay in character and argue your company's positions; be concrete. Use only arguments, results and numbers that are
in the ledger or in your company's contributions: never invent figures, trials, deployments or quotes. "comment" is for
procedural remarks only: an argument is raise_pro / raise_con / rebut / concede (rebut and concede need a ledger id).
"text" is what you say in the thread (max 80 words). Answer JSON: {"act": "...", "option": "", "criterion": "", "claim": "", "evidence": "", "entry": "",
"sustained": false, "condition": "", "compromise": null, "text": "..."}"""

JUDGE_PROMPT = """You judge arguments in a 3GPP discussion thread, neutrally.
For each numbered ARGUMENT rate its strength: "assertion" (claim only), "reasoned" (a mechanism or analysis), or
"evidence" (simulation results, data, a specification fact). For each numbered REBUTTAL decide whether it holds against
the entry it targets (true/false).
Answer JSON: {"arguments": [{"n": 1, "strength": "reasoned"}], "rebuttals": [{"n": 2, "holds": true}]}"""


FL_COMPROMISE_PROMPT = """You are the feature lead (FL) of a 3GPP discussion. The chair's candidate below has broad support
but is blocked by sustained objections. Draft the narrowest agreement the objectors can accept, as 3GPP chairs do:
keep what is broadly supported (a baseline, a scope limited to the uncontested case, or a study), and leave the
contested part for further study (FFS). Name the objections (ledger ids) that the FFS part answers; only list an id when
the FFS part really defers what that entry objects to.
Answer JSON: {"label": "the agreement text", "ffs": "what stays FFS", "removes": ["L3"]}"""


def _llm(messages, temperature=0.7, max_tokens=2048) -> dict:
    from ..utils.llm_client import LLMClient
    return LLMClient().chat_json_with_retry(messages, temperature=temperature, max_tokens=max_tokens)


class IssueSim:
    """Ledger, social state and outcome of one issue; every change goes through apply(event)."""

    def __init__(self, m: dict, actors: dict, issue: dict, cfg: dict):
        self.cfg, self.iss, self.actors = cfg, issue, actors
        self.opts = [o["id"] for o in issue["options"]]
        self.comp = actors["companies"]
        self.stake = [c for c, v in self.comp.items() if v["state"][issue["id"]]["position"]]
        self.state = {c: {"stance": {o: x for o, x in v["state"][issue["id"]]["stance"].items() if o in self.opts},
                          "conviction": v["state"][issue["id"]]["conviction"]} for c, v in self.comp.items()}
        self.anchor = {c: dict(s["stance"]) for c, s in self.state.items()}
        self.ledger: List[dict] = []
        for e in m["ledger"]:
            if e["issue"] == issue["id"]:
                self.ledger.append({"id": f"L{len(self.ledger) + 1}", "option": e["option"], "criterion": e["criterion"],
                                    "polarity": e["polarity"], "claim": e["claim"], "companies": list(e["companies"]),
                                    "source": e["tdoc"], "status": "raised", "strength": 0.6,
                                    "heard": set(e["companies"])})
        if cfg["effects"].get("trend"):
            self.ledger += self._trend_posts(issue)
        self.declared: Dict[str, dict] = {}       # company -> last support/object/conditional act
        self.compromises: List[dict] = []
        self.thread: List[dict] = []
        self.outcome: Optional[dict] = None
        self.fl_text = ""
        pr = m.get("prior") or {}
        ids = {a for kind in ("settled", "excluded") for o, x in pr.get(kind, {}).items()
               if o.split(".")[0] == issue["id"] for a in x}
        self.earlier = [a["text"] for a in pr.get("agreements", []) if a["id"] in ids]

    def _trend_posts(self, issue: dict) -> List[dict]:
        """Trend channel (plan phase 5): every heavy-weight company (weight >= block_weight) and every operator with a
        position on the issue publicly backs the option its company interest prefers: a market pro everyone hears,
        rated as an assertion. Own ids (T1..) so ledger ids in recorded events stay valid."""
        lab = {o["id"]: o["label"] for o in issue["options"]}
        posts = []
        for c in sorted(self.stake, key=lambda c: -self.comp[c]["weight"]):
            v = self.comp[c]
            st = self.anchor[c]
            best = max(st, key=st.get) if st else None
            if (v["weight"] >= self.cfg["block_weight"] or v["class"] == "operator") and best and st[best] > self.cfg["support_level"]:
                posts.append({"id": f"T{len(posts) + 1}", "option": best, "criterion": "market", "polarity": "pro",
                              "claim": f"{c} ({v['class']}) publicly backs: {lab[best]}", "companies": [c],
                              "source": "trend", "status": "raised", "strength": STRENGTH["assertion"],
                              "heard": set(self.comp)})
        return posts

    # --- views -------------------------------------------------------------------------------------------------
    def entry(self, eid):
        return next((e for e in self.ledger if e["id"] == eid), None)

    def heard(self, c):
        if not self.cfg["effects"]["info_spread"]:
            return self.ledger
        return [e for e in self.ledger if c in e["heard"]]

    def preferred(self, c):
        st = self.state[c]["stance"]
        best = max(st, key=st.get)
        return best if st[best] > self.cfg["support_level"] else None

    def support_shares(self) -> Dict[str, float]:
        w = {c: self.comp[c]["weight"] for c in self.comp}
        tot = sum(w[c] for c in self.stake) or 1.0
        out = {o: 0.0 for o in self.opts}
        for c in self.stake:
            p = self.preferred(c)
            if p:
                out[p] += w[c] / tot
        return out

    def neutral_merit(self) -> Dict[str, float]:
        return M.merit(self.ledger, self.opts, M.weights_for(criteria=self.cfg["criteria"], tilt={}), self.cfg["status"])

    # --- events ------------------------------------------------------------------------------------------------
    def apply(self, ev: dict):
        getattr(self, "_" + ev["type"])(ev)

    def _act(self, ev):
        a, c = ev["act"], ev["company"]
        self.thread.append({"speaker": ev["speaker"], "act": a["act"], "text": a.get("text", "")})
        everyone = set(self.comp)
        if a["act"] in ("raise_pro", "raise_con"):
            if a.get("entry") and self.entry(a["entry"]):
                self.entry(a["entry"])["heard"] |= everyone          # bringing up a Tdoc's argument spreads it
            else:
                self.ledger.append({"id": f"L{len(self.ledger) + 1}", "option": a["option"], "criterion": a["criterion"],
                                    "polarity": "pro" if a["act"] == "raise_pro" else "con", "claim": a.get("claim", ""),
                                    "companies": [c], "source": ev["speaker"], "status": "raised", "strength": 0.6,
                                    "heard": set(everyone), "n": ev["n"]})
        elif a["act"] in ("rebut", "concede") and self.entry(a.get("entry")):
            e = self.entry(a["entry"])
            e["heard"] |= everyone
            if a["act"] == "concede":
                e["status"] = "conceded"
        elif a["act"] in ("support", "object", "conditional"):
            self.declared[c] = a
        elif a["act"] == "propose_compromise" and a.get("compromise"):
            self.compromises.append({"by": c, "option": None, "label": a["compromise"].get("label", ""),
                                     "removes": [r for r in a["compromise"].get("removes", []) if self.entry(r)]})

    def _fl_compromise(self, ev):
        self.compromises.append({"by": "FL", "option": ev["option"], "label": ev["label"], "ffs": ev.get("ffs", ""),
                                 "removes": [r for r in ev["removes"] if self.entry(r)]})

    def _not_discussed(self, ev):
        self.outcome = {"decisions": [], "not_discussed": True}

    def _settled(self, ev):
        self.outcome = {"decisions": [], "settled": True}

    def _judge(self, ev):
        for n, strength in ev.get("strength", {}).items():
            e = next((e for e in self.ledger if e.get("n") == int(n)), None)
            if e:
                e["strength"] = STRENGTH.get(strength, 0.6)
        for eid, holds in ev.get("rebuttals", {}).items():
            e = self.entry(eid)
            if e and holds and e["status"] != "conceded":
                e["status"] = "rebutted"

    def _offline(self, ev):
        if not self.cfg["effects"]["info_spread"]:
            return
        for a, b in ev["pairs"]:                        # each shares the entry the other has not heard (own side first)
            for x, y in ((a, b), (b, a)):
                new = [e for e in self.ledger if x in e["heard"] and y not in e["heard"]]
                new.sort(key=lambda e: (self.preferred(x) != e["option"], -e["strength"]))
                if new:
                    new[0]["heard"].add(y)

    def _round_end(self, ev):
        cfg, fx = self.cfg, self.cfg["effects"]
        camps = {c: self.preferred(c) for c in self.comp}
        shares = self.support_shares()
        contested = sum(1 for s in shares.values() if s >= 0.3) >= 2
        for c in self.comp:
            st, conv = self.state[c]["stance"], self.state[c]["conviction"]
            w = M.weights_for(self.comp[c]["class"], self.comp[c]["expertise"], cfg["criteria"], cfg["tilt"])
            allies = set(self.comp[c]["allies"])

            def src(e):
                if not fx["coalitions"]:
                    return 1.0
                same = any(x in allies or (camps.get(x) and camps.get(x) == camps[c]) for x in e["companies"])
                other = any(camps.get(x) and camps[c] and camps.get(x) != camps[c] for x in e["companies"])
                return 1 + cfg["camp_bonus"] if same else (1 - cfg["camp_bonus"] if other else 1.0)
            ev_ = {o: math.tanh(v / cfg["merit_scale"]) for o, v in M.merit(self.heard(c), self.opts, w, cfg["status"], src).items()}
            if fx["persuasion"]:
                for o in st:
                    st[o] += cfg["persuasion_rate"] * (1 - conv) * (ev_[o] - st[o])
                pref = max(st, key=st.get)
                conv += cfg["conviction_step"] * (1 if ev_[pref] >= max(ev_.values()) else -1)
            if fx["anchoring"]:
                for o in st:
                    st[o] += cfg["anchor_rate"] * (self.anchor[c][o] - st[o])
                    if self.anchor[c][o] <= cfg["anchor_floor"]:
                        st[o] = min(st[o], 0.1)          # never crosses to support against a core company interest
            if fx["coalitions"] and contested and camps[c]:
                conv += cfg["harden_step"]
            for o in st:
                st[o] = max(-1.0, min(1.0, st[o]))
            self.state[c]["conviction"] = max(0.05, min(0.95, conv))

    def _summary(self, ev):
        """FL summary (way forward) followed by the bandwagon effect."""
        shares = self.support_shares()
        top = max(shares, key=shares.get)
        if not self.cfg["effects"]["bandwagon"] or shares[top] < self.cfg["bandwagon_share"]:
            return
        if any(self.comp[c]["weight"] >= self.cfg["block_weight"] and self.state[c]["stance"][top] <= self.cfg["object_level"]
               for c in self.stake):
            return                                       # a heavy-weight objector damps the herd
        for c, s in self.state.items():
            if s["conviction"] < self.cfg["bandwagon_conviction"] and self.anchor[c][top] > self.cfg["anchor_floor"]:
                s["stance"][top] += self.cfg["bandwagon_step"] * (1 - s["conviction"]) * (1 - s["stance"][top])

    def support_of(self, o: str) -> float:
        """Weighted share of the stake backing option o: on an exclusive issue the companies preferring it, on a
        non-exclusive one every company whose stance on it is above the support level."""
        if self.iss.get("exclusive", True):
            return self.support_shares()[o]
        tot = sum(self.comp[c]["weight"] for c in self.stake) or 1.0
        return sum(self.comp[c]["weight"] for c in self.stake if self.state[c]["stance"][o] > self.cfg["support_level"]) / tot

    def objectors(self, o: str) -> List[str]:
        """Companies above the weight threshold that sustain an objection to o: a convinced stance against it, on an
        exclusive issue also a convinced preference for an alternative (it excludes o), or a declared sustained
        objection."""
        cfg, excl = self.cfg, self.iss.get("exclusive", True)
        out = []
        for c in self.stake:
            if self.comp[c]["weight"] < cfg["block_weight"]:
                continue
            st, conv = self.state[c]["stance"], self.state[c]["conviction"]
            pref = self.preferred(c)
            against = st[o] <= cfg["object_level"] or (excl and pref not in (None, o) and st[o] <= 0)
            declared = self.declared.get(c, {})
            if (against and conv >= cfg["sustained_conviction"]) or \
                    (declared.get("act") == "object" and declared.get("sustained") and declared.get("option") == o):
                out.append(c)
        return out

    def _decide(self, o: str) -> dict:
        objectors = self.objectors(o)
        support = self.support_of(o)
        backers = sum(1 for c in self.stake if self.state[c]["stance"][o] > self.cfg["support_level"])
        blocked_by = None
        if support < self.cfg["min_support_share"] or backers < self.cfg["min_supporters"]:
            result, blocked_by = "ffs", "support"
        elif not objectors:
            result = "agreed"
        elif self.cfg["effects"]["compromise"] and self._answered(objectors, o):
            result = "agreed_ffs"
        else:
            result, blocked_by = "ffs", "objection"
        return {"option": o, "result": result, "support": round(support, 3), "backers": backers, "objectors": objectors,
                "blocked_by": blocked_by}

    def decisions(self) -> List[dict]:
        ms = M.shares(self.neutral_merit())
        if self.iss.get("exclusive", True):
            ss = self.support_shares()
            blend = {o: self.cfg["chair_merit_share"] * ms[o] + (1 - self.cfg["chair_merit_share"]) * ss[o] for o in self.opts}
            out = [self._decide(max(blend, key=blend.get))]
        else:
            out = [self._decide(o) for o in self.opts]
        for d in out:
            d["merit_share"] = round(ms[d["option"]], 3)
        return out

    def _chair(self, ev):
        """Exclusive issue: the candidate is the best blend of merit share and support share, agreed with enough
        support and no sustained objection above the weight threshold; a compromise answering every objection gives
        "agreed_ffs"; else FFS. Non-exclusive issue: every option is decided this way on its own."""
        self.outcome = {"decisions": self.decisions()}

    def _answered(self, objectors, option) -> bool:
        """A compromise (for this option, or a delegate's for any) answers the objections when, for every objector, it
        defers an objection that objector raised (a con of the option, or a pro of its alternative), or a con of the
        option on a criterion of a con the objector has heard."""
        for comp in self.compromises:
            if comp["option"] not in (None, option):
                continue
            removed = [e for e in (self.entry(r) for r in comp["removes"]) if e and self.objection(e, option)]
            crit = {e["criterion"] for e in removed if e["option"] == option}
            if removed and all(any(o in e["companies"] for e in removed) or
                               any(e["polarity"] == "con" and e["option"] == option and e["criterion"] in crit
                                   for e in self.heard(o))
                               for o in objectors):
                return True
        return False

    @staticmethod
    def objection(e: dict, option: str) -> bool:
        """A ledger entry that argues against option: a con of it, or a pro of an alternative."""
        return (e["option"] == option) == (e["polarity"] == "con")


# --- live run ------------------------------------------------------------------------------------------------------
def _validate(a: dict, sim: IssueSim) -> dict:
    """Schema check; anything invalid becomes a comment (its text kept)."""
    if not isinstance(a, dict) or a.get("act") not in ACTS:
        return {"act": "comment", "text": str((a or {}).get("text", ""))[:600] if isinstance(a, dict) else ""}
    a = {k: a.get(k) for k in ("act", "option", "criterion", "claim", "evidence", "entry", "sustained", "condition",
                               "compromise", "text")}
    a["text"] = str(a.get("text") or "")[:600]
    act = a["act"]
    ok = True
    if act in ("raise_pro", "raise_con"):
        ok = bool(a.get("entry") and sim.entry(a["entry"])) or (a.get("option") in sim.opts and a.get("criterion") in M.CRITERIA)
    elif act in ("rebut", "concede"):
        ok = bool(sim.entry(a.get("entry")))
    elif act in ("support", "object", "conditional"):
        ok = a.get("option") in sim.opts
    elif act == "propose_compromise":
        ok = isinstance(a.get("compromise"), dict) and bool(a["compromise"].get("label"))
    return a if ok else {"act": "comment", "text": a["text"]}


def _turn_messages(sim: IssueSim, d: dict, m: dict) -> list:
    cfg, c = sim.cfg, d["company"]
    lab = {o["id"]: o["label"] for o in sim.iss["options"]}
    st = sim.state[c]
    view = sorted(sim.heard(c), key=lambda e: (c not in e["companies"], e["status"] != "raised", -e["strength"]))[:cfg["ledger_view"]]
    ledger = "\n".join(f"{e['id']} [{e['option']} {e['polarity']} {e['criterion']}, {e['status']}, {', '.join(e['companies'])}] {e['claim']}"
                       for e in view) or "(none heard yet)"
    thread = "\n".join(f"{t['speaker']} ({t['act']}): {t['text']}" for t in sim.thread[-cfg["thread_tail"]:]) or "(no replies yet)"
    user = (f"ISSUE {sim.iss['id']} {sim.iss['title']}: {sim.iss['question']}\nOPTIONS:\n" +
            "\n".join(f"{o} {lab[o]}" for o in sim.opts) +
            f"\n\nYOUR COMPANY'S CURRENT STANCE (-1 oppose .. 1 support): " +
            ", ".join(f"{o} {st['stance'][o]:+.1f}" for o in sim.opts) + f"; conviction {st['conviction']:.1f}\n\n"
            f"FEATURE LEAD: {sim.fl_text}\n\nLEDGER (pros/cons you know):\n{ledger}\n\nTHREAD (latest):\n{thread}")
    return [{"role": "system", "content": persona_text(d, m) + "\n\n" + TURN_RULES}, {"role": "user", "content": user}]


def _fl_text(sim: IssueSim, opening: bool) -> str:
    lab = {o["id"]: o["label"] for o in sim.iss["options"]}
    ss, ms = sim.support_shares(), M.shares(sim.neutral_merit())
    head = "Please discuss the options below and give pros/cons." if opening else "Summary so far (way forward):"
    earlier = (" Earlier meetings agreed (not reopened): " + " | ".join(sim.earlier)) if opening and sim.earlier else ""
    return head + " " + "; ".join(f"{o} {lab[o]}: support {ss[o]:.0%}, merit {ms[o]:.0%}" for o in sim.opts) + earlier


def _judge(sim: IssueSim, acts: List[dict], llm: Callable) -> dict:
    args = [a for a in acts if a["act"]["act"] in ("raise_pro", "raise_con") and not a["act"].get("entry")]
    rebs = [a for a in acts if a["act"]["act"] == "rebut"]
    if not args and not rebs:
        return {"type": "judge", "strength": {}, "rebuttals": {}}
    lines, idx = [], {}
    for i, a in enumerate(args + rebs, 1):
        if a["act"]["act"] == "rebut":
            e = sim.entry(a["act"]["entry"])
            lines.append(f"REBUTTAL {i} against [{e['claim']}]: {a['act'].get('evidence') or a['act']['text']}")
        else:
            lines.append(f"ARGUMENT {i} ({a['act']['act'][6:]} of {a['act']['option']}, {a['act']['criterion']}): "
                         f"{a['act'].get('claim')} Evidence: {a['act'].get('evidence') or a['act']['text']}")
        idx[i] = a
    out = llm([{"role": "system", "content": JUDGE_PROMPT}, {"role": "user", "content": "\n".join(lines)}], temperature=0.0)
    def rows(key):  # model output: keep well-formed rows only (seen: "arguments" as a list of strings)
        got = out.get(key) if isinstance(out, dict) else None
        return [r for r in got if isinstance(r, dict) and isinstance(r.get("n"), int) and r["n"] in idx] \
            if isinstance(got, list) else []
    strength = {str(idx[r["n"]]["n"]): r["strength"] for r in rows("arguments") if isinstance(r.get("strength"), str)}
    rebuttals = {idx[r["n"]]["act"]["entry"]: r.get("holds") is True for r in rows("rebuttals")
                 if idx[r["n"]]["act"]["act"] == "rebut"}
    return {"type": "judge", "strength": strength, "rebuttals": rebuttals}


def _fl_compromise(sim: IssueSim, d: dict, llm: Callable) -> Optional[dict]:
    """The FL drafts common ground for a candidate blocked by objections; None when there is nothing to defer."""
    o = d["option"]
    lab = {x["id"]: x["label"] for x in sim.iss["options"]}
    obj = set(d["objectors"])
    rel = [e for e in sim.ledger if sim.objection(e, o) and (e["option"] == o or obj & set(e["companies"]))]
    rel.sort(key=lambda e: (not obj & set(e["companies"]), e["status"] == "rebutted", -e["strength"]))
    if not rel:
        return None
    user = (f"ISSUE {sim.iss['title']}: {sim.iss['question']}\nCANDIDATE {o}: {lab[o]} (support {d['support']:.0%})\n"
            f"OBJECTORS: {', '.join(sorted(obj))}\nOBJECTIONS AND ALTERNATIVES (ledger):\n" +
            "\n".join(f"{e['id']} [{e['option']} {e['polarity']} {e['criterion']}, {e['status']}, {', '.join(e['companies'])}] "
                      f"{e['claim']}" for e in rel[:15]))
    out = llm([{"role": "system", "content": FL_COMPROMISE_PROMPT}, {"role": "user", "content": user}], temperature=0.3)
    if not isinstance(out, dict) or not out.get("label"):
        return None
    ids = {e["id"] for e in rel}
    return {"type": "fl_compromise", "option": o, "label": str(out["label"])[:400], "ffs": str(out.get("ffs") or "")[:400],
            "removes": [r for r in out.get("removes") or [] if r in ids]}


def seed_cfg(cfg: dict, seed: int) -> dict:
    """The run's config: thresholds in cfg["jitter"] drawn uniformly around their defaults (same for every issue)."""
    rng, c = random.Random(f"cfg:{seed}"), copy.deepcopy(cfg)
    for k, d in sorted(cfg["jitter"].items()):
        c[k] = cfg[k] + rng.uniform(-d, d)
    return c


def agenda(m: dict, actors: dict, cfg: dict, seed: int) -> set:
    """Issues the chair treats in this run: top issue_share of the open (not settled) issues by stake, rank noise."""
    rng = random.Random(f"agenda:{seed}")
    open_ = [i for i in m["issues"] if open_issue(m, i)]
    stake = {i["id"]: sum(v["weight"] for v in actors["companies"].values() if v["state"][i["id"]]["position"])
             for i in open_}
    ranked = sorted(open_, key=lambda i: -stake[i["id"]] * (1 + cfg["rank_noise"] * (rng.random() - 0.5)))
    return {i["id"] for i in ranked[:max(1, round(cfg["issue_share"] * len(ranked)))]}


def run_issue(m: dict, actors: dict, issue: dict, cfg: dict, seed: int, llm: Callable, path: pathlib.Path,
              treated: bool = True) -> dict:
    """One thread; events written after every turn; a finished file is reused (resume). cfg is the run's (seed_cfg)."""
    if path.exists():
        done = json.loads(path.read_text())
        if done.get("outcome"):
            return done
    rng = random.Random(f"{seed}:{issue['id']}")
    left = open_issue(m, issue)
    sim = IssueSim(m, actors, left or issue, cfg)
    events: List[dict] = []

    def emit(ev):
        events.append(ev)
        sim.apply(ev)
        path.write_text(json.dumps({"issue": issue["id"], "seed": seed, "events": events, "outcome": sim.outcome},
                                   ensure_ascii=False, default=list))
    if left is None:
        emit({"type": "settled"})
        return {"issue": issue["id"], "seed": seed, "events": events, "outcome": sim.outcome}
    if not treated:
        emit({"type": "not_discussed"})
        return {"issue": issue["id"], "seed": seed, "events": events, "outcome": sim.outcome}
    debaters = [d for d in actors["delegates"] if d["company"] in sim.stake]
    if len({d["company"] for d in debaters}) >= cfg["min_debaters"]:
        n = 0
        for r in range(cfg["rounds"]):
            sim.fl_text = _fl_text(sim, opening=(r == 0))
            ranked = sorted(debaters, key=lambda d: -(actors["companies"][d["company"]]["weight"] *
                                                      sim.state[d["company"]]["conviction"] + rng.random() * cfg["speaker_noise"]))
            round_acts = []
            for d in ranked[:cfg["speakers_per_round"]]:
                n += 1
                raw = llm(_turn_messages(sim, d, m), temperature=cfg["temperature"])
                ev = {"type": "act", "n": n, "speaker": d["name"], "company": d["company"], "act": _validate(raw, sim)}
                emit(ev)
                round_acts.append(ev)
            emit(_judge(sim, round_acts, llm))
            emit({"type": "round_end", "round": r})
            names = list(actors["companies"])
            pairs = []
            for _ in range(cfg["offline_pairs"]):
                a = rng.choice(sim.stake)
                al = [x for x in actors["companies"][a]["allies"] if x in actors["companies"]]
                b = rng.choice(al) if al and rng.random() < cfg["ally_pair_share"] else rng.choice(names)
                if a != b:
                    pairs.append([a, b])
            emit({"type": "offline", "pairs": pairs})
        emit({"type": "summary"})
    if cfg["effects"]["compromise"]:
        for d in sim.decisions():
            if d["blocked_by"] == "objection":
                ev = _fl_compromise(sim, d, llm)
                if ev:
                    emit(ev)
    emit({"type": "chair"})
    return {"issue": issue["id"], "seed": seed, "events": events, "outcome": sim.outcome}


def replay(m: dict, actors: dict, issue: dict, cfg: dict, events: List[dict]) -> dict:
    """Outcome of recorded events; an issue the (current) issue map settles is settled whatever was recorded."""
    left = open_issue(m, issue)
    if left is None:
        return {"decisions": [], "settled": True}
    sim = IssueSim(m, actors, left, cfg)
    for ev in events:
        sim.apply(ev)
    return sim.outcome


def predictions(m: dict, outcomes: List[Dict[str, dict]], method: str) -> dict:
    """Per issue and option: p = share of runs agreeing it (agreed, or agreed with the contested part FFS)."""
    preds = []
    n = len(outcomes)
    for iss in m["issues"]:
        for o in iss["options"]:
            hits = [d for r in outcomes if r.get(iss["id"]) for d in r[iss["id"]]["decisions"]
                    if d["option"] == o["id"] and d["result"] in ("agreed", "agreed_ffs")]
            preds.append({"id": f"e-{o['id']}", "text": M.statement(m, iss, o["id"]), "p": round(len(hits) / n, 3) if n else 0.0,
                          "status": "agreed", "issue": iss["id"], "option": o["id"]})
    return {"meeting": m["meeting"], "agenda_item": m["agenda_item"], "method": method, "predictions": preds}


def run(m: dict, actors: dict, out_dir: pathlib.Path, runs: int, cfg: dict, llm: Callable = _llm) -> List[Dict[str, dict]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "config.json").write_text(json.dumps(cfg, indent=1))
    tasks = [(s, iss) for s in range(runs) for iss in m["issues"]]
    for s in range(runs):
        (out_dir / f"run{s}").mkdir(exist_ok=True)
    cfgs = {s: seed_cfg(cfg, s) for s in range(runs)}
    treated = {s: agenda(m, actors, cfg, s) for s in range(runs)}
    with ThreadPoolExecutor(cfg["concurrency"]) as ex:
        results = list(ex.map(lambda t: run_issue(m, actors, t[1], cfgs[t[0]], t[0], llm,
                                                  out_dir / f"run{t[0]}" / f"{t[1]['id']}.json",
                                                  t[1]["id"] in treated[t[0]]), tasks))
    outcomes = [dict() for _ in range(runs)]
    for r in results:
        outcomes[r["seed"]][r["issue"]] = r["outcome"]
    return outcomes


def ablate(m: dict, actors: dict, out_dir: pathlib.Path, runs: int, cfg: dict) -> Dict[str, List[Dict[str, dict]]]:
    """Variants: the run's config, all effects on, none, each one switched from the config; replayed outcomes."""
    variants = {"default": {}, "all": {e: True for e in EFFECTS}, "none": {e: False for e in EFFECTS}} | {
        (f"no_{e}" if cfg["effects"][e] else f"with_{e}"): {e: not cfg["effects"][e]} for e in EFFECTS}
    out = {}
    for name, off in variants.items():
        c = copy.deepcopy(cfg)
        c["effects"].update(off)
        res = [dict() for _ in range(runs)]
        for s in range(runs):
            cs = seed_cfg(c, s)
            for iss in m["issues"]:
                rec = json.loads((out_dir / f"run{s}" / f"{iss['id']}.json").read_text())
                res[s][iss["id"]] = replay(m, actors, iss, cs, rec["events"])
        out[name] = res
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("issue_map"); ap.add_argument("actors"); ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--label", default="engine"); ap.add_argument("--config")
    ap.add_argument("--replay", metavar="RUNS_LABEL", help="no model calls: replay the recorded runs of RUNS_LABEL")
    a = ap.parse_args()
    m = json.loads(pathlib.Path(a.issue_map).read_text())
    actors = json.loads(pathlib.Path(a.actors).read_text())
    cfg = copy.deepcopy(CONFIG)
    if a.config:
        over = json.loads(pathlib.Path(a.config).read_text())
        cfg["effects"].update(over.pop("effects", {}))
        cfg["jitter"].update(over.pop("jitter", {}))
        cfg.update(over)
    slug = re.sub(r"[^\w.-]", "_", m["meeting"])
    out_dir = ROOT / "backtest" / "runs" / slug / m["agenda_item"] / (a.replay or a.label)
    t0 = time.time()
    outcomes = None if a.replay else run(m, actors, out_dir, a.runs, cfg)
    pred_dir = ROOT / "backtest" / "predictions" / slug
    pred_dir.mkdir(parents=True, exist_ok=True)
    for name, res in ablate(m, actors, out_dir, a.runs, cfg).items():
        method = a.label if name == "default" else f"{a.label}.{name}"
        (pred_dir / f"{m['agenda_item']}.{method}.json").write_text(
            json.dumps(predictions(m, res, method), ensure_ascii=False, indent=1) + "\n")
        outcomes = outcomes or res
    agreed = sum(d["result"] in ("agreed", "agreed_ffs") for r in outcomes for o in r.values() for d in o["decisions"])
    print(f"{a.runs} runs x {len(m['issues'])} issues in {time.time() - t0:.0f} s; {agreed} agreements over all runs; "
          f"predictions -> {pred_dir}/{m['agenda_item']}.{a.label}*.json")


if __name__ == "__main__":
    main()
