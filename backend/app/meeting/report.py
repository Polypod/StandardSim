"""Meeting simulation report (plan phase 6): Markdown from the read-out; tables by code, prose by one grounded model call
per issue.

  python -m backend.app.meeting.report <simulation dir>      -> <simulation dir>/meeting/report.md

The prose sees only the issue's read-out (options, likelihood rank, simulated outcome, backers, objectors, Tdoc
pros/cons, position moves with their arguments, FL compromises) and a few acts of one run; general knowledge must be
marked [background]. Answers cached per issue and input (meeting/<ai>/report.cache/), so a rebuild costs no call.
A fixed section states what the backtest allows to claim (from the likelihood model's own numbers).
"""
import argparse
import hashlib
import json
import pathlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Callable

from . import app_run as R
from .readout import run_threads

ISSUE_PROMPT = """You write one section of a report on a simulated 3GPP RAN2 meeting: ONE issue of an agenda item.
DATA (JSON) holds the issue's question and options; per option a likelihood rank among all options of the agenda item
(from weighted Tdoc support and how much the issue is discussed), how the simulated discussion runs ended for it, its
backers and heavy-weight objectors at the start, the strongest pros and cons from the Tdocs (with companies), position
moves during the simulated discussion (with the arguments raised in that round), compromises the feature lead drafted,
and some acts from one simulated thread.
Write 100-180 words of plain Markdown (no headings): the likely outcome and why (name companies and Tdocs from DATA),
the main point of contention, what the simulated discussion changed (say so plainly when it changed nothing), and what
stays open. Use only DATA; mark anything from general knowledge with [background]. Never present the likelihood as a
calibrated probability. No social-media or crowd language.
Answer JSON: {"text": "..."}"""

OUTCOMES = (("agreed", "agreed"), ("agreed_ffs", "agreed, details FFS"), ("ffs", "FFS"))


def _llm(messages) -> dict:
    from ..utils.llm_client import LLMClient
    return LLMClient().chat_json_with_retry(messages, temperature=0.3, max_tokens=2048)


def _issue_data(iss: dict, thread: dict) -> dict:
    keep = ("label", "rank", "simulated", "backers", "objectors", "pros", "cons")
    return {"question": iss["question"] or iss["title"], "exclusive": iss["exclusive"], "runs": iss["runs"],
            "options": [{k: o[k] for k in keep} for o in iss["options"]], "moves": iss["moves"][:12],
            "move_arguments": [a for mv in iss["trail"][:3] for a in mv["arguments"][:3]],
            "compromises": iss["compromises"][:3],
            "acts": [f"{a['speaker']} ({a['act']}): {a['text'][:220]}" for a in (thread or {}).get("acts", [])[:10]]}


def prose(sim_dir, ai: str, iss: dict, thread: dict, llm: Callable = _llm) -> str:
    data = json.dumps(_issue_data(iss, thread), ensure_ascii=False)
    cache = R.item_dir(sim_dir, ai) / "report.cache"
    cache.mkdir(exist_ok=True)
    f = cache / f"{iss['id']}.{hashlib.sha256((ISSUE_PROMPT + data).encode()).hexdigest()[:12]}.json"
    if not f.exists():
        got = llm([{"role": "system", "content": ISSUE_PROMPT}, {"role": "user", "content": "DATA:\n" + data}])
        text = got.get("text") if isinstance(got, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"{ai} {iss['id']}: no report text from the model")
        f.write_text(json.dumps({"text": text.strip()}, ensure_ascii=False))
    return json.loads(f.read_text())["text"]


def _sim_cell(o: dict) -> str:
    s = o["simulated"]
    if not s["runs"]:
        return "-"
    parts = [f"{s[k]}/{s['runs']} {name}" for k, name in OUTCOMES if s.get(k)]
    return ", ".join(parts) or f"0/{s['runs']} agreed"


def _score(x) -> str:
    """The likelihood as a score, not a percentage: it ranks, it is not a calibrated probability."""
    return "-" if x is None else f"{x:.2f}"


