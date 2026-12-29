"""Exercise the real Python runner and downloadable report with synthetic SQL data."""

import io
import json
import math
from pathlib import Path
from unittest.mock import Mock
from xml.etree import ElementTree
from zipfile import ZipFile

import pandas as pd
import pyodbc
import pytest
from PIL import Image

from .test_messages import create_conversation
from .test_streaming import _parse_sse, _wait_for_public_status
from .utils import auth_header, bootstrap_admin_and_user


def test_sklearn_seasonal_forecast_chinese_chart_and_excel(client, monkeypatch, tmp_path):
    from backend import main, tools

    script = (Path(__file__).parent / "fixtures" / "sales_forecast.py").read_text(encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "mpl"))
    # Three complete years, 150 stores per month. A known seasonal cycle and
    # linear drift give an independent oracle for months beyond the training set.
    seasonal = [10, 15, 35, 70, 110, 140, 195, 175, 120, 80, 40, 20]
    rows = pd.DataFrame([
        (date, store, 20 + t + seasonal[t % 12] + store % 3)
        for t, date in enumerate(pd.date_range("2023-01-01", periods=36, freq="MS"))
        for store in range(150)
    ], columns=["month", "store", "units"]).sample(frac=1, random_state=42)
    monkeypatch.setattr(pyodbc, "connect", Mock())
    monkeypatch.setattr(tools, "load_mssql_config_from_db", lambda: {})
    read = Mock(return_value=rows)
    monkeypatch.setattr(tools.pd, "read_sql_query", read)
    outputs = []

    class ForecastAgent:
        def __call__(self, *, question, include_thinking):
            result = json.loads(tools.execute_sql_query("SELECT month, store, units FROM synthetic_sales"))
            assert result["row_count"] == 5400 and len(result["preview"]) == 10
            code = f"result_ref = {result['result_ref']!r}\n" + script
            output = tools.exec_python_tool.invoke({"code": code})
            outputs.append(output)
            yield {"type": "tool", "data": {"name": "exec_python_code", "id": "forecast", "content": output}}
            yield {"type": "answer", "data": "已完成六個月銷售預測。"}

    monkeypatch.setattr(main, "get_agent", lambda **_: ForecastAgent())
    _, _, admin, token = bootstrap_admin_and_user(client)
    configured = client.patch("/api/admin/llm-config", headers=auth_header(admin),
                              json={"model_name": "ollama:gemma4:26b", "context_window": 131072})
    assert configured.is_success
    conversation = create_conversation(client, token, "冷氣銷售預測")
    headers = auth_header(token)
    sent = client.post("/api/messages", headers=headers, data={
        "conversation_id": str(conversation),
        "content": "分析過去三年冷氣月銷量，用 sklearn 預測未來六個月，繪製繁中圖表並匯出 Excel。",
    })
    message_id = sent.json()["reply"]["id"]
    streamed = client.get(f"/api/messages/{message_id}/stream", headers=headers)
    terminal = _parse_sse(streamed.text)[-1]["data"]
    assert terminal["type"] == "done", terminal
    read.assert_called_once()
    output, = outputs
    assert "Traceback" not in output and "Glyph" not in output, output
    metrics = json.loads(next(line for line in output.splitlines() if line.startswith("{")))
    assert metrics["線性迴歸"] == pytest.approx({"MAE": 0, "RMSE": 0, "R2": 1}, abs=1e-6)
    forest = metrics["隨機森林"]
    assert 0 < forest["MAE"] <= forest["RMSE"] and 0 < forest["R2"] <= 1

    saved = _wait_for_public_status(client, token, conversation, message_id, "completed")
    assert saved["files"] == terminal["payload"]["files"]
    files = {f["file_name"]: f["file_path"] for f in saved["files"]}
    assert set(files) == {"銷售預測.png", "銷售預測.xlsx"}

    def download(name):
        response = client.get("/chat_uploads/" + files[name])
        assert response.status_code == 200
        return io.BytesIO(response.content)

    with Image.open(download("銷售預測.png")) as image:
        assert image.format == "PNG" and image.width > image.height
        assert image.convert("L").getextrema()[0] < 100

    with ZipFile(download("銷售預測.xlsx")) as workbook:
        strings = ["".join(item.itertext()) for item in ElementTree.fromstring(workbook.read("xl/sharedStrings.xml"))]
        def sheet(number):
            xml = ElementTree.fromstring(workbook.read(f"xl/worksheets/sheet{number}.xml"))
            result = {}
            for cell in xml.findall(".//{*}c"):
                value = cell.findtext("{*}v")
                if value is not None:
                    result[cell.get("r")] = strings[int(value)] if cell.get("t") == "s" else float(value)
            return result

        report = sheet(1)
        assert [report[key] for key in ("A1", "B1", "C1")] == ["月份", "線性迴歸", "隨機森林"]
        assert len(report) == 21
        for i in range(6):
            assert report[f"A{i+2}"] == f"2026-{i+1:02d}"
            assert report[f"B{i+2}"] == pytest.approx(150 * (21 + 36 + i + seasonal[i]))
            assert math.isfinite(report[f"C{i+2}"]) and report[f"C{i+2}"] > 0
        errors = sheet(2)
        for row, model in enumerate(("線性迴歸", "隨機森林"), start=2):
            assert errors[f"A{row}"] == model
            for column in "BCD":
                assert errors[f"{column}{row}"] == pytest.approx(metrics[model][errors[column + "1"]])
