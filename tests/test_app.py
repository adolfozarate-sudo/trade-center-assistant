import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

TMP_DIR = tempfile.mkdtemp(prefix="tca_test_")
os.environ["TCA_DATA_DIR"] = TMP_DIR

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_seeded_dec11_session(client):
    res = client.get("/api/sessions")
    assert res.status_code == 200
    sessions = res.json()
    assert any(s["session_date"] == "2026-12-11" for s in sessions)

    detail = client.get("/api/session/2026-12-11").json()
    audit = detail["audit"]
    assert audit["trade_count"] == 34
    assert round(audit["net_pnl"], 2) == 1122.34
    assert round(audit["slip_total"], 2) == -215.00
    assert detail["settings"]["max_daily_loss"] == "-600"
    assert detail["settings"]["daily_profit_goal"] == "1200"
    assert detail["settings"]["micro_unlock_pnl"] == "200"


def test_topstepx_import_and_micro_gate(client):
    csv_body = (
        "Id,ContractName,EnteredAt,ExitedAt,EntryPrice,ExitPrice,Fees,PnL,Size,Type,TradeDay,TradeDuration\n"
        "101,MESZ6,2026-12-12 08:31:00,2026-12-12 08:33:00,7050.00,7055.00,1.24,25.00,1,Long,2026-12-12,120\n"
        "102,MGCZ6,2026-12-12 08:35:00,2026-12-12 08:38:00,2650.0,2672.0,1.24,220.00,1,Long,2026-12-12,180\n"
        "103,NGZ6,2026-12-12 08:40:00,2026-12-12 08:42:00,3.100,3.120,5.74,200.00,1,Long,2026-12-12,120\n"
    )
    res = client.post(
        "/api/import/csv",
        files={"file": ("topstep.csv", csv_body.encode(), "text/csv")},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["csv_type"] == "topstepx"
    assert data["inserted"] == 3

    detail = client.get("/api/session/2026-12-12").json()
    micro_rule = next(r for r in detail["audit"]["rules"] if r["id"] == "micro_gate")
    # Trade 1 (+23.76) + Trade 2 (+218.76) = +242.52 >= +200 BEFORE Trade 3 (NG Mini)!
    assert micro_rule["status"] == "PASS"


def test_level_matching_and_trade_tagging(client):
    res = client.post(
        "/api/levels",
        json={
            "session_date": "2026-12-12",
            "symbol": "MES",
            "price": 7050.50,
            "pillar": "PDH/PDL",
            "label": "Prior Day Low",
        },
    )
    assert res.status_code == 200
    assert res.json()["symbol"] == "ES"

    detail = client.get("/api/session/2026-12-12").json()
    mes_trade = detail["trades"][0]
    assert len(mes_trade["matched_levels"]) == 1

    tag_res = client.put(
        f"/api/trades/{mes_trade['id']}",
        json={
            "setup_tag": "30/65/200 EMA & Pivot Scalp (WSGTA)",
            "mm_context": "Hedge Pressure Hold / Bounce",
            "psych_grade": "Disciplined / A+ Plan",
            "notes": "Clean bounce off PDL",
        },
    )
    assert tag_res.status_code == 200
