"""Dedicated calculation engine for Monetise Trade (Trading 212: EU, USA, China).

All Trading 212 financial math lives here so Trade and Crypto calculations
are strictly decoupled and exposed via their own API endpoints.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List

from .quant_core import (
    DEFAULT_MIN_NET_BUFFER_EUR,
    can_open_additional_lot,
    compute_entry_score,
    compute_progress_pct,
    compute_rolling_drawdown_bar,
    compute_target_sell_price,
    empirical_hit_stats,
    evaluate_trailing_take_profit,
    is_rebound_ready,
    is_sell_ready,
    load_strategy_params,
    percentile_rank,
)

TRADE_REGION_BUDGET_PCT: Dict[str, float] = {
    "eu": 0.40,
    "usa": 0.40,
    "china": 0.20,
}

TRADE_CATEGORY_FX_FEE_PCT: Dict[str, float] = {
    "stocks": 0.0,
    "commodities": 0.0,
    "etfs": 0.0,
    "us_stocks": 0.15,
    "china": 0.15,
    "china_etfs": 0.0,
}

TRADE_CATEGORY_REGION: Dict[str, str] = {
    "stocks": "eu",
    "commodities": "eu",
    "etfs": "eu",
    "us_stocks": "usa",
    "china": "china",
    "china_etfs": "china",
}


def get_trade_rules() -> Dict[str, Any]:
    """Return active Trading 212 calculation parameters and regional budget split."""
    params = load_strategy_params()["t212"]
    return {
        "venue": "t212",
        "loss_stop_pct": float(os.getenv("LOSS_STOP_PCT", "1.0")),
        "profit_trail_gain_pct": float(os.getenv("PROFIT_TRAIL_GAIN_PCT", "20.0")),
        "target_lot_eur": float(params["target_lot_eur"]),
        "min_green_pct": float(params["min_green_pct"]),
        "max_chase_pct": float(params["max_chase_pct"]),
        "additional_lot_drop_pct": float(params["additional_lot_drop_pct"]),
        "region_budget_pct": {k: int(round(v * 100)) for k, v in TRADE_REGION_BUDGET_PCT.items()},
        "fx_fee_pct_by_category": dict(TRADE_CATEGORY_FX_FEE_PCT),
    }


def compute_trade_target_sell_price(
    entry_price: float,
    lot_eur: float,
    category: str = "stocks",
    min_net_buffer_eur: float = DEFAULT_MIN_NET_BUFFER_EUR,
) -> float:
    """Target unit sell price on Trading 212 accounting for 0% (EUR) or 0.15% (USD) FX fee."""
    fx_fee = TRADE_CATEGORY_FX_FEE_PCT.get(category, 0.0)
    fee_mult = max(0.01, 1.0 - (fx_fee / 100.0))
    qty = (lot_eur * fee_mult) / max(1e-9, entry_price)
    return compute_target_sell_price(
        start_eur=lot_eur,
        qty=qty,
        exit_fee_pct=fx_fee,
        min_net_buffer_eur=min_net_buffer_eur,
    )


def compute_trade_entry_score(
    hits_90d: int,
    percentile_90d: int,
    day_change_pct: float = 0.0,
    spread_pct: float = 0.0,
    news_score: float = 0.0,
) -> float:
    """Entry score for Trading 212 stocks/ETFs/commodities."""
    return compute_entry_score(
        hits_90d=hits_90d,
        percentile_90d=percentile_90d,
        day_change_pct=day_change_pct,
        spread_pct=spread_pct,
        news_score=news_score,
    )


def evaluate_trade_exit(
    exact_net_eur: float,
    start_eur: float,
    prev_peak_eur: float = 0.0,
    prev_net_eur: float | None = None,
    broker_ppl_eur: float | None = None,
    hours_held: float = 0.0,
    news_score: float = 0.0,
) -> Dict[str, Any]:
    """Evaluate Trading 212 exit rules (loss stop & profit gain trailing stop)."""
    params = load_strategy_params()["t212"]
    return evaluate_trailing_take_profit(
        exact_net_eur=exact_net_eur,
        start_eur=start_eur,
        peak_net_eur=prev_peak_eur,
        last_net_eur=prev_net_eur,
        broker_ppl_eur=broker_ppl_eur,
        trail_drop_pct=params["trail_drop_pct"],
        min_net_buffer_eur=DEFAULT_MIN_NET_BUFFER_EUR,
        universal_cent_drop_eur=params["universal_cent_drop_eur"],
        hours_held=hours_held,
        breakeven_exit_hours=params["breakeven_exit_hours"],
        stop_loss_pct=params["stop_loss_pct"],
        news_score=news_score,
        news_stop_loss_pct=params["news_stop_loss_pct"],
    )


def compute_trade_region_budgets(
    live_slots: List[Dict[str, Any]],
    total_eur: float | None = None,
    cash_eur: float | None = None,
) -> Dict[str, Dict[str, Any]]:
    """Compute dynamic 40% EU / 40% USA / 20% China budget caps on total Trading 212 equity."""
    invested_by_reg: Dict[str, float] = {"eu": 0.0, "usa": 0.0, "china": 0.0}
    slots_by_reg: Dict[str, int] = {"eu": 0, "usa": 0, "china": 0}
    for s in live_slots:
        cat = str(s.get("category") or "stocks")
        reg = TRADE_CATEGORY_REGION.get(cat, "eu")
        invested_by_reg[reg] = invested_by_reg.get(reg, 0.0) + float(s.get("start_eur") or 0.0)
        slots_by_reg[reg] = slots_by_reg.get(reg, 0) + 1
    total_invested = sum(invested_by_reg.values())
    if total_eur is not None and float(total_eur) > 0:
        equity = float(total_eur)
    else:
        equity = float(cash_eur or 0.0) + total_invested
    out: Dict[str, Dict[str, Any]] = {}
    for reg, pct_frac in TRADE_REGION_BUDGET_PCT.items():
        cap = round(equity * pct_frac, 3)
        inv = round(invested_by_reg.get(reg, 0.0), 3)
        rem = round(max(0.0, cap - inv), 3)
        used_pct = round(min(100.0, (inv / cap) * 100.0), 1) if cap > 0 else 0.0
        out[reg] = {
            "region": reg,
            "pct": int(round(pct_frac * 100)),
            "equity_eur": round(equity, 3),
            "cap_eur": cap,
            "invested_eur": inv,
            "remaining_eur": rem,
            "used_pct": used_pct,
            "open_slots": slots_by_reg.get(reg, 0),
        }
    return out


def calculate_trade_simulation(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Pure stateless calculator for POST /api/monetise/calc/trade."""
    category = str(payload.get("category") or "stocks")
    fx_fee_pct = TRADE_CATEGORY_FX_FEE_PCT.get(category, 0.0)
    entry_price = max(1e-6, float(payload.get("entry_price") or 10.0))
    live_price = max(1e-6, float(payload.get("live_price") or entry_price))
    lot_eur = max(1.0, float(payload.get("lot_eur") or load_strategy_params()["t212"]["target_lot_eur"]))
    prev_peak_eur = float(payload.get("prev_peak_eur") or 0.0)

    buy_fee_eur = round(lot_eur * (fx_fee_pct / 100.0), 4)
    net_invested = max(0.01, lot_eur - buy_fee_eur)
    shares = net_invested / entry_price
    gross_now_eur = shares * live_price
    sell_fee_eur = round(gross_now_eur * (fx_fee_pct / 100.0), 4)
    exact_net_eur = round(gross_now_eur - sell_fee_eur, 4)

    target_price = compute_trade_target_sell_price(entry_price, lot_eur, category=category)
    exit_eval = evaluate_trade_exit(
        exact_net_eur=exact_net_eur,
        start_eur=lot_eur,
        prev_peak_eur=prev_peak_eur,
        news_score=float(payload.get("news_score") or 0.0),
    )
    score = compute_trade_entry_score(
        hits_90d=int(payload.get("hits_90d") or 0),
        percentile_90d=int(payload.get("percentile_90d") or 50),
        day_change_pct=float(payload.get("day_change_pct") or 0.0),
        spread_pct=float(payload.get("spread_pct") or 0.0),
        news_score=float(payload.get("news_score") or 0.0),
    )
    return {
        "venue": "t212",
        "category": category,
        "region": TRADE_CATEGORY_REGION.get(category, "eu"),
        "fx_fee_pct_per_leg": fx_fee_pct,
        "lot_eur": round(lot_eur, 3),
        "buy_fee_eur": round(buy_fee_eur, 3),
        "sell_fee_eur": round(sell_fee_eur, 3),
        "exact_net_eur": round(exact_net_eur, 3),
        "net_pnl_eur": round(exact_net_eur - lot_eur, 3),
        "target_sell_price": round(target_price, 4),
        "entry_score": score,
        "exit_evaluation": exit_eval,
        "rules": get_trade_rules(),
    }


__all__ = [
    "TRADE_REGION_BUDGET_PCT",
    "TRADE_CATEGORY_FX_FEE_PCT",
    "TRADE_CATEGORY_REGION",
    "get_trade_rules",
    "compute_trade_target_sell_price",
    "compute_trade_entry_score",
    "evaluate_trade_exit",
    "compute_trade_region_budgets",
    "calculate_trade_simulation",
    "can_open_additional_lot",
    "compute_progress_pct",
    "compute_rolling_drawdown_bar",
    "empirical_hit_stats",
    "is_rebound_ready",
    "is_sell_ready",
    "load_strategy_params",
    "percentile_rank",
]
