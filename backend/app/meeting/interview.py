"""Delegate interviews after a meeting simulation (plan phase 6, Step 5): one model call per message, no live
environment. The delegate answers from its persona (actors.persona_text: company positions from its Tdocs, style),
what it said in the simulated threads of one run, and how those issues ended in that run."""
from typing import Callable, List

from . import app_run as R
from .actors import persona_text
from .readout import run_threads

RULES = """Answer the interviewer as this delegate, in the first person, at most 150 words. Your only evidence is your
company's positions above (with their Tdoc references) and what you said in the simulated meeting (below): cite them.
You have no field trials, prototypes, deployments, measurements or customer data unless that text mentions them; do
not claim any. If neither text covers the question, say so plainly. Mark anything from general knowledge with
[background]. Never invent figures, results or other companies' views."""
MAX_HISTORY, MAX_MESSAGE = 10, 2000


def _llm(messages) -> str:
    from ..utils.llm_client import LLMClient
    return LLMClient().chat(messages, temperature=0.3, max_tokens=1024)


def messages(sim_dir, ai: str, delegate: str, message: str, history: List[dict], run: int = 0) -> List[dict]:
    m, act = R._load(sim_dir, ai)
    d = next((x for x in act["delegates"] if x["name"] == delegate), None)
    if d is None:
        raise ValueError(f"no delegate {delegate!r} in {ai}")
    message = (message or "").strip()
    if not message or len(message) > MAX_MESSAGE:
        raise ValueError(f"message: 1-{MAX_MESSAGE} characters")
    said = []
    for t in run_threads(sim_dir, ai, run)["threads"]:
        mine = [a for a in t["acts"] if a["speaker"] == delegate]
        if not mine:
            continue
        ends = ", ".join(f"{t['options'].get(x['option'], x['option'])}: {x['result']}"
                         for x in (t["outcome"] or {}).get("decisions", [])) or "no decision"
        said.append(f"- {t['title']} (ended: {ends})\n" + "\n".join(f"    {a['act']}: {a['text'][:300]}" for a in mine[:4]))
    record = "\n".join(said[:15]) or "- you did not speak in this run"
    turns = [h for h in history if h.get("role") in ("user", "assistant") and isinstance(h.get("content"), str)]
    return ([{"role": "system", "content": f"{persona_text(d, m)}\n\nWhat you said in the simulated meeting (run "
                                          f"{run + 1}):\n{record}\n\n{RULES}"}]
            + [{"role": h["role"], "content": h["content"][:MAX_MESSAGE]} for h in turns[-MAX_HISTORY:]]
            + [{"role": "user", "content": message}])


def answer(sim_dir, ai: str, delegate: str, message: str, history: List[dict], llm: Callable = _llm) -> str:
    return llm(messages(sim_dir, ai, delegate, message, history))
