"""Dedicated calculation engine for Monetise Crypto (Kraken Pro · All-In Sniper Mode).

All Kraken Pro financial math lives here so Crypto and Trade calculations
are strictly decoupled and exposed via their own API endpoints.

Sniper Mode (calibrated on historical Kraken Pro trades):
- Invests 100% of available Kraken EUR cash into 1 single verified crypto ONLY
  when the normalized Sniper Score (0..100) reaches CRYPTO_SNIPER_MIN_SCORE (default 80.0)
  and passes all anti-chop / liquidity / news quality gates.
"""

from __future__ import annotations

import math
import os
from typing import Any, Dict

from .quant_core import (
    DEFAULT_MIN_NET_BUFFER_EUR,
    compute_progress_pct,
    compute_rolling_drawdown_bar,
    compute_target_sell_price,
    empirical_hit_stats,
    evaluate_trailing_take_profit,
    is_sell_ready,
    load_strategy_params,
    percentile_rank,
)

CRYPTO_MAKER_FEE_PCT = 0.25
CRYPTO_TAKER_FEE_PCT = 0.40
CRYPTO_MAX_SLOTS = 1  # Single-shot All-In mode: 100% of Kraken EUR cash on 1 top crypto
CRYPTO_SNIPER_MIN_SCORE = float(os.getenv("CRYPTO_SNIPER_MIN_SCORE", "80.0"))
CRYPTO_MIN_REBOUND_PCT = float(os.getenv("CRYPTO_MIN_REBOUND_PCT", "1.50"))
CRYPTO_MAX_CHASE_PCT = float(os.getenv("CRYPTO_MAX_CHASE_PCT", "5.00"))
CRYPTO_MAX_SPREAD_PCT = float(os.getenv("CRYPTO_MAX_SPREAD_PCT", "0.10"))
CRYPTO_MIN_VOL_EUR_24H = float(os.getenv("CRYPTO_MIN_VOL_EUR_24H", "500000.0"))
CRYPTO_MIN_NEWS_SCORE = float(os.getenv("CRYPTO_MIN_NEWS_SCORE", "-2.0"))
CRYPTO_CASH_RESERVE_EUR = 0.10  # Keep €0.10 dust buffer so Kraken never rejects for rounding


def get_crypto_rules() -> Dict[str, Any]:
    """Return active Kraken Pro Sniper All-In calculation rules."""
    return {
        "venue": "kraken",
        "mode": "ALL_IN_SNIPER",
        "max_slots": CRYPTO_MAX_SLOTS,
        "capital_allocation_pct": 100,
        "sniper_min_score": CRYPTO_SNIPER_MIN_SCORE,
        "min_rebound_24h_pct": CRYPTO_MIN_REBOUND_PCT,
        "max_chase_24h_pct": CRYPTO_MAX_CHASE_PCT,
        "max_spread_pct": CRYPTO_MAX_SPREAD_PCT,
        "min_vol_eur_24h": CRYPTO_MIN_VOL_EUR_24H,
        "min_news_score": CRYPTO_MIN_NEWS_SCORE,
        "maker_fee_pct_per_leg": CRYPTO_MAKER_FEE_PCT,
        "taker_fee_pct_per_leg": CRYPTO_TAKER_FEE_PCT,
        "loss_stop_pct": float(os.getenv("LOSS_STOP_PCT", "1.0")),
        "profit_trail_gain_pct": float(os.getenv("PROFIT_TRAIL_GAIN_PCT", "20.0")),
    }


