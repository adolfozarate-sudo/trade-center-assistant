import csv
import hashlib
import io
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

MICRO_MAP = {
    "MES": ("ES", True, 5.0),
    "MNQ": ("NQ", True, 2.0),
    "MNG": ("NG", True, 1000.0),
    "MGC": ("GC", True, 10.0),
    "MCL": ("CL", True, 100.0),
    "MYM": ("YM", True, 0.5),
    "M2K": ("RTY", True, 5.0),
    "ES": ("ES", False, 50.0),
    "NQ": ("NQ", False, 20.0),
    "NG": ("NG", False, 10000.0),
    "GC": ("GC", False, 100.0),
    "CL": ("CL", False, 1000.0),
    "YM": ("YM", False, 5.0),
    "RTY": ("RTY", False, 50.0),
}


def normalize_symbol(contract: str) -> Tuple[str, bool, float]:
    c = contract.strip().upper()
    for prefix in sorted(MICRO_MAP.keys(), key=len, reverse=True):
        if c.startswith(prefix):
            return MICRO_MAP[prefix]
    return (c[:2] if len(c) >= 2 else c, False, 50.0)


def parse_money(val: str) -> float:
    s = (val or "0").strip().replace("$", "").replace(",", "")
    if s.startswith("(") and s.endswith(")"):
        return -float(s[1:-1])
    return float(s) if s else 0.0


def parse_flexible_dt(val: str) -> datetime:
    s = val.strip()
    for fmt in (
        "%m/%d/%Y %H:%M:%S",
        "%m/%d/%Y %H:%M:%S %z",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%m/%d/%y %H:%M:%S",
    ):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    # Handle ISO with fractional seconds or Z / offset
    s_clean = s.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s_clean)
        return dt.replace(tzinfo=None)
    except ValueError:
        raise ValueError(f"Unsupported timestamp format: {val}")


def detect_csv_type(headers: List[str]) -> str:
    hset = {h.strip() for h in headers}
    if {"buyFillId", "sellFillId", "boughtTimestamp", "soldTimestamp"}.issubset(hset):
        return "tradovate_performance"
    if {"orderId", "B/S", "Contract", "Fill Time", "Status"}.issubset(hset):
        return "tradovate_orders"
    if {"ContractName", "EnteredAt", "ExitedAt", "PnL"}.issubset(hset) or {
        "ContractName",
        "EntryPrice",
        "ExitPrice",
    }.issubset(hset):
        return "topstepx"
    raise ValueError(
        "Unrecognized CSV headers. Expected Tradovate Performance.csv, Tradovate Orders.csv, or TopstepX CSV."
    )


