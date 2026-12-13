from datetime import datetime, timedelta
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

import yfinance as yf

FUTURES_TICKER_MAP = {
    "ES": "ES=F",
    "MES": "ES=F",
    "NQ": "NQ=F",
    "MNQ": "NQ=F",
    "NG": "NG=F",
    "MNG": "NG=F",
    "GC": "GC=F",
    "MGC": "GC=F",
}


def _round_price(val: float, root: str) -> float:
    if root in ("ES", "NQ"):
        return round(round(val * 4) / 4, 2)
    if root == "GC":
        return round(round(val * 10) / 10, 2)
    if root == "NG":
        return round(val, 3)
    return round(val, 2)


def fetch_key_highs_lows(symbol: str) -> Dict[str, Any]:
    sym = symbol.strip().upper()
    if sym not in FUTURES_TICKER_MAP:
        raise ValueError(f"Unsupported futures symbol: {sym}")
    root = "ES" if sym in ("ES", "MES") else ("NQ" if sym in ("NQ", "MNQ") else ("NG" if sym in ("NG", "MNG") else "GC"))
    ticker = FUTURES_TICKER_MAP[sym]

    tk = yf.Ticker(ticker)
    hist = tk.history(period="1mo", interval="1d")
    if hist.empty or len(hist) < 2:
        raise ValueError(f"Not enough daily history from Yahoo Finance for {ticker}")

    # Previous completed trading day (second to last bar if today's bar is present, or last bar if market closed)
    today_et = datetime.now(ZoneInfo("America/New_York")).date()
    last_bar_date = hist.index[-1].date()
    prev_bar = hist.iloc[-2] if last_bar_date == today_et and len(hist) >= 2 else hist.iloc[-1]
    prev_date_str = (hist.index[-2] if last_bar_date == today_et and len(hist) >= 2 else hist.index[-1]).strftime("%Y-%m-%d")

    pdh = _round_price(float(prev_bar["High"]), root)
    pdl = _round_price(float(prev_bar["Low"]), root)

    # Weekly High/Low from completed prior ISO week
    weekly = tk.history(period="3mo", interval="1wk")
    if weekly.empty:
        pwh, pwl, wk_label = pdh, pdl, prev_date_str
    else:
        cur_iso = today_et.isocalendar()[:2]
        last_wk_iso = weekly.index[-1].date().isocalendar()[:2]
        wk_bar = weekly.iloc[-2] if last_wk_iso == cur_iso and len(weekly) >= 2 else weekly.iloc[-1]
        wk_label = (weekly.index[-2] if last_wk_iso == cur_iso and len(weekly) >= 2 else weekly.index[-1]).strftime("%Y-%m-%d")
        pwh = _round_price(float(wk_bar["High"]), root)
        pwl = _round_price(float(wk_bar["Low"]), root)

    return {
        "symbol": root,
        "ticker": ticker,
        "prev_day_date": prev_date_str,
        "pdh": pdh,
        "pdl": pdl,
        "prev_week_date": wk_label,
        "pwh": pwh,
        "pwl": pwl,
    }


def fetch_intraday_candles(
    symbol: str,
    session_date: str,
    interval: str = "5m",
) -> Dict[str, Any]:
    sym = symbol.strip().upper()
    if sym not in FUTURES_TICKER_MAP:
        raise ValueError(f"Unsupported futures symbol: {sym}")
    root = "ES" if sym in ("ES", "MES") else ("NQ" if sym in ("NQ", "MNQ") else ("NG" if sym in ("NG", "MNG") else "GC"))
    ticker = FUTURES_TICKER_MAP[sym]

    iv = interval if interval in ("1m", "5m", "15m") else "5m"
    tk = yf.Ticker(ticker)

    target_dt = datetime.strptime(session_date, "%Y-%m-%d").date()
    start_dt = target_dt - timedelta(days=1)
    end_dt = target_dt + timedelta(days=2)

    try:
        df = tk.history(start=start_dt.strftime("%Y-%m-%d"), end=end_dt.strftime("%Y-%m-%d"), interval=iv)
    except Exception:
        df = tk.history(period="5d", interval=iv)

    if df.empty:
        df = tk.history(period="5d", interval=iv)

    if df.empty:
        return {"symbol": root, "ticker": ticker, "interval": iv, "candles": [], "message": "No intraday candles returned."}

    chi = ZoneInfo("America/Chicago")
    candles: List[Dict[str, Any]] = []
    for ts, row in df.iterrows():
        dt_chi = ts.tz_convert(chi) if ts.tzinfo else ts.replace(tzinfo=ZoneInfo("UTC")).astimezone(chi)
        if dt_chi.strftime("%Y-%m-%d") != session_date:
            continue
        # Shift timestamp by local offset so Lightweight Charts displays exact CST/CDT clock time
        offset_sec = int(dt_chi.utcoffset().total_seconds())
        chart_time = int(dt_chi.timestamp()) + offset_sec
        candles.append(
            {
                "time": chart_time,
                "open": round(float(row["Open"]), 4),
                "high": round(float(row["High"]), 4),
                "low": round(float(row["Low"]), 4),
                "close": round(float(row["Close"]), 4),
            }
        )

    # If target session_date had no bars (e.g. future/too old for 1m), return latest available day
    fallback_date = session_date
    if not candles and not df.empty:
        last_chi = df.index[-1].tz_convert(chi) if df.index[-1].tzinfo else df.index[-1].replace(tzinfo=ZoneInfo("UTC")).astimezone(chi)
        fallback_date = last_chi.strftime("%Y-%m-%d")
        for ts, row in df.iterrows():
            dt_chi = ts.tz_convert(chi) if ts.tzinfo else ts.replace(tzinfo=ZoneInfo("UTC")).astimezone(chi)
            if dt_chi.strftime("%Y-%m-%d") != fallback_date:
                continue
            offset_sec = int(dt_chi.utcoffset().total_seconds())
            candles.append(
                {
                    "time": int(dt_chi.timestamp()) + offset_sec,
                    "open": round(float(row["Open"]), 4),
                    "high": round(float(row["High"]), 4),
                    "low": round(float(row["Low"]), 4),
                    "close": round(float(row["Close"]), 4),
                }
            )

    return {
        "symbol": root,
        "ticker": ticker,
        "interval": iv,
        "date_shown": fallback_date,
        "candles": candles,
    }
