from datetime import datetime
from typing import Any, Dict, List


TOLERANCE_BY_ROOT = {
    "ES": 1.50,
    "NQ": 5.00,
    "NG": 0.025,
    "GC": 2.50,
    "CL": 0.15,
    "YM": 15.0,
    "RTY": 1.50,
}


def compute_concurrency(trades: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def to_sec(t: Dict[str, Any], key: str) -> int:
        dt = datetime.strptime(f"{t['session_date']} {t[key]}", "%Y-%m-%d %H:%M:%S")
        return int(dt.timestamp())

    ordered = sorted(trades, key=lambda x: (to_sec(x, "entry_ts"), x.get("id", 0)))
    for t in ordered:
        t_start = to_sec(t, "entry_ts")
        conc = 0
        for other in ordered:
            if other is t:
                continue
            o_start = to_sec(other, "entry_ts")
            o_end = to_sec(other, "exit_ts")
            if o_start <= t_start < o_end:
                conc += 1
        t["concurrent_open"] = conc
    return ordered


def match_levels_for_trade(
    trade: Dict[str, Any], levels: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    root = trade["root_sym"]
    tol = TOLERANCE_BY_ROOT.get(root, 2.0)
    return [
        lvl
        for lvl in levels
        if lvl["symbol"] == root and abs(lvl["price"] - trade["entry_px"]) <= tol
    ]


def evaluate_session_audit(
    trades: List[Dict[str, Any]],
    levels: List[Dict[str, Any]],
    settings: Dict[str, str],
) -> Dict[str, Any]:
    max_daily_loss = float(settings.get("max_daily_loss", -600))
    daily_goal = float(settings.get("daily_profit_goal", 1200))
    max_consec_loss = int(settings.get("max_consecutive_losses", 3))
    micro_unlock_pnl = float(settings.get("micro_unlock_pnl", 200))

    ordered = compute_concurrency(trades)
    cum_pnl = 0.0
    min_cum = 0.0
    max_cum = 0.0
    cur_loss_streak = 0
    max_loss_streak = 0
    mini_before_unlock: List[int] = []
    traded_after_goal: List[int] = []
    traded_after_max_loss: List[int] = []
    goal_hit = False
    loss_limit_hit = False

    for idx, t in enumerate(ordered, 1):
        if goal_hit:
            traded_after_goal.append(idx)
        if loss_limit_hit:
            traded_after_max_loss.append(idx)

        if not t["is_micro"] and cum_pnl < micro_unlock_pnl:
            mini_before_unlock.append(idx)

        cum_pnl = round(cum_pnl + t["net_pnl"], 2)
        min_cum = min(min_cum, cum_pnl)
        max_cum = max(max_cum, cum_pnl)

        if cum_pnl >= daily_goal:
            goal_hit = True
        if cum_pnl <= max_daily_loss:
            loss_limit_hit = True

        if t["net_pnl"] < 0:
            cur_loss_streak += 1
            max_loss_streak = max(max_loss_streak, cur_loss_streak)
        else:
            cur_loss_streak = 0

    with_stops = sum(
        1 for t in ordered if t.get("sl_px") is not None or "DOM" in t.get("exit_reason", "")
    )
    concurrent_count = sum(1 for t in ordered if t.get("concurrent_open", 0) > 0)
    market_entries = sum(1 for t in ordered if t.get("entry_type") == "Market")
    trailed_wins = sum(
        1
        for t in ordered
        if "Trailed" in t.get("exit_reason", "") or "DOM" in t.get("exit_reason", "")
    )
    slip_total = round(sum(t.get("slip_usd", 0.0) for t in ordered), 2)
    slip_count = sum(1 for t in ordered if t.get("slip_usd", 0.0) < 0)

    # Level confluence stats
    at_level_count = 0
    multi_pillar_count = 0
    for t in ordered:
        m = match_levels_for_trade(t, levels)
        if m:
            at_level_count += 1
        if len({x["pillar"] for x in m}) >= 2:
            multi_pillar_count += 1

    rules = [
        {
            "id": "micro_gate",
            "title": f"Micros-First Gate (Minis unlocked at +${micro_unlock_pnl:.0f} Net)",
            "status": "VIOLATION" if mini_before_unlock else "PASS",
            "finding": (
                f"{len(mini_before_unlock)} Mini trades executed while Net P&L was below +${micro_unlock_pnl:.0f} (starting with Trade #{mini_before_unlock[0]})."
                if mini_before_unlock
                else f"100% compliant — all early trades stayed in Micros until +${micro_unlock_pnl:.0f}."
            ),
            "advice": "Start every session with MES/MNQ/MNG/MGC until your realized buffer clears +$200, then step up to Minis.",
        },
        {
            "id": "daily_guardrails",
            "title": f"Daily Stop (-${abs(max_daily_loss):.0f}) & Profit Goal (+${daily_goal:.0f}) [Rule #7 & #8]",
            "status": (
                "WARNING"
                if (traded_after_goal or traded_after_max_loss)
                else "PASS"
            ),
            "finding": f"Session Net: ${cum_pnl:+,.2f} · Intraday Low: ${min_cum:+,.2f} · Peak: ${max_cum:+,.2f}.",
            "advice": (
                "You kept trading after hitting your daily limit—lock the platform immediately once goal or max loss hits."
                if (traded_after_goal or traded_after_max_loss)
                else "Respecting daily bounds keeps equity curves smooth and protects prop consistency."
            ),
        },
        {
            "id": "consec_loss",
            "title": f"{max_consec_loss}-Consecutive Loss Pause & Tilt Guard [Rule #5 & #13]",
            "status": "WARNING" if (max_loss_streak >= max_consec_loss or market_entries > 0) else "PASS",
            "finding": f"Max consecutive loss streak: {max_loss_streak}. Market-order entries: {market_entries}.",
            "advice": (
                "After 3 consecutive stops, enforce a mandatory 5-minute walk-away before placing another Limit order."
                if max_loss_streak >= max_consec_loss
                else "Clean streak control—no 3-loss tilt spiral detected."
            ),
        },
        {
            "id": "rule_2_averaging",
            "title": "WSGTA Rule #2 · Never Average / Add to Open Risk",
            "status": "VIOLATION" if concurrent_count > 0 else "PASS",
            "finding": f"{concurrent_count} entries were opened while another position was still active.",
            "advice": "Enter full planned size at the confirmed level retest instead of scaling into adverse ticks.",
        },
        {
            "id": "rule_1_4_stops",
            "title": "WSGTA Rules #1 & #4 · Stop Orders & Profit Trailing",
            "status": "PASS" if with_stops == len(ordered) else "WARNING",
            "finding": f"{with_stops}/{len(ordered)} trades had active stops; {trailed_wins} trailed into profit. Stop slippage: ${slip_total:+,.2f} ({slip_count} events).",
            "advice": "Your stop-trailing execution is a core edge—keep bracket automation 100% active.",
        },
    ]

    return {
        "trade_count": len(ordered),
        "net_pnl": cum_pnl,
        "gross_pnl": round(sum(t["gross_pnl"] for t in ordered), 2),
        "total_fees": round(sum(t["fee"] for t in ordered), 2),
        "slip_total": slip_total,
        "slip_count": slip_count,
        "win_count": sum(1 for t in ordered if t["net_pnl"] >= 0),
        "loss_count": sum(1 for t in ordered if t["net_pnl"] < 0),
        "at_level_count": at_level_count,
        "multi_pillar_count": multi_pillar_count,
        "rules": rules,
    }
