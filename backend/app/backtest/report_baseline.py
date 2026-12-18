"""Baseline (b): what today's StandardSim report predicts, as scoreable predictions.

  python -m backend.app.backtest.report_baseline report <simulation_id> --meeting RAN2#136 --ai 9.3.1.1 --topic "..."
  python -m backend.app.backtest.report_baseline extract <report.md> --meeting RAN2#136 --ai 9.3.1.1

`report` runs the unchanged ReportAgent on the simulation's graph with a requirement asking for this meeting's
decisions on the agenda item (the project's own requirement may ask something else), saves it as report
backtest_<...> (visible in the UI like any report), then extracts. `extract` turns any free-text forecast into
backtest/predictions/<meeting>/<ai>.<name>.json: one prediction per decision the text forecasts, with the probability
the text states or implies.
"""
import argparse
import json
import pathlib
import re
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[3]
EXTRACT_PROMPT = """You turn a forecast of a 3GPP working group meeting into a list of predicted decisions.
List every decision the text predicts the meeting will record for the agenda item (agreements, working assumptions,
decisions not to pursue something, deferrals), one per entry, as a short self-contained statement like a chair would
write it. Use the probability the text gives; if it only uses words, map: almost certain 0.9, likely 0.7, possible or
contested 0.5, unlikely 0.3, very unlikely 0.1. Do not add decisions the text does not forecast.
Answer JSON: {"predictions": [{"text": "...", "status": "agreed"|"working_assumption", "p": 0.0-1.0}]}"""


def extract(text: str, meeting: str, ai: str, method: str, chat=None) -> dict:
    if chat is None:
        from ..utils.llm_client import LLMClient
        chat = LLMClient().chat_json
    out = chat([{"role": "system", "content": EXTRACT_PROMPT},
                {"role": "user", "content": f"Meeting {meeting}, agenda item {ai}.\n\n{text}"}],
               temperature=0, max_tokens=8192)
    kept = [p for p in out.get("predictions", []) if p.get("text")]
    preds = [{"id": f"r{i}", "text": p["text"], "status": p.get("status", "agreed"),
              "p": min(1.0, max(0.0, float(p.get("p", 0.5))))} for i, p in enumerate(kept, 1)]
    return {"meeting": meeting, "agenda_item": ai, "method": method, "predictions": preds}


def save(pred: dict, name: str) -> pathlib.Path:
    path = ROOT / "backtest" / "predictions" / re.sub(r"[^\w.-]", "_", pred["meeting"]) / f"{pred['agenda_item']}.{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pred, ensure_ascii=False, indent=1) + "\n")
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sp = ap.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("report"); r.add_argument("simulation_id"); r.add_argument("--topic", default="")
    e = sp.add_parser("extract"); e.add_argument("report_md")
    for p in (r, e):
        p.add_argument("--meeting", required=True); p.add_argument("--ai", required=True)
        p.add_argument("--name", default="standardsim-report")
    a = ap.parse_args()
    if a.cmd == "report":
        from ..services.report_agent import ReportAgent, ReportManager
        from ..services.simulation_manager import SimulationManager
        state = SimulationManager().get_simulation(a.simulation_id)
        requirement = (f"Predict which agreements, working assumptions and decisions not to pursue {a.meeting} records "
                       f"under agenda item {a.ai} {a.topic} at the end of this meeting, per sub-topic, each with how "
                       f"likely it is and which companies drive or oppose it.")
        report = ReportAgent(graph_id=state.graph_id, simulation_id=a.simulation_id,
                             simulation_requirement=requirement).generate_report(
            report_id=f"backtest_{uuid.uuid4().hex[:8]}")
        ReportManager.save_report(report)
        md = ROOT / "backtest" / "predictions" / re.sub(r"[^\w.-]", "_", a.meeting) / f"{a.ai}.{a.name}.md"
        md.parent.mkdir(parents=True, exist_ok=True)
        md.write_text(report.markdown_content or "")
        print(f"report {report.report_id} ({report.status}) -> {md}")
        text = md.read_text()
    else:
        text = pathlib.Path(a.report_md).read_text()
    pred = extract(text, a.meeting, a.ai, a.name)
    print(f"{len(pred['predictions'])} predictions -> {save(pred, a.name)}")


if __name__ == "__main__":
    main()
