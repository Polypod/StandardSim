from backend.app.backtest.report_baseline import extract


def test_extract_ids_clamps_and_drops_empty():
    seen = {}

    def chat(messages, temperature, max_tokens):
        seen["user"] = messages[1]["content"]
        return {"predictions": [{"text": "Polling is supported", "p": 1.4},
                                {"text": "", "p": 0.5},
                                {"text": "Window FFS", "status": "working_assumption"}]}

    out = extract("report text", "RAN2#136", "9.3.1.1", "standardsim-report", chat)
    assert "agenda item 9.3.1.1" in seen["user"]
    assert out["predictions"] == [
        {"id": "r1", "text": "Polling is supported", "status": "agreed", "p": 1.0},
        {"id": "r2", "text": "Window FFS", "status": "working_assumption", "p": 0.5}]
