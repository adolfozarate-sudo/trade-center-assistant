import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.charm import compute_charm_levels
from app.database import SCREENSHOT_DIR, get_conn, init_db
from app.engine import compute_concurrency, evaluate_session_audit, match_levels_for_trade
from app.market_data import fetch_intraday_candles, fetch_key_highs_lows
from app.parsers import (
    apply_tradovate_orders_forensics,
    detect_csv_type,
    parse_topstepx_csv,
    parse_tradovate_performance,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
SEED_DIR = BASE_DIR.parent / "seed_data"

app = FastAPI(title="Trade Center Assistant", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class SettingsUpdate(BaseModel):
    settings: Dict[str, str]


class SessionMetaUpdate(BaseModel):
    account_name: str = ""
    premarket_notes: str = ""
    sleep_score: int = 8
    focus_score: int = 8
    news_events: str = ""


class LevelCreate(BaseModel):
    session_date: str
    symbol: str
    price: float
    pillar: str
    label: str = ""
    is_ntz: int = 0


class TradeTagUpdate(BaseModel):
    setup_tag: str = ""
    mm_context: str = ""
    psych_grade: str = ""
    notes: str = ""


def _get_settings(conn) -> Dict[str, str]:
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    return {r["key"]: r["value"] for r in rows}


def _insert_trades(conn, trades: List[Dict[str, Any]]) -> int:
    inserted = 0
    for t in trades:
        conn.execute(
            "INSERT OR IGNORE INTO sessions (session_date, account_name) VALUES (?, ?)",
            (t["session_date"], t.get("account", "")),
        )
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO trades (
                session_date, source, account, contract, root_sym, is_micro, dir, qty,
                entry_ts, exit_ts, hold_sec, entry_px, exit_px, pts, gross_pnl, fee, net_pnl,
                entry_type, tp_px, sl_px, exit_reason, slip_pts, slip_usd, concurrent_open, dedup_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                t["session_date"],
                t["source"],
                t.get("account", ""),
                t["contract"],
                t["root_sym"],
                t["is_micro"],
                t["dir"],
                t["qty"],
                t["entry_ts"],
                t["exit_ts"],
                t["hold_sec"],
                t["entry_px"],
                t["exit_px"],
                t["pts"],
                t["gross_pnl"],
                t["fee"],
                t["net_pnl"],
                t["entry_type"],
                t["tp_px"],
                t["sl_px"],
                t["exit_reason"],
                t["slip_pts"],
                t["slip_usd"],
                0,
                t["dedup_hash"],
            ),
        )
        if cur.rowcount > 0:
            inserted += 1
    conn.commit()
    return inserted


def _seed_initial_data() -> None:
    conn = get_conn()
    try:
        cnt = conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0]
        if cnt > 0:
            return
        perf_file = SEED_DIR / "Performance.csv"
        orders_file = SEED_DIR / "Orders.csv"
        if not perf_file.exists():
            return
        settings = _get_settings(conn)
        trades = parse_tradovate_performance(
            perf_file.read_text(encoding="utf-8"),
            float(settings.get("mini_fee_rt", 5.74)),
            float(settings.get("micro_fee_rt", 1.24)),
        )
        if orders_file.exists():
            trades, _, acct = apply_tradovate_orders_forensics(
                orders_file.read_text(encoding="utf-8"), trades
            )
            for t in trades:
                if not t["account"]:
                    t["account"] = acct
        _insert_trades(conn, trades)

        # Seed starter levels for Dec 11
        starter_levels = [
            ("2026-12-11", "ES", 7051.50, "LVLS (Desiano)", "Morning Demand Break & Retest", 0),
            ("2026-12-11", "ES", 7054.50, "WSGTA Pivot/EMA", "5m VWAP + 30/65 EMA Pivot", 0),
            ("2026-12-11", "ES", 7058.50, "Rocket Scooter", "MM Hedge Pressure Supply Ceiling", 0),
            ("2026-12-11", "ES", 7045.00, "PDH/PDL", "Prior Day Low / Liquidity Sweep", 0),
            ("2026-12-11", "NQ", 26038.50, "Rocket Scooter", "Open Bell Gamma Flip / Liquidity", 0),
            ("2026-12-11", "NQ", 26078.00, "Weekly H/L", "Weekly High Resistance / Bull Trap", 0),
        ]
        for lvl in starter_levels:
            conn.execute(
                "INSERT INTO levels (session_date, symbol, price, pillar, label, is_ntz) VALUES (?, ?, ?, ?, ?, ?)",
                lvl,
            )
        conn.commit()
    finally:
        conn.close()


