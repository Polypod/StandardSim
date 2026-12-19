"""Baseline (b): what today's StandardSim report predicts, as scoreable predictions.

  python -m backend.app.backtest.report_baseline extract <report.md> --meeting RAN2#136 --ai 9.3.1.1

The feed simulation and its ReportAgent were removed in phase 6 (their reports for RAN2#136 stay in
backtest/predictions/*.standardsim-report.md). `extract` turns any free-text forecast into
backtest/predictions/<meeting>/<ai>.<name>.json: one prediction per decision the text forecasts, with the probability
the text states or implies.
"""
import argparse
import json
import pathlib
import re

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
    e = sp.add_parser("extract"); e.add_argument("report_md")
    e.add_argument("--meeting", required=True); e.add_argument("--ai", required=True)
    e.add_argument("--name", default="standardsim-report")
    a = ap.parse_args()
    text = pathlib.Path(a.report_md).read_text()
    pred = extract(text, a.meeting, a.ai, a.name)
    print(f"{len(pred['predictions'])} predictions -> {save(pred, a.name)}")


if __name__ == "__main__":
    main()
