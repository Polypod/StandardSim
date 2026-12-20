"""Produces backtest/persona2-comparison.md (python backtest/compare_personas.py > ...): persona2 vs the earlier engine runs on the 11 engine cases: truth-level, option-level, added value, invented evidence."""
import json, glob, pathlib, re, sys
import numpy as np
sys.path.insert(0, ".")
from backend.app.backtest import score as S, decision as D

P = pathlib.Path("backtest/predictions")
def old_of(new):
    ai = new.name.split(".persona2")[0]
    for n in (f"{ai}.gate.json", f"{ai}.engine2.gate.json"):
        if (new.parent / n).exists(): return new.parent / n
NEW = sorted(P.glob("RAN2_13*/*.persona2.json")); PAIRS = [(old_of(n), n) for n in NEW]
no_judge = lambda *a: (_ for _ in ()).throw(SystemExit("uncached verdict"))
def sc(f, kinds=None):
    try: return S.score(f, kinds=kinds)
    except SystemExit: return S.score(f, kinds=kinds)          # judge allowed for new texts (local lane)
f2 = lambda x: "-" if x is None else f"{x:.2f}"

print("## Truth level (per case; F1 / Brier)\n\n| case | old F1 | new F1 | old Brier | new Brier | decision old F1 | decision new F1 |\n|---|---|---|---|---|---|---|")
agg = {k: [] for k in ("of", "nf", "ob", "nb", "odf", "ndf")}
for o, n in PAIRS:
    a, b, ad, bd = sc(o), sc(n), sc(o, ["decision"]), sc(n, ["decision"])
    for k, v in zip(agg, (a["f1"], b["f1"], a["brier"], b["brier"], ad["f1"], bd["f1"])): agg[k].append(v)
    print(f"| {n.parent.name} {n.name.split('.persona2')[0]} | {f2(a['f1'])} | {f2(b['f1'])} | {f2(a['brier'])} | {f2(b['brier'])} | {f2(ad['f1'])} | {f2(bd['f1'])} |")
m = lambda xs: np.mean([x for x in xs if x is not None])
print(f"| **mean** | {m(agg['of']):.2f} | {m(agg['nf']):.2f} | {m(agg['ob']):.3f} | {m(agg['nb']):.3f} | {m(agg['odf']):.2f} | {m(agg['ndf']):.2f} |")

# option level: labels from the old file (same option ids; decision kinds), p from each run, features from the new actors
rows = []
for o, n in PAIRS:
    y = D.labels(o, ["decision"])
    po = {x["option"]: x["p"] for x in json.loads(o.read_text())["predictions"]}
    pn = {x["option"]: x["p"] for x in json.loads(n.read_text())["predictions"]}
    c = D._case(n); F = D.features(c["m"], c["actors"])
    for opt, lab in y.items():
        f = F[opt]; rows.append((n.parent.name, lab, po.get(opt, 0), pn.get(opt, 0), f[0], f[8]))
mt = np.array([r[0] for r in rows]); y = np.array([r[1] for r in rows]); po, pn, sup, stk = (np.array([r[i] for r in rows], float) for i in (2, 3, 4, 5))
print(f"\n## Option level (decision labels, {len(y)} options, {y.sum()} agreed, base rate {y.mean():.3f})\n")
print("| p | AUC | Brier |\n|---|---|---|")
print(f"| base rate | 0.50 | {((y.mean() - y) ** 2).mean():.4f} |")
for name, p in (("engine old", po), ("engine persona2", pn)):
    print(f"| {name} | {D.auc(y, p):.3f} | {((p - y) ** 2).mean():.4f} |")
def lomo(cols):
    X = np.column_stack(cols); out = np.zeros(len(y))
    for meet in sorted(set(mt)):
        tr, te = mt != meet, mt == meet
        out[te] = D.predict(D.logistic(X[tr], y[tr]), X[te])
    return out
for name, cols in (("support+stake (LOMO)", [sup, stk]), ("+ engine old (LOMO)", [sup, stk, po]), ("+ engine persona2 (LOMO)", [sup, stk, pn])):
    p = lomo(cols); print(f"| {name} | {D.auc(y, p):.3f} | {((p - y) ** 2).mean():.4f} |")

pat = re.compile(r"field[- ]trial|prototyp|deployment experience|commercial deploy", re.I)
cnt = lambda lab: sum(len(pat.findall(e["act"].get("text", ""))) for f in glob.glob(f"backtest/runs/*/*/{lab}/run*/*.json")
                      for e in json.load(open(f)).get("events", []) if e.get("type") == "act")
acts = lambda lab: sum(1 for f in glob.glob(f"backtest/runs/*/*/{lab}/run*/*.json") for e in json.load(open(f)).get("events", []) if e.get("type") == "act")
print("\n## Invented-evidence words in thread acts\n\n| runs | acts | mentions |\n|---|---|---|")
for lab in ("gate", "engine2", "persona2"): print(f"| {lab} | {acts(lab)} | {cnt(lab)} |")