@app.on_event("startup")
def on_startup() -> None:
    init_db()
    _seed_initial_data()


@app.get("/", response_class=HTMLResponse)
def serve_home() -> HTMLResponse:
    index_path = STATIC_DIR / "index.html"
    return HTMLResponse(index_path.read_text(encoding="utf-8"))


@app.get("/api/health")
def health() -> Dict[str, str]:
    return {"status": "ok", "app": "Trade Center Assistant"}


@app.get("/api/settings")
def get_settings() -> Dict[str, str]:
    conn = get_conn()
    try:
        return _get_settings(conn)
    finally:
        conn.close()


@app.put("/api/settings")
def update_settings(payload: SettingsUpdate) -> Dict[str, str]:
    conn = get_conn()
    try:
        for k, v in payload.settings.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (k, str(v)),
            )
        conn.commit()
        return _get_settings(conn)
    finally:
        conn.close()


@app.get("/api/sessions")
def list_sessions() -> List[Dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT
                s.session_date,
                s.account_name,
                COUNT(t.id) as trade_count,
                COALESCE(SUM(t.net_pnl), 0) as net_pnl,
                COALESCE(SUM(CASE WHEN t.net_pnl >= 0 THEN 1 ELSE 0 END), 0) as wins
            FROM sessions s
            LEFT JOIN trades t ON s.session_date = t.session_date
            GROUP BY s.session_date
            ORDER BY s.session_date DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.get("/api/session/{session_date}")
def get_session(session_date: str) -> Dict[str, Any]:
    conn = get_conn()
    try:
        sess = conn.execute(
            "SELECT * FROM sessions WHERE session_date = ?", (session_date,)
        ).fetchone()
        if not sess:
            conn.execute(
                "INSERT OR IGNORE INTO sessions (session_date) VALUES (?)",
                (session_date,),
            )
            conn.commit()
            sess = conn.execute(
                "SELECT * FROM sessions WHERE session_date = ?", (session_date,)
            ).fetchone()

        raw_trades = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM trades WHERE session_date = ? ORDER BY entry_ts ASC, id ASC",
                (session_date,),
            ).fetchall()
        ]
        levels = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM levels WHERE session_date = ? ORDER BY symbol ASC, price DESC",
                (session_date,),
            ).fetchall()
        ]
        screenshots = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM screenshots WHERE session_date = ? ORDER BY id DESC",
                (session_date,),
            ).fetchall()
        ]
        settings = _get_settings(conn)

        ordered = compute_concurrency(raw_trades)
        for idx, t in enumerate(ordered, 1):
            t["seq"] = idx
            t["matched_levels"] = match_levels_for_trade(t, levels)

        audit = evaluate_session_audit(ordered, levels, settings)
        return {
            "session": dict(sess),
            "trades": ordered,
            "levels": levels,
            "screenshots": screenshots,
            "audit": audit,
            "settings": settings,
        }
    finally:
        conn.close()


