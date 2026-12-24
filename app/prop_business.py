from typing import Any, Dict, List


PASSED_STATUSES = {"FUNDED", "PAYOUT_TAKEN"}
CLOSED_OR_PASSED = {"FUNDED", "PAYOUT_TAKEN", "BLOWN", "EXPIRED"}


def _compute_group_metrics(accounts: List[Dict[str, Any]]) -> Dict[str, Any]:
    accounts_bought = len(accounts)
    total_resets = sum(int(a.get("resets_count") or 0) for a in accounts)
    total_attempts = accounts_bought + total_resets

    eval_spend = round(sum(float(a.get("eval_cost_paid") or 0) for a in accounts), 2)
    reset_spend = round(sum(float(a.get("resets_cost") or 0) for a in accounts), 2)
    rebill_spend = round(sum(float(a.get("rebills_cost") or 0) for a in accounts), 2)
    activation_spend = round(sum(float(a.get("activation_fee_paid") or 0) for a in accounts), 2)
    total_invested = round(eval_spend + reset_spend + rebill_spend + activation_spend, 2)
    total_payouts = round(sum(float(a.get("payouts_received") or 0) for a in accounts), 2)
    net_profit = round(total_payouts - total_invested, 2)

    active_evals = sum(1 for a in accounts if a["status"] == "EVALUATION")
    funded_active = sum(1 for a in accounts if a["status"] == "FUNDED")
    payout_accounts = sum(1 for a in accounts if a["status"] == "PAYOUT_TAKEN" or float(a.get("payouts_received") or 0) > 0)
    passed_count = sum(1 for a in accounts if a["status"] in PASSED_STATUSES or float(a.get("payouts_received") or 0) > 0)
    blown_count = sum(1 for a in accounts if a["status"] in ("BLOWN", "EXPIRED"))
    resolved_attempts = passed_count + blown_count + total_resets

    roi_pct = round((net_profit / total_invested) * 100.0, 2) if total_invested > 0 else 0.0
    ev_per_account = round(net_profit / accounts_bought, 2) if accounts_bought > 0 else 0.0
    ev_per_attempt = round(net_profit / total_attempts, 2) if total_attempts > 0 else 0.0
    ev_per_dollar = round(net_profit / total_invested, 3) if total_invested > 0 else 0.0
    pass_rate_pct = round((passed_count / resolved_attempts) * 100.0, 1) if resolved_attempts > 0 else 0.0
    payout_rate_pct = round((payout_accounts / accounts_bought) * 100.0, 1) if accounts_bought > 0 else 0.0
    avg_cost_per_funded = round(total_invested / passed_count, 2) if passed_count > 0 else None
    avg_payout = round(total_payouts / payout_accounts, 2) if payout_accounts > 0 else None

    return {
        "accounts_bought": accounts_bought,
        "total_resets": total_resets,
        "total_attempts": total_attempts,
        "active_evals": active_evals,
        "funded_active": funded_active,
        "passed_count": passed_count,
        "payout_accounts": payout_accounts,
        "blown_count": blown_count,
        "eval_spend": eval_spend,
        "reset_spend": reset_spend,
        "rebill_spend": rebill_spend,
        "activation_spend": activation_spend,
        "total_invested": total_invested,
        "total_payouts": total_payouts,
        "net_profit": net_profit,
        "roi_pct": roi_pct,
        "ev_per_account": ev_per_account,
        "ev_per_attempt": ev_per_attempt,
        "ev_per_dollar": ev_per_dollar,
        "pass_rate_pct": pass_rate_pct,
        "payout_rate_pct": payout_rate_pct,
        "avg_cost_per_funded": avg_cost_per_funded,
        "avg_payout": avg_payout,
    }


def evaluate_plan_rule_alignment(
    plan: Dict[str, Any], settings: Dict[str, str]
) -> List[Dict[str, str]]:
    alerts: List[Dict[str, str]] = []
    user_stop = abs(float(settings.get("max_daily_loss", -600)))
    user_goal = float(settings.get("daily_profit_goal", 1200))

    dll = float(plan.get("daily_loss_limit") or 0)
    if dll > 0 and user_stop >= dll:
        alerts.append(
            {
                "level": "WARNING",
                "text": f"Your personal daily stop (-${user_stop:.0f}) meets/exceeds {plan['name']}'s Daily Loss Limit (-${dll:.0f}). Tighten daily stop to -${abs(plan.get('recommended_daily_stop', -dll + 50)):.0f} when trading this account.",
            }
        )
    elif dll > 0:
        alerts.append(
            {
                "level": "OK",
                "text": f"Personal daily stop (-${user_stop:.0f}) sits safely inside the -${dll:.0f} Daily Loss Limit.",
            }
        )

    cons = float(plan.get("consistency_pct") or 0)
    target = float(plan.get("profit_target") or 0)
    if cons > 0 and target > 0:
        max_best_day = round(target * (cons / 100.0), 2)
        if user_goal > max_best_day:
            alerts.append(
                {
                    "level": "WARNING",
                    "text": f"Your personal daily goal (+${user_goal:.0f}) exceeds {plan['name']}'s {cons:.0f}% consistency cap (+${max_best_day:.0f}/day). Cap eval days at +${plan.get('recommended_daily_goal', max_best_day - 50):.0f} to avoid raising the profit target.",
                }
            )
        else:
            alerts.append(
                {
                    "level": "OK",
                    "text": f"Personal daily goal (+${user_goal:.0f}) stays under the {cons:.0f}% consistency cap (+${max_best_day:.0f}/day).",
                }
            )

    return alerts


def build_prop_business_summary(
    plans: List[Dict[str, Any]],
    accounts: List[Dict[str, Any]],
    settings: Dict[str, str],
) -> Dict[str, Any]:
    plan_by_id = {p["id"]: p for p in plans}
    enriched_accounts: List[Dict[str, Any]] = []
    for a in accounts:
        p = plan_by_id.get(a["plan_id"], {})
        total_cost = round(
            float(a.get("eval_cost_paid") or 0)
            + float(a.get("resets_cost") or 0)
            + float(a.get("rebills_cost") or 0)
            + float(a.get("activation_fee_paid") or 0),
            2,
        )
        payouts = round(float(a.get("payouts_received") or 0), 2)
        net = round(payouts - total_cost, 2)
        enriched_accounts.append(
            {
                **a,
                "plan_name": p.get("name", "Unknown Plan"),
                "firm": p.get("firm", ""),
                "account_size": p.get("account_size", 0),
                "total_cost": total_cost,
                "net_return": net,
                "roi_pct": round((net / total_cost) * 100.0, 1) if total_cost > 0 else 0.0,
            }
        )

    portfolio = _compute_group_metrics(enriched_accounts)

    by_plan: List[Dict[str, Any]] = []
    for p in plans:
        p_accts = [a for a in enriched_accounts if a["plan_id"] == p["id"]]
        m = _compute_group_metrics(p_accts)
        max_best_day = (
            round(float(p["profit_target"]) * (float(p["consistency_pct"]) / 100.0), 2)
            if p.get("consistency_pct")
            else None
        )
        by_plan.append(
            {
                **p,
                "max_best_day": max_best_day,
                "metrics": m,
                "rule_alerts": evaluate_plan_rule_alignment(p, settings),
            }
        )

    return {
        "portfolio": portfolio,
        "plans": by_plan,
        "accounts": enriched_accounts,
    }