def compute_crypto_sniper_score(
    hits_90d: int,
    percentile_90d: int,
    day_change_pct: float = 0.0,
    spread_pct: float = 0.0,
    vol_eur_24h: float = 0.0,
    news_score: float = 0.0,
) -> Dict[str, Any]:
    """Normalized 0..100 Crypto Sniper Score calibrated on past Kraken Pro trade outcomes.

    Breakdown (max 100 points):
    - 90d Discount (0..25): rewards entries deep in the lower quartile of 90d price range.
    - Active Rebound 24h (0..30): 0 pts if < +1.0% or > +5.0% (cuts weak chop & FOMO);
      peaks at 30 pts for strong confirmed +2.0%..+3.5% rebounds.
    - 90d Hit History (0..20): frequency of reaching target in last 90 days.
    - Liquidity & Spread (0..15): rewards tight spread (<=0.05%) and deep EUR volume (>=€1M).
    - News Sentiment (0..10): penalizes bearish news cycles; rewards neutral/bullish news.
    """
    pct = max(0, min(100, int(percentile_90d)))
    discount_pts = round(((100 - pct) / 100.0) * 25.0, 2)

    chg = float(day_change_pct or 0.0)
    if chg < 1.0 or chg > CRYPTO_MAX_CHASE_PCT:
        rebound_pts = 0.0
    elif chg <= 2.5:
        # Linearly rises from 15 pts at +1.0% to 30 pts at +2.5%
        rebound_pts = round(15.0 + ((chg - 1.0) / 1.5) * 15.0, 2)
    elif chg <= 3.5:
        rebound_pts = 30.0
    else:
        # Gently tapers from 30 pts at +3.5% to 20 pts at +5.0%
        rebound_pts = round(30.0 - ((chg - 3.5) / max(0.1, CRYPTO_MAX_CHASE_PCT - 3.5)) * 10.0, 2)

    hits_pts = round(min(20.0, (max(0, int(hits_90d)) / 90.0) * 20.0), 2)

    sp = max(0.0, float(spread_pct or 0.0))
    spread_sub = max(0.0, 9.0 * (1.0 - min(1.0, sp / 0.15)))
    vol = max(0.0, float(vol_eur_24h or 0.0))
    vol_sub = 6.0 if vol >= 1_000_000 else (4.0 if vol >= 500_000 else (2.0 if vol >= 100_000 else 0.0))
    quality_pts = round(spread_sub + vol_sub, 2)

    ns = max(-10.0, min(10.0, float(news_score or 0.0)))
    if ns <= -5.0:
        news_pts = 0.0
    else:
        # Maps -5..+10 linearly to 0..10
        news_pts = round(((ns + 5.0) / 15.0) * 10.0, 2)

    total = round(min(100.0, discount_pts + rebound_pts + hits_pts + quality_pts + news_pts), 2)
    return {
        "score": total,
        "min_score": CRYPTO_SNIPER_MIN_SCORE,
        "breakdown": {
            "discount_90d": discount_pts,
            "rebound_24h": rebound_pts,
            "hits_90d": hits_pts,
            "quality_liquidity": quality_pts,
            "news_sentiment": news_pts,
        },
    }


def is_crypto_sniper_ready(
    sniper_score: float,
    has_hist: bool,
    vol_eur_24h: float,
    spread_pct: float,
    day_change_pct: float,
    hits_90d: int,
    news_score: float,
) -> bool:
    """Strict All-In Sniper entry gate for Kraken Pro."""
    return (
        bool(has_hist)
        and float(sniper_score) >= CRYPTO_SNIPER_MIN_SCORE
        and float(vol_eur_24h) >= CRYPTO_MIN_VOL_EUR_24H
        and float(spread_pct) <= CRYPTO_MAX_SPREAD_PCT
        and CRYPTO_MIN_REBOUND_PCT <= float(day_change_pct) <= CRYPTO_MAX_CHASE_PCT
        and int(hits_90d) >= 45
        and float(news_score) >= CRYPTO_MIN_NEWS_SCORE
    )


def compute_crypto_all_in_order(
    cash_eur: float,
    bid_price: float,
    ordermin: float,
    lot_decimals: int = 4,
    min_eur: float = 1.0,
) -> Dict[str, Any]:
    """Compute 100% all-in Kraken Maker LIMIT buy order quantity and cost."""
    avail = round(max(0.0, float(cash_eur) - CRYPTO_CASH_RESERVE_EUR), 4)
    if avail <= 0 or bid_price <= 0:
        return {"ok": False, "reason": "Cash EUR insufficiente", "vol": 0.0, "est_cost_eur": 0.0}
    min_required = max(float(min_eur) * 1.03, float(ordermin) * bid_price * 1.02)
    if avail < min_required:
        return {
            "ok": False,
            "reason": f"Cash €{avail:.2f} sotto minimo coppia €{min_required:.2f}",
            "vol": 0.0,
            "est_cost_eur": 0.0,
        }
    factor = 10 ** min(8, int(lot_decimals))
    # Floor to never exceed available Kraken EUR cash
    vol = math.floor(((avail / bid_price) * factor) + 1e-9) / factor
    if vol < float(ordermin):
        return {"ok": False, "reason": "Quantità sotto ordermin Kraken", "vol": 0.0, "est_cost_eur": 0.0}
    est_cost = round(vol * bid_price, 2)
    return {"ok": True, "vol": vol, "est_cost_eur": est_cost, "avail_eur": round(avail, 2)}


def compute_crypto_target_sell_price(
    entry_price: float,
    lot_eur: float,
    fee_pct_per_leg: float = CRYPTO_MAKER_FEE_PCT,
    min_net_buffer_eur: float = DEFAULT_MIN_NET_BUFFER_EUR,
) -> float:
    """Target unit sell price on Kraken Pro after round-trip Maker fees."""
    fee_mult = max(0.01, 1.0 - (fee_pct_per_leg / 100.0))
    qty = (lot_eur * fee_mult) / max(1e-9, entry_price)
    return compute_target_sell_price(
        start_eur=lot_eur,
        qty=qty,
        exit_fee_pct=fee_pct_per_leg,
        min_net_buffer_eur=min_net_buffer_eur,
    )