def parse_tradovate_performance(
    csv_text: str, mini_fee_rt: float = 5.74, micro_fee_rt: float = 1.24
) -> List[Dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    trades: List[Dict[str, Any]] = []
    for r in reader:
        if not r.get("symbol"):
            continue
        contract = r["symbol"].strip()
        root_sym, is_micro, _ = normalize_symbol(contract)
        gross = parse_money(r.get("pnl", "0"))
        b_ts = parse_flexible_dt(r["boughtTimestamp"])
        s_ts = parse_flexible_dt(r["soldTimestamp"])
        if b_ts < s_ts:
            is_long = True
        elif b_ts > s_ts:
            is_long = False
        else:
            is_long = int(r.get("buyFillId", "0")) < int(r.get("sellFillId", "1"))

        e_ts = b_ts if is_long else s_ts
        x_ts = s_ts if is_long else b_ts
        e_px = float(r["buyPrice"]) if is_long else float(r["sellPrice"])
        x_px = float(r["sellPrice"]) if is_long else float(r["buyPrice"])
        qty = int(float(r.get("qty", 1)))
        fee = round((micro_fee_rt if is_micro else mini_fee_rt) * qty, 2)
        net = round(gross - fee, 2)
        pts = round((x_px - e_px) if is_long else (e_px - x_px), 4)
        hold_sec = max(0, int((x_ts - e_ts).total_seconds()))
        dedup_raw = f"tv|{contract}|{r.get('buyFillId')}|{r.get('sellFillId')}"
        dedup_hash = hashlib.sha256(dedup_raw.encode()).hexdigest()[:24]

        trades.append(
            {
                "session_date": e_ts.strftime("%Y-%m-%d"),
                "source": "tradovate",
                "account": "",
                "contract": contract,
                "root_sym": root_sym,
                "is_micro": 1 if is_micro else 0,
                "dir": "LONG" if is_long else "SHORT",
                "qty": qty,
                "entry_ts": e_ts.strftime("%H:%M:%S"),
                "exit_ts": x_ts.strftime("%H:%M:%S"),
                "hold_sec": hold_sec,
                "entry_px": e_px,
                "exit_px": x_px,
                "pts": pts,
                "gross_pnl": gross,
                "fee": fee,
                "net_pnl": net,
                "entry_type": "Limit",
                "tp_px": None,
                "sl_px": None,
                "exit_reason": "CSV Fill",
                "slip_pts": 0.0,
                "slip_usd": 0.0,
                "dedup_hash": dedup_hash,
                "raw_entry_ts": (
                    r["boughtTimestamp"].strip() if is_long else r["soldTimestamp"].strip()
                ),
            }
        )
    return trades


def parse_topstepx_csv(csv_text: str) -> List[Dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    trades: List[Dict[str, Any]] = []
    for r in reader:
        contract = (r.get("ContractName") or r.get("Symbol") or "").strip()
        if not contract:
            continue
        root_sym, is_micro, _ = normalize_symbol(contract)
        e_ts = parse_flexible_dt(r["EnteredAt"])
        x_ts = parse_flexible_dt(r["ExitedAt"])
        e_px = float(r["EntryPrice"])
        x_px = float(r["ExitPrice"])
        qty = int(float(r.get("Size") or r.get("Qty") or 1))
        direction = (r.get("Type") or r.get("Side") or "Long").strip().upper()
        is_long = direction in ("LONG", "BUY")
        gross = parse_money(r.get("PnL", "0"))
        fee = abs(parse_money(r.get("Fees", "0")))
        net = round(gross - fee, 2)
        pts = round((x_px - e_px) if is_long else (e_px - x_px), 4)
        hold_sec = max(0, int((x_ts - e_ts).total_seconds()))
        trade_id = r.get("Id") or f"{e_ts.isoformat()}|{e_px}|{x_px}"
        dedup_raw = f"tsx|{contract}|{trade_id}"
        dedup_hash = hashlib.sha256(dedup_raw.encode()).hexdigest()[:24]

        trades.append(
            {
                "session_date": e_ts.strftime("%Y-%m-%d"),
                "source": "topstepx",
                "account": (r.get("Account") or "TopstepX").strip(),
                "contract": contract,
                "root_sym": root_sym,
                "is_micro": 1 if is_micro else 0,
                "dir": "LONG" if is_long else "SHORT",
                "qty": qty,
                "entry_ts": e_ts.strftime("%H:%M:%S"),
                "exit_ts": x_ts.strftime("%H:%M:%S"),
                "hold_sec": hold_sec,
                "entry_px": e_px,
                "exit_px": x_px,
                "pts": pts,
                "gross_pnl": gross,
                "fee": fee,
                "net_pnl": net,
                "entry_type": "TopstepX",
                "tp_px": None,
                "sl_px": None,
                "exit_reason": "TopstepX Fill",
                "slip_pts": 0.0,
                "slip_usd": 0.0,
                "dedup_hash": dedup_hash,
            }
        )
    return trades


def apply_tradovate_orders_forensics(
    orders_csv_text: str, existing_trades: List[Dict[str, Any]]
) -> Tuple[List[Dict[str, Any]], int, str]:
    reader = csv.DictReader(io.StringIO(orders_csv_text.lstrip("\ufeff")))
    order_rows = list(reader)
    account = ""
    if order_rows:
        account = (order_rows[0].get("Account") or "").strip()

    brackets: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]] = []
    i = 0
    while i < len(order_rows):
        o = order_rows[i]
        if (o.get("Text") or "").strip() == "multibracket" and i + 2 < len(order_rows):
            o1, o2, o3 = order_rows[i], order_rows[i + 1], order_rows[i + 2]
            if (o2.get("B/S") or "").strip() != (o1.get("B/S") or "").strip() and (
                o3.get("B/S") or ""
            ).strip() == (o2.get("B/S") or "").strip():
                brackets.append((o1, o2, o3))
                i += 3
                continue
        brackets.append((o, None, None))
        i += 1

    used = set()
    matched = 0
    for t in existing_trades:
        if t.get("source") != "tradovate":
            continue
        want_bs = "Buy" if t["dir"] == "LONG" else "Sell"
        for bi, (o1, o2, o3) in enumerate(brackets):
            if bi in used:
                continue
            if (
                (o1.get("Status") or "").strip() == "Filled"
                and (o1.get("Contract") or "").strip() == t["contract"]
                and (o1.get("B/S") or "").strip() == want_bs
            ):
                o_ts = parse_flexible_dt(o1["Fill Time"])
                if (
                    o_ts.strftime("%Y-%m-%d") == t["session_date"]
                    and o_ts.strftime("%H:%M:%S") == t["entry_ts"]
                    and abs(float(o1["avgPrice"]) - t["entry_px"]) < 0.01
                ):
                    used.add(bi)
                    matched += 1
                    t["account"] = (o1.get("Account") or account).strip()
                    t["entry_type"] = (o1.get("Type") or "Limit").strip()
                    t["tp_px"] = float(o2["Limit Price"]) if (o2 and o2.get("Limit Price")) else None
                    t["sl_px"] = float(o3["Stop Price"]) if (o3 and o3.get("Stop Price")) else None

                    if o2 and (o2.get("Status") or "").strip() == "Filled":
                        t["exit_reason"] = "TP Limit"
                    elif o3 and (o3.get("Status") or "").strip() == "Filled" and t["sl_px"] is not None:
                        fill_sl = float(o3["avgPrice"])
                        _, _, pt_val = normalize_symbol(t["contract"])
                        slip_pts = round(
                            (fill_sl - t["sl_px"]) if t["dir"] == "LONG" else (t["sl_px"] - fill_sl),
                            4,
                        )
                        t["slip_pts"] = slip_pts
                        t["slip_usd"] = round(slip_pts * pt_val * t["qty"], 2)
                        if (t["dir"] == "LONG" and t["sl_px"] > t["entry_px"]) or (
                            t["dir"] == "SHORT" and t["sl_px"] < t["entry_px"]
                        ):
                            t["exit_reason"] = "Trailed Stop (Win)"
                        elif t["sl_px"] == t["entry_px"]:
                            t["exit_reason"] = "Breakeven Stop"
                        else:
                            t["exit_reason"] = "Stop Loss"
                    else:
                        t["exit_reason"] = "DOM Stop Trail"
                    break

    return existing_trades, matched, account
