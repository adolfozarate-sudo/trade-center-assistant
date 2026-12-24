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


def test_charm_black76_and_api_save(client, monkeypatch):
    import pandas as pd
    from types import SimpleNamespace
    from app import charm

    c_hr = charm.hourly_charm_black76(7146.50, 7125.00, 3.0, 0.04, 0.14, True)
    assert round(c_hr, 6) == -0.029227

    monkeypatch.setattr(charm, "_aligned_spot_and_futures", lambda p, f: (7000.0, 7050.0, "2026-12-11 12:00 CST"))

    class FakeTicker:
        options = ["2026-12-11"]
        def option_chain(self, exp):
            calls = pd.DataFrame([
                {"strike": 7025.0, "openInterest": 5000, "impliedVolatility": 0.16},
                {"strike": 6975.0, "openInterest": 3000, "impliedVolatility": 0.18},
            ])
            puts = pd.DataFrame([
                {"strike": 6950.0, "openInterest": 6000, "impliedVolatility": 0.20},
                {"strike": 7025.0, "openInterest": 1000, "impliedVolatility": 0.16},
            ])
            return SimpleNamespace(calls=calls, puts=puts)

    monkeypatch.setattr(charm.yf, "Ticker", lambda symbol: FakeTicker())

    res = client.get("/api/charm/ES?hours_left=3.0")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ok"
    assert data["symbol"] == "ES"
    assert data["spread"] == 50.0
    assert data["upside_boundary"]["strike"] > 0
    assert data["downside_boundary"]["strike"] > 0

    save_res = client.post(
        "/api/charm/ES/save",
        json={
            "session_date": "2026-12-12",
            "upside_strike": data["upside_boundary"]["strike"],
            "downside_strike": data["downside_boundary"]["strike"],
            "call_wall": data["call_wall"],
            "put_wall": data["put_wall"],
        },
    )
    assert save_res.status_code == 200
    assert save_res.json()["count"] >= 2


def test_market_hl_and_candles(client, monkeypatch):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    import pandas as pd
    from app import market_data

    today = datetime.now(ZoneInfo("America/New_York")).date()
    prev_day = today - timedelta(days=1)
    prev_prev_day = today - timedelta(days=2)
    prev_wk = today - timedelta(days=7)

    class FakeMarketTicker:
        def history(self, period=None, start=None, end=None, interval="1d"):
            if interval == "1d":
                idx = pd.to_datetime([prev_prev_day.isoformat(), prev_day.isoformat(), today.isoformat()])
                return pd.DataFrame(
                    {"High": [7065.0, 7070.25, 7075.0], "Low": [7030.0, 7040.50, 7050.0]}, index=idx
                )
            if interval == "1wk":
                idx = pd.to_datetime([prev_wk.isoformat(), today.isoformat()])
                return pd.DataFrame({"High": [7090.0, 7080.0], "Low": [6990.0, 7010.0]}, index=idx)
            idx = pd.to_datetime(["2026-12-11 14:30:00+00:00", "2026-12-11 14:35:00+00:00"])
            return pd.DataFrame(
                {"Open": [7051.0, 7053.0], "High": [7055.0, 7058.0], "Low": [7050.0, 7052.0], "Close": [7053.0, 7056.0]},
                index=idx,
            )

    monkeypatch.setattr(market_data.yf, "Ticker", lambda symbol: FakeMarketTicker())

    hl_res = client.post("/api/market/hl/ES/save", json={"session_date": "2026-12-11"})
    assert hl_res.status_code == 200
    hl = hl_res.json()
    assert hl["pdh"] == 7070.25
    assert hl["pdl"] == 7040.50
    assert hl["pwh"] == 7090.0
    assert hl["pwl"] == 6990.0

    c_res = client.get("/api/market/candles/ES?session_date=2026-12-11&interval=5m")
    assert c_res.status_code == 200
    cdata = c_res.json()
    assert len(cdata["candles"]) == 2


def test_prop_business_ev_and_rules(client):
    biz = client.get("/api/prop/business").json()
    slugs = {p["slug"]: p for p in biz["plans"]}
    assert "tpt-eod-25k" in slugs
    assert "topstep-combine-50k-std" in slugs

    tpt = slugs["tpt-eod-25k"]
    topstep = slugs["topstep-combine-50k-std"]

    # User default settings (-600 daily stop, +1200 daily goal) should flag 2 conflicts on TPT EOD 25K (DLL $500, 50% cap $750)
    tpt_warnings = [a for a in tpt["rule_alerts"] if a["level"] == "WARNING"]
    assert len(tpt_warnings) == 2

    # Buy 2 TPT EOD 25K tests ($102 each) and 1 Topstep 50K ($49)
    r1 = client.post(
        "/api/prop/accounts",
        json={"plan_id": tpt["id"], "label": "TPT 25K #1", "purchase_date": "2026-12-20", "eval_cost_paid": 102},
    )
    r2 = client.post(
        "/api/prop/accounts",
        json={"plan_id": tpt["id"], "label": "TPT 25K #2", "purchase_date": "2026-12-22", "eval_cost_paid": 102},
    )
    r3 = client.post(
        "/api/prop/accounts",
        json={"plan_id": topstep["id"], "label": "Topstep 50K #1", "purchase_date": "2026-12-24", "eval_cost_paid": 49},
    )
    assert r1.status_code == 200 and r2.status_code == 200 and r3.status_code == 200
    id1, id2, id3 = r1.json()["id"], r2.json()["id"], r3.json()["id"]

    # Account 1 blown, Account 2 gets 1 reset ($99) then funded ($0 act) and $1,200 payout, Account 3 funded ($149 act)
    client.post(f"/api/prop/accounts/{id1}/event", json={"action": "status", "status": "BLOWN"})
    client.post(f"/api/prop/accounts/{id2}/event", json={"action": "reset", "amount": 99})
    client.post(f"/api/prop/accounts/{id2}/event", json={"action": "activate", "amount": 0})
    client.post(f"/api/prop/accounts/{id2}/event", json={"action": "payout", "amount": 1200})
    client.post(f"/api/prop/accounts/{id3}/event", json={"action": "activate", "amount": 149})

    updated = client.get("/api/prop/business").json()
    port = updated["portfolio"]
    # Total invested = 102 + 102 + 99 + 49 + 149 = 501
    assert port["accounts_bought"] == 3
    assert port["total_resets"] == 1
    assert port["total_attempts"] == 4
    assert port["total_invested"] == 501.0
    assert port["total_payouts"] == 1200.0
    assert port["net_profit"] == 699.0
    assert port["ev_per_account"] == 233.0

    # Apply TPT EOD 25K safe guardrails and verify conflicts clear
    apply_res = client.post(f"/api/prop/plans/{tpt['id']}/apply-guardrails")
    assert apply_res.status_code == 200
    after = client.get("/api/prop/business").json()
    tpt_after = next(p for p in after["plans"] if p["slug"] == "tpt-eod-25k")
    assert all(a["level"] == "OK" for a in tpt_after["rule_alerts"])