def item_markdown(sim_dir, ai: str, ro: dict, title: str, llm: Callable = _llm, workers: int = 4) -> str:
    threads = {t["issue"]: t for t in run_threads(sim_dir, ai, 0)["threads"]}
    with ThreadPoolExecutor(workers) as ex:
        texts = list(ex.map(lambda i: prose(sim_dir, ai, i, threads.get(i["id"]), llm), ro["issues"]))
    opts = sorted(((i, o) for i in ro["issues"] for o in i["options"]), key=lambda x: x[1]["rank"] or 1e9)
    out = [f"## {ai} {title}".rstrip(), "", "### Most likely outcomes", "",
           "| rank | issue | option | likelihood score | simulated runs | backers |", "|---|---|---|---|---|---|"]
    out += [f"| {o['rank']} | {i['id']} {i['title']} | {o['label']} | {_score(o['likelihood'])} | {_sim_cell(o)} | "
            f"{len(o['backers'])} |" for i, o in opts[:12]]
    out += ["", "### Open for the next meeting", ""]
    out += [f"- **{x['issue']} {x['title']}**: {x['why']}; leading option: {x['leading']}" for x in ro["open_agenda"]] or \
        ["- nothing: every discussed issue reached an agreement in most runs"]
    out += ["", "### Issues", ""]
    for iss, text in zip(ro["issues"], texts):
        out += [f"#### {iss['id']} {iss['title']}", "", f"*{iss['question']}*" if iss["question"] else "", "",
                "| option | rank | likelihood score | simulated runs | backers | heavy objectors |", "|---|---|---|---|---|---|"]
        out += [f"| {o['label']} | {o['rank']} | {_score(o['likelihood'])} | {_sim_cell(o)} | "
                f"{', '.join(o['backers']) or '-'} | {', '.join(o['objectors']) or '-'} |" for o in iss["options"]]
        out += ["", text, ""]
        out += [f"- FL compromise ({c['runs']} runs): {c['label']}" for c in iss["compromises"][:2]]
        out.append("")
    return "\n".join(out)


NOTICE = ("> **Simulated output.** Company names only identify the authors of the public 3GPP contributions used as "
          "input. The delegates, their statements, the scores and the outcomes are generated by models: they are not "
          "statements, positions or views of any company or person, not assessments of them, and not predictions of "
          "3GPP decisions. Do not quote them as such. Full notice: "
          "[DISCLAIMER.md](https://github.com/Polypod/StandardSim/blob/main/DISCLAIMER.md).")


def method_markdown(model: dict, runs: int) -> str:
    lomo = model.get("lomo", {})
    return "\n".join([
        "## How to read this", "",
        f"- **Likelihood** ranks options by weighted Tdoc support and how much their issue is discussed (logistic model "
        f"fitted on {len(model.get('cases', []))} backtest agenda items, {model.get('positive')} of "
        f"{model.get('options')} options agreed). On meetings it was not fitted on it ranks agreed options above the "
        f"others with AUC {lomo.get('auc')} (0.5 = chance), and it is no better calibrated than the base rate (Brier "
        f"{lomo.get('brier')} vs {lomo.get('brier_base_rate')}): the score orders options, it is not a probability.",
        f"- **Simulated runs**: how {runs} runs of the discussion (delegates arguing their companies' Tdoc positions, "
        "the feature lead and the chair rule) ended for the option. On the backtest the simulation adds no predictive "
        "information beyond the likelihood; it shows how the discussion could go and why.",
        "- **Later meetings** are not predicted: the backtest covers only the meeting the Tdocs were written for. "
        "What stays open is listed as the next meeting's agenda.", ""])


def build(sim_dir, llm: Callable = _llm) -> pathlib.Path:
    sim_dir = pathlib.Path(sim_dir)
    plan = json.loads((sim_dir / "meeting" / "plan.json").read_text())
    ros = {ai: json.loads((R.item_dir(sim_dir, ai) / "readout.json").read_text()) for ai in plan["items"]}
    first = ros[plan["items"][0]]
    parts = [f"# {first['meeting']}: simulated outcome, agenda item{'s' if len(ros) > 1 else ''} "
             f"{', '.join(plan['items'])}", "",
             f"*Simulation {sim_dir.name}, {plan['runs']} runs per agenda item, {date.today().isoformat()}.*", "",
             NOTICE, "",
             method_markdown(first["likelihood_model"], plan["runs"])]
    parts += [item_markdown(sim_dir, ai, ro, plan.get("titles", {}).get(ai, ""), llm) for ai, ro in ros.items()]
    out = sim_dir / "meeting" / "report.md"
    out.write_text("\n".join(parts) + "\n")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("sim_dir")
    print(f"-> {build(ap.parse_args().sim_dir)}")


if __name__ == "__main__":
    main()