@app.put("/api/session/{session_date}")
def update_session_meta(session_date: str, payload: SessionMetaUpdate) -> Dict[str, Any]:
    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO sessions (session_date, account_name, premarket_notes, sleep_score, focus_score, news_events)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_date) DO UPDATE SET
                account_name=excluded.account_name,
                premarket_notes=excluded.premarket_notes,
                sleep_score=excluded.sleep_score,
                focus_score=excluded.focus_score,
                news_events=excluded.news_events,
                updated_at=datetime('now')
            """,
            (
                session_date,
                payload.account_name,
                payload.premarket_notes,
                payload.sleep_score,
                payload.focus_score,
                payload.news_events,
            ),
        )
        conn.commit()
        return {"status": "saved", "session_date": session_date}
    finally:
        conn.close()


@app.post("/api/import/csv")
async def import_csv(file: UploadFile = File(...)) -> Dict[str, Any]:
    raw_bytes = await file.read()
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) < 2:
        raise HTTPException(status_code=400, detail="CSV file is empty or missing rows.")

    headers = [h.strip() for h in lines[0].split(",")]
    try:
        csv_type = detect_csv_type(headers)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    conn = get_conn()
    try:
        settings = _get_settings(conn)
        mini_fee = float(settings.get("mini_fee_rt", 5.74))
        micro_fee = float(settings.get("micro_fee_rt", 1.24))

        if csv_type == "tradovate_performance":
            parsed = parse_tradovate_performance(text, mini_fee, micro_fee)
            inserted = _insert_trades(conn, parsed)
            dates = sorted({t["session_date"] for t in parsed})
            return {
                "csv_type": csv_type,
                "parsed": len(parsed),
                "inserted": inserted,
                "dates": dates,
            }

        if csv_type == "topstepx":
            parsed = parse_topstepx_csv(text)
            inserted = _insert_trades(conn, parsed)
            dates = sorted({t["session_date"] for t in parsed})
            return {
                "csv_type": csv_type,
                "parsed": len(parsed),
                "inserted": inserted,
                "dates": dates,
            }

        if csv_type == "tradovate_orders":
            existing = [
                dict(r)
                for r in conn.execute("SELECT * FROM trades WHERE source = 'tradovate'").fetchall()
            ]
            updated, matched_count, acct = apply_tradovate_orders_forensics(text, existing)
            for t in updated:
                conn.execute(
                    """
                    UPDATE trades SET
                        account=?, entry_type=?, tp_px=?, sl_px=?, exit_reason=?, slip_pts=?, slip_usd=?
                    WHERE id=?
                    """,
                    (
                        t["account"],
                        t["entry_type"],
                        t["tp_px"],
                        t["sl_px"],
                        t["exit_reason"],
                        t["slip_pts"],
                        t["slip_usd"],
                        t["id"],
                    ),
                )
            conn.commit()
            return {
                "csv_type": csv_type,
                "matched": matched_count,
                "account": acct,
            }
    finally:
        conn.close()


@app.post("/api/levels")
def create_level(payload: LevelCreate) -> Dict[str, Any]:
    conn = get_conn()
    try:
        sym = payload.symbol.strip().upper()
        if sym.startswith("MES"):
            sym = "ES"
        elif sym.startswith("MNQ"):
            sym = "NQ"
        elif sym.startswith("MNG"):
            sym = "NG"
        elif sym.startswith("MGC"):
            sym = "GC"

        cur = conn.execute(
            "INSERT INTO levels (session_date, symbol, price, pillar, label, is_ntz) VALUES (?, ?, ?, ?, ?, ?)",
            (payload.session_date, sym, payload.price, payload.pillar, payload.label, payload.is_ntz),
        )
        conn.commit()
        return {"id": cur.lastrowid, "symbol": sym, "price": payload.price}
    finally:
        conn.close()


@app.delete("/api/levels/{level_id}")
def delete_level(level_id: int) -> Dict[str, str]:
    conn = get_conn()
    try:
        conn.execute("DELETE FROM levels WHERE id = ?", (level_id,))
        conn.commit()
        return {"status": "deleted"}
    finally:
        conn.close()


@app.put("/api/trades/{trade_id}")
def update_trade_tag(trade_id: int, payload: TradeTagUpdate) -> Dict[str, str]:
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            UPDATE trades SET setup_tag=?, mm_context=?, psych_grade=?, notes=? WHERE id=?
            """,
            (payload.setup_tag, payload.mm_context, payload.psych_grade, payload.notes, trade_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Trade not found")
        return {"status": "updated"}
    finally:
        conn.close()


@app.post("/api/screenshots")
async def upload_screenshot(
    session_date: str = Form(...),
    caption: str = Form(""),
    trade_id: Optional[int] = Form(None),
    file: UploadFile = File(...),
) -> Dict[str, Any]:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    ext = Path(file.filename or "chart.png").suffix.lower() or ".png"
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        ext = ".png"
    safe_name = f"{session_date}_{uuid.uuid4().hex[:10]}{ext}"
    dest = SCREENSHOT_DIR / safe_name
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)

    conn = get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO screenshots (session_date, trade_id, filename, caption) VALUES (?, ?, ?, ?)",
            (session_date, trade_id, safe_name, caption),
        )
        conn.commit()
        return {"id": cur.lastrowid, "filename": safe_name, "caption": caption}
    finally:
        conn.close()