def evaluate_crypto_exit(
    exact_net_eur: float,
    start_eur: float,
    prev_peak_eur: float = 0.0,
    prev_net_eur: float | None = None,
    hours_held: float = 0.0,
    news_score: float = 0.0,
) -> Dict[str, Any]:
    """Evaluate Kraken Pro exit rules (loss stop & profit gain trailing stop)."""
    params = load_strategy_params()["kraken"]
    return evaluate_trailing_take_profit(
        exact_net_eur=exact_net_eur,
        start_eur=start_eur,
        peak_net_eur=prev_peak_eur,
        last_net_eur=prev_net_eur,
        broker_ppl_eur=None,
        trail_drop_pct=params["trail_drop_pct"],
        min_net_buffer_eur=DEFAULT_MIN_NET_BUFFER_EUR,
        universal_cent_drop_eur=params["universal_cent_drop_eur"],
        hours_held=hours_held,
        breakeven_exit_hours=params["breakeven_exit_hours"],
        stop_loss_pct=params["stop_loss_pct"],
        news_score=news_score,
        news_stop_loss_pct=params["news_stop_loss_pct"],
    )


def calculate_crypto_simulation(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Pure stateless calculator for POST /api/monetise/calc/crypto."""
    entry_price = max(1e-9, float(payload.get("entry_price") or 100.0))
    live_price = max(1e-9, float(payload.get("live_price") or entry_price))
    cash_eur = max(1.0, float(payload.get("cash_eur") or payload.get("lot_eur") or 15.0))
    prev_peak_eur = float(payload.get("prev_peak_eur") or 0.0)
    buy_fee_pct = float(payload.get("buy_fee_pct") or CRYPTO_MAKER_FEE_PCT)
    sell_fee_pct = float(payload.get("sell_fee_pct") or CRYPTO_MAKER_FEE_PCT)

    buy_fee_eur = round(cash_eur * (buy_fee_pct / 100.0), 4)
    net_invested = max(0.01, cash_eur - buy_fee_eur)
    qty = net_invested / entry_price
    gross_now_eur = qty * live_price
    sell_fee_eur = round(gross_now_eur * (sell_fee_pct / 100.0), 4)
    exact_net_eur = round(gross_now_eur - sell_fee_eur, 4)

    target_price = compute_crypto_target_sell_price(entry_price, cash_eur, fee_pct_per_leg=sell_fee_pct)
    sniper = compute_crypto_sniper_score(
        hits_90d=int(payload.get("hits_90d") or 0),
        percentile_90d=int(payload.get("percentile_90d") or 50),
        day_change_pct=float(payload.get("day_change_pct") or 0.0),
        spread_pct=float(payload.get("spread_pct") or 0.0),
        vol_eur_24h=float(payload.get("vol_eur_24h") or 0.0),
        news_score=float(payload.get("news_score") or 0.0),
    )
    ready = is_crypto_sniper_ready(
        sniper_score=sniper["score"],
        has_hist=bool(payload.get("has_hist", True)),
        vol_eur_24h=float(payload.get("vol_eur_24h") or 0.0),
        spread_pct=float(payload.get("spread_pct") or 0.0),
        day_change_pct=float(payload.get("day_change_pct") or 0.0),
        hits_90d=int(payload.get("hits_90d") or 0),
        news_score=float(payload.get("news_score") or 0.0),
    )
    exit_eval = evaluate_crypto_exit(
        exact_net_eur=exact_net_eur,
        start_eur=cash_eur,
        prev_peak_eur=prev_peak_eur,
        news_score=float(payload.get("news_score") or 0.0),
    )
    return {
        "venue": "kraken",
        "mode": "ALL_IN_SNIPER",
        "cash_eur": round(cash_eur, 3),
        "buy_fee_eur": round(buy_fee_eur, 3),
        "sell_fee_eur": round(sell_fee_eur, 3),
        "exact_net_eur": round(exact_net_eur, 3),
        "net_pnl_eur": round(exact_net_eur - cash_eur, 3),
        "target_sell_price": round(target_price, 6),
        "sniper_score": sniper["score"],
        "sniper_min_score": sniper["min_score"],
        "sniper_ready": ready,
        "sniper_breakdown": sniper["breakdown"],
        "exit_evaluation": exit_eval,
        "rules": get_crypto_rules(),
    }


__all__ = [
    "CRYPTO_MAKER_FEE_PCT",
    "CRYPTO_TAKER_FEE_PCT",
    "CRYPTO_MAX_SLOTS",
    "CRYPTO_SNIPER_MIN_SCORE",
    "CRYPTO_MIN_REBOUND_PCT",
    "CRYPTO_MAX_CHASE_PCT",
    "CRYPTO_MAX_SPREAD_PCT",
    "CRYPTO_MIN_VOL_EUR_24H",
    "CRYPTO_MIN_NEWS_SCORE",
    "CRYPTO_CASH_RESERVE_EUR",
    "get_crypto_rules",
    "compute_crypto_sniper_score",
    "is_crypto_sniper_ready",
    "compute_crypto_all_in_order",
    "compute_crypto_target_sell_price",
    "evaluate_crypto_exit",
    "calculate_crypto_simulation",
    "compute_progress_pct",
    "compute_rolling_drawdown_bar",
    "empirical_hit_stats",
    "is_sell_ready",
    "load_strategy_params",
    "percentile_rank",
]
