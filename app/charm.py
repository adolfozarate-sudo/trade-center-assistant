import math
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import yfinance as yf

PROXY_MAP = {
    "ES": {"proxy": "^SPX", "futures": "ES=F", "mode": "spread"},
    "MES": {"proxy": "^SPX", "futures": "ES=F", "mode": "spread"},
    "NQ": {"proxy": "QQQ", "futures": "NQ=F", "mode": "ratio"},
    "MNQ": {"proxy": "QQQ", "futures": "NQ=F", "mode": "ratio"},
}


def norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def round_tick(price: float, tick: float = 0.25) -> float:
    return round(round(price / tick) * tick, 2)


def hourly_charm_black76(
    F: float,
    K: float,
    hours_left: float,
    r: float,
    sigma: float,
    is_call: bool,
) -> float:
    T = max(hours_left, 0.05) / 1638.0
    sqrt_t = math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * sigma * sigma * T) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    disc = math.exp(-r * T)
    common = -disc * norm_pdf(d1) * (d2 / (2.0 * T))
    annual = (r * disc * norm_cdf(d1) + common) if is_call else (-r * disc * norm_cdf(-d1) + common)
    return annual / 1638.0


def default_hours_left_rth() -> float:
    now_et = datetime.now(ZoneInfo("America/New_York"))
    if now_et.weekday() >= 5:
        return 3.0
    close_et = now_et.replace(hour=16, minute=0, second=0, microsecond=0)
    open_et = now_et.replace(hour=9, minute=30, second=0, microsecond=0)
    if now_et < open_et:
        return 6.5
    if now_et >= close_et:
        return 3.0
    return round(max(0.25, (close_et - now_et).total_seconds() / 3600.0), 2)


def _aligned_spot_and_futures(proxy_ticker: str, futures_ticker: str) -> Tuple[float, float, str]:
    tk_p = yf.Ticker(proxy_ticker)
    tk_f = yf.Ticker(futures_ticker)

    try:
        hp = tk_p.history(period="2d", interval="5m")
        hf = tk_f.history(period="2d", interval="5m")
        if not hp.empty and not hf.empty:
            common_idx = hp.index.intersection(hf.index)
            if len(common_idx) > 0:
                ts = common_idx[-1]
                spot = float(hp.loc[ts, "Close"])
                fut = float(hf.loc[ts, "Close"])
                return spot, fut, ts.strftime("%Y-%m-%d %H:%M %Z")
    except Exception:
        pass

    spot = float(tk_p.fast_info["last_price"])
    fut = float(tk_f.fast_info["last_price"])
    return spot, fut, "fast_info_fallback"


def compute_charm_levels(
    symbol: str,
    hours_left: Optional[float] = None,
    r: float = 0.04,
) -> Dict[str, Any]:
    sym = symbol.strip().upper()
    if sym not in PROXY_MAP:
        raise ValueError(f"Charm proxy mapping currently supports ES/MES and NQ/MNQ (got {sym}).")

    cfg = PROXY_MAP[sym]
    root = "ES" if sym in ("ES", "MES") else "NQ"
    hrs = float(hours_left) if hours_left is not None else default_hours_left_rth()

    spot, fut_px, ts_label = _aligned_spot_and_futures(cfg["proxy"], cfg["futures"])
    spread = round(fut_px - spot, 2)
    ratio = fut_px / spot

    tk = yf.Ticker(cfg["proxy"])
    exps = tk.options
    if not exps:
        return {
            "status": "no_options",
            "symbol": root,
            "proxy": cfg["proxy"],
            "futures": cfg["futures"],
            "message": f"No option expirations returned by Yahoo Finance for {cfg['proxy']}.",
        }

    exp = exps[0]
    chain = tk.option_chain(exp)

    def map_strike(k_spot: float) -> float:
        if cfg["mode"] == "spread":
            return round_tick(k_spot + spread)
        return round_tick(k_spot * ratio)

    net_by_strike: Dict[float, float] = {}
    call_oi_by_strike: Dict[float, float] = {}
    put_oi_by_strike: Dict[float, float] = {}

    for df, is_call, dealer_sign in ((chain.calls, True, 1.0), (chain.puts, False, -1.0)):
        for _, row in df.iterrows():
            k_spot = float(row["strike"])
            if abs(k_spot - spot) / spot > 0.06:
                continue
            oi = float(row.get("openInterest") or 0.0)
            iv = float(row.get("impliedVolatility") or 0.0)
            k_fut = map_strike(k_spot)

            if oi > 0:
                if is_call:
                    call_oi_by_strike[k_fut] = call_oi_by_strike.get(k_fut, 0.0) + oi
                else:
                    put_oi_by_strike[k_fut] = put_oi_by_strike.get(k_fut, 0.0) + oi

            if oi <= 0 or iv <= 0.01:
                continue

            c_hr = hourly_charm_black76(fut_px, k_fut, hrs, r, iv, is_call)
            net_by_strike[k_fut] = net_by_strike.get(k_fut, 0.0) + dealer_sign * oi * c_hr

    if not net_by_strike:
        return {
            "status": "weekend_no_iv",
            "symbol": root,
            "proxy": cfg["proxy"],
            "futures": cfg["futures"],
            "expiration": exp,
            "spot_price": round(spot, 2),
            "futures_price": round(fut_px, 2),
            "spread": spread,
            "ratio": round(ratio, 5),
            "timestamp": ts_label,
            "hours_left": hrs,
            "message": "Yahoo Finance returned 0.00% IV across strikes (typical on weekends/illiquid hours). Run during U.S. RTH (08:30-15:00 CST) for live charm skew.",
        }

    pos_strike, pos_val = max(net_by_strike.items(), key=lambda x: x[1])
    neg_strike, neg_val = min(net_by_strike.items(), key=lambda x: x[1])
    call_wall = max(call_oi_by_strike.items(), key=lambda x: x[1])[0] if call_oi_by_strike else None
    put_wall = max(put_oi_by_strike.items(), key=lambda x: x[1])[0] if put_oi_by_strike else None

    # Sort strikes nearest to current futures price for ladder visualization
    ladder = sorted(
        [{"strike": k, "net_charm": round(v, 2)} for k, v in net_by_strike.items()],
        key=lambda x: abs(x["strike"] - fut_px),
    )[:14]
    ladder.sort(key=lambda x: x["strike"])

    return {
        "status": "ok",
        "symbol": root,
        "proxy": cfg["proxy"],
        "futures": cfg["futures"],
        "mode": cfg["mode"],
        "expiration": exp,
        "spot_price": round(spot, 2),
        "futures_price": round(fut_px, 2),
        "spread": spread,
        "ratio": round(ratio, 5),
        "timestamp": ts_label,
        "hours_left": hrs,
        "upside_boundary": {"strike": pos_strike, "net_charm": round(pos_val, 2)},
        "downside_boundary": {"strike": neg_strike, "net_charm": round(neg_val, 2)},
        "call_wall": call_wall,
        "put_wall": put_wall,
        "ladder": ladder,
        "pine_levels": f"{neg_strike},{pos_strike},{put_wall or ''},{call_wall or ''}".strip(","),
    }