@app.get("/api/screenshots/{filename}")
def get_screenshot(filename: str) -> FileResponse:
    safe = Path(filename).name
    path = SCREENSHOT_DIR / safe
    if not path.exists():
        raise HTTPException(status_code=404, detail="Screenshot not found")
    return FileResponse(str(path))


@app.delete("/api/screenshots/{screenshot_id}")
def delete_screenshot(screenshot_id: int) -> Dict[str, str]:
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT filename FROM screenshots WHERE id = ?", (screenshot_id,)
        ).fetchone()
        if row:
            path = SCREENSHOT_DIR / Path(row["filename"]).name
            if path.exists():
                path.unlink()
            conn.execute("DELETE FROM screenshots WHERE id = ?", (screenshot_id,))
            conn.commit()
        return {"status": "deleted"}
    finally:
        conn.close()


class CharmSaveRequest(BaseModel):
    session_date: str
    upside_strike: float
    downside_strike: float
    call_wall: Optional[float] = None
    put_wall: Optional[float] = None


@app.get("/api/charm/{symbol}")
def get_charm_levels(symbol: str, hours_left: Optional[float] = None) -> Dict[str, Any]:
    try:
        return compute_charm_levels(symbol, hours_left=hours_left)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Yahoo Finance charm fetch failed: {exc}")


@app.post("/api/charm/{symbol}/save")
def save_charm_levels(symbol: str, payload: CharmSaveRequest) -> Dict[str, Any]:
    sym = symbol.strip().upper()
    root = "ES" if sym in ("ES", "MES") else ("NQ" if sym in ("NQ", "MNQ") else sym)
    conn = get_conn()
    try:
        to_add = [
            (payload.session_date, root, payload.upside_strike, "Charm (DeLorenzo)", "0DTE Upside +Charm Boundary", 0),
            (payload.session_date, root, payload.downside_strike, "Charm (DeLorenzo)", "0DTE Downside -Charm Boundary", 0),
        ]
        if payload.call_wall:
            to_add.append((payload.session_date, root, payload.call_wall, "Charm (DeLorenzo)", "0DTE Call OI Wall", 0))
        if payload.put_wall:
            to_add.append((payload.session_date, root, payload.put_wall, "Charm (DeLorenzo)", "0DTE Put OI Wall", 0))

        for row in to_add:
            conn.execute(
                "INSERT INTO levels (session_date, symbol, price, pillar, label, is_ntz) VALUES (?, ?, ?, ?, ?, ?)",
                row,
            )
        conn.commit()
        return {"status": "saved", "count": len(to_add), "symbol": root}
    finally:
        conn.close()


class HighLowSaveRequest(BaseModel):
    session_date: str


@app.get("/api/market/hl/{symbol}")
def get_market_hl(symbol: str) -> Dict[str, Any]:
    try:
        return fetch_key_highs_lows(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Yahoo Finance H/L fetch failed: {exc}")


@app.post("/api/market/hl/{symbol}/save")
def save_market_hl(symbol: str, payload: HighLowSaveRequest) -> Dict[str, Any]:
    try:
        hl = fetch_key_highs_lows(symbol)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch H/L: {exc}")

    conn = get_conn()
    try:
        rows = [
            (payload.session_date, hl["symbol"], hl["pdh"], "PDH/PDL", f"PDH ({hl['prev_day_date']})", 0),
            (payload.session_date, hl["symbol"], hl["pdl"], "PDH/PDL", f"PDL ({hl['prev_day_date']})", 0),
            (payload.session_date, hl["symbol"], hl["pwh"], "Weekly H/L", f"Weekly High ({hl['prev_week_date']})", 0),
            (payload.session_date, hl["symbol"], hl["pwl"], "Weekly H/L", f"Weekly Low ({hl['prev_week_date']})", 0),
        ]
        for r in rows:
            conn.execute(
                "INSERT INTO levels (session_date, symbol, price, pillar, label, is_ntz) VALUES (?, ?, ?, ?, ?, ?)",
                r,
            )
        conn.commit()
        return {"status": "saved", "count": len(rows), **hl}
    finally:
        conn.close()


@app.get("/api/market/candles/{symbol}")
def get_market_candles(symbol: str, session_date: str, interval: str = "5m") -> Dict[str, Any]:
    try:
        return fetch_intraday_candles(symbol, session_date=session_date, interval=interval)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Yahoo Finance candles fetch failed: {exc}")


