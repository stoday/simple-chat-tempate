from types import SimpleNamespace

from pathlib import Path

import pytest


def test_build_agent_routes_questions_with_an_empty_configured_prompt(client, monkeypatch):
    import backend.tools as tools

    captured = {}

    def fake_agents(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace()

    monkeypatch.setattr(tools, "build_documents_rag_tool", lambda: SimpleNamespace())
    monkeypatch.setattr(tools.akasha, "agents", fake_agents)

    tools.build_agent(stream=True)

    assert captured["system_prompt"] == tools._CHAT_ROUTING_PROMPT
    assert tools.database_query_tool in captured["tools"]
    assert tools.table_db_content_tool in captured["tools"]
    assert captured["stream"] is True


def test_describe_db_schema_uses_verified_table_definitions(monkeypatch):
    import backend.tools as tools

    def unexpected_sql(_):
        raise AssertionError("A schema question must not execute SQL")

    monkeypatch.setattr(tools, "execute_sql_query", unexpected_sql)
    schema = tools.describe_db_schema("[HERAN].[dbo].[wmmta]")

    assert "wmmta_crtdt" in schema
    assert "wmmta_moddt" in schema
    assert "[Table]" not in schema
    assert "smdoa_pstdt" not in schema
    assert "wmmta" in tools.describe_db_schema()
    assert "未收錄" in tools.describe_db_schema("unknown_table")


def test_exec_python_code_writes_generated_files_to_configured_upload_root(tmp_path, monkeypatch):
    import backend.tools as tools

    upload_root = tmp_path / "configured-chat-uploads"
    monkeypatch.setenv("CHAT_UPLOAD_ROOT", str(upload_root))
    monkeypatch.chdir(tmp_path)

    result = tools.exec_python_code(
        "from pathlib import Path\n"
        "import sys\n"
        "assert 'matplotlib' not in sys.modules\n"
        "path = Path('./backend/chat_uploads/chart.png')\n"
        "path.parent.mkdir(parents=True, exist_ok=True)\n"
        "path.write_bytes(b'png')\n"
        "print(f'file_path: {path}')\n"
    )

    generated = list(upload_root.glob("chart_*.png"))
    assert len(generated) == 1
    assert generated[0].read_bytes() == b"png"
    assert generated[0].as_posix() in result
    assert not (tmp_path / "backend" / "chat_uploads" / "chart.png").exists()


@pytest.mark.parametrize("font_family", [None, "SimHei", "DejaVu Sans"])
def test_exec_python_code_renders_traditional_chinese_without_loading_a_font(
    tmp_path, monkeypatch, font_family
):
    from backend import tools

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "matplotlib"))
    upload_root = tmp_path / "chat_uploads"
    font_override = f"plt.rcParams['font.family'] = [{font_family!r}]\n" if font_family else ""
    result = tools.exec_python_code(
        "from __future__ import annotations\n"
        "import warnings\n"
        "from matplotlib import pyplot as plt\n"
        "warnings.filterwarnings('error', message='Glyph .* missing from font')\n"
        "plt.style.use('default')\n"
        + font_override
        + "plt.plot(['一月', '二月'], [3, 5], label='實際銷售量')\n"
        "plt.title('禾聯冷暖變頻銷售預測')\n"
        "plt.xlabel('月份')\n"
        "plt.ylabel('銷售數量（台）')\n"
        "plt.legend()\n"
        "plt.tight_layout()\n"
        "plt.savefig('./backend/chat_uploads/forecast.png')\n",
        output_path=str(upload_root),
    )

    assert "Traceback" not in result, result
    assert (upload_root / "forecast.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.parametrize(
    ("question", "start", "end"),
    [
        ("以2024年12月份來看，哪個產品的銷售額最高？", "2024-12-01", "2025-01-01"),
        ("請問哪個商品賣得最好？2025年2月", "2025-02-01", "2025-03-01"),
        ("哪個銷路最好？從 2025 年 11 月份來看，請畫成長條圖", "2025-11-01", "2025-12-01"),
        ("哪個銷路最好？2025年11月，幫我畫圖", "2025-11-01", "2025-12-01"),
    ],
)
def test_monthly_product_sales_uses_complete_calendar_month(question, start, end):
    from backend.tools import _monthly_product_sales_query

    plan, sql = _monthly_product_sales_query(question)

    assert plan["date_range"] == {"column": "smdoa_pstdt", "start": start, "end": end}
    assert f"h.smdoa_pstdt >= '{start}'" in sql
    assert f"h.smdoa_pstdt < '{end}'" in sql


@pytest.mark.parametrize(
    "question",
    [
        "哪個銷路最好？",
        "2025年11月哪個通路銷售額最高？",
        "2025年11月哪個通路銷售額最高？請畫成長條圖。",
        "哪個銷路最好？從2025年11月份來看，僅限台北門市。",
        "哪個產品銷售量最高？2025年11月",
        "哪個銷路最好？從2025年11月起",
        "2025年10月和2025年11月哪個產品賣得最好？",
    ],
)
def test_monthly_product_sales_leaves_other_scopes_to_the_planner(question):
    from backend.tools import _monthly_product_sales_query

    assert _monthly_product_sales_query(question) is None
