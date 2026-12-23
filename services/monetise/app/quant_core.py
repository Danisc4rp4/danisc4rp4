"""Shared single-source-of-truth financial & statistical calculation engine
used across Wise FX (planner.py), Trading 212 Stocks (stocks.py), and Kraken Crypto (bitcoin.py).

Any bugfix or safety refinement made here automatically applies to ALL three asset classes.
"""

from __future__ import annotations

import json
import math
import os
import pathlib
from typing import Any, Dict, List

# Unrounded net profit buffer above real entry cost (including entry fee) required before selling.
# Prevents round(..., 2) break-even sells (e.g. €1.0351 rounding to €1.04) and clears bid-ask spread,
# guaranteeing at least +€0.01 REAL net profit on every closed cycle.
DEFAULT_MIN_NET_BUFFER_EUR = 0.01

STRATEGY_PARAMS_PATH = pathlib.Path(__file__).resolve().parent / "strategy_params.json"
STRATEGY_BOUNDS: Dict[str, Dict[str, tuple[float, float, float]]] = {
    # venue -> param -> (min_safe, max_safe, default)
    "t212": {
        "target_lot_eur": (1.02, 6.00, 6.00),
        "trail_drop_pct": (0.05, 0.80, 0.05),
        "universal_cent_drop_eur": (0.0, 0.10, 0.008),
        "min_green_pct": (0.05, 0.50, 0.10),
        "max_chase_pct": (2.0, 6.0, 4.0),
        "additional_lot_drop_pct": (1.5, 6.0, 2.0),
        "breakeven_exit_hours": (24.0, 720.0, 24.0),
        "stop_loss_pct": (1.5, 25.0, 10.0),
        "news_stop_loss_pct": (1.5, 15.0, 8.0),
    },
    "kraken": {
        "target_lot_eur": (2.30, 4.00, 2.90),
        "trail_drop_pct": (0.05, 0.80, 0.05),
        "universal_cent_drop_eur": (0.0, 0.10, 0.008),
        "min_green_pct": (0.05, 0.50, 0.10),
        "max_chase_pct": (2.0, 6.0, 4.5),
        "additional_lot_drop_pct": (2.0, 8.0, 4.0),
        "breakeven_exit_hours": (24.0, 720.0, 24.0),
        "stop_loss_pct": (2.0, 30.0, 10.0),
        "news_stop_loss_pct": (2.0, 15.0, 8.0),
    },
    "wise": {
        "target_lot_eur": (1.00, 3.00, 1.00),
        "trail_drop_pct": (0.05, 0.80, 0.05),
        "universal_cent_drop_eur": (0.0, 0.10, 0.008),
        "breakeven_exit_hours": (24.0, 720.0, 24.0),
        "stop_loss_pct": (1.5, 15.0, 10.0),
        "news_stop_loss_pct": (1.5, 10.0, 8.0),
    },
}


def load_strategy_params() -> Dict[str, Dict[str, float]]:
    """Load Gemma-tunable strategy parameters from strategy_params.json, strictly clamped to hard safety bounds."""
    raw: Dict[str, Any] = {}
    try:
        if STRATEGY_PARAMS_PATH.exists():
            raw = json.loads(STRATEGY_PARAMS_PATH.read_text(encoding="utf-8"))
    except Exception:
        raw = {}
    out: Dict[str, Dict[str, float]] = {}
    for venue, spec in STRATEGY_BOUNDS.items():
        v_raw = raw.get(venue) if isinstance(raw.get(venue), dict) else {}
        out[venue] = {}
        for key, (lo, hi, default) in spec.items():
            try:
                val = float(v_raw.get(key, default))
            except (TypeError, ValueError):
                val = default
            out[venue][key] = round(max(lo, min(hi, val)), 4)
    return out


def empirical_hit_stats(series: List[float], target: float, direction: str = "gte") -> Dict[str, Any]:
    if not series:
        return {
            "hits_90d": 0,
            "total_days": 0,
            "hit_rate_pct": 0,
            "est_days": None
        }
        return {
            "hits_90d": 0,
            "total_days": 0,
            "hit_rate_pct": 0,
            "est_days": None
        }
    """Count how many days in the 90-day real history actually reached `target`."""
    if not series:
        return {"hits_90d": 0, "total_days": 0, "hit_rate_pct": 0, "est_days": None}
    if direction == "lte":
        hits = sum(1 for v in series if v <= target)
    else:
        hits = sum(1 for v in series if v >= target)
    total = len(series)
    rate_pct = int(round((hits / total) * 100)) if total > 0 else 0
    est_days = max(1, int(round(total / max(1, hits)))) if hits > 0 else None
    return {
        "hits_90d": hits,
        "total_days": total,
        "hit_rate_pct": rate_pct,
        "est_days": est_days,
    }


def percentile_rank(series: List[float], value: float) -> int:
    """Return 0..100 percentile of `value` inside `series`."""
    if not series:
        return 50
    below = sum(1 for x in series if x <= value)
    return int(round((below / len(series)) * 100))


def compute_target_sell_price(
    start_eur: float,
    qty: float,
    exit_fee_pct: float = 0.0,
    exit_fixed_fee_eur: float = 0.0,
    min_net_buffer_eur: float = DEFAULT_MIN_NET_BUFFER_EUR,
) -> float:
    """Exact asset sell price needed to clear exit fees + spread and bank >= +€0.01 real net profit."""
    if qty <= 0:
        return 0.0
    fee_mult = max(0.01, 1.0 - (exit_fee_pct / 100.0))
    req_gross_eur = (start_eur + min_net_buffer_eur + exit_fixed_fee_eur) / fee_mult
    return req_gross_eur / qty


def is_sell_ready(
    exact_net_eur: float,
    start_eur: float,
    min_net_buffer_eur: float = DEFAULT_MIN_NET_BUFFER_EUR,
    broker_ppl_eur: float | None = None,
) -> bool:
    """Single bulletproof sell condition across all platforms (never triggers on round-up break-even!)."""
    if exact_net_eur < (start_eur + min_net_buffer_eur):
        return False
    if broker_ppl_eur is not None and broker_ppl_eur < 0.01:
        return False
    return True


def evaluate_trailing_take_profit(
    exact_net_eur: float,
    start_eur: float,
    peak_net_eur: float = 0.0,
    min_net_buffer_eur: float = DEFAULT_MIN_NET_BUFFER_EUR,
    trail_drop_pct: float = 0.25,
    broker_ppl_eur: float | None = None,
    hours_held: float = 0.0,
    breakeven_exit_hours: float = 0.0,
    stop_loss_pct: float = 0.0,
    news_stop_loss_pct: float = 0.0,
    news_score: float = 0.0,
    universal_cent_drop_eur: float = 0.0,
    last_net_eur: float | None = None,
) -> Dict[str, Any]:
    """Shared Trailing Take-Profit + Time-Stop Breakeven + Dual Smart Stop-Loss engine:
    - When `universal_cent_drop_eur > 0` (active dual 1% mode, switch at €0.00):
      * Ribasso in perdita (exact_net_eur <= start_eur): sell if exact_net_eur <= start_eur * 0.99 (-1% from buy).
      * Ribasso in guadagno (exact_net_eur > start_eur): track `drop_start` (price at start of consecutive descent);
        if price rises vs `last_net_eur` (zig-zag rebound), reset `drop_start = exact_net_eur`;
        sell if exact_net_eur <= drop_start * 0.99 (-1% consecutive drop).
    - Legacy fallback when `universal_cent_drop_eur == 0`: emergency/news stop-loss, breakeven time-stop, trail_drop_pct.
    """
    prev_peak = float(peak_net_eur or 0.0)

    # Active Dual Mode (switch at €0.00, configurable per profile via env vars):
    if universal_cent_drop_eur > 0 and start_eur > 0 and exact_net_eur > 0:
        loss_pct_cfg = float(os.getenv("LOSS_STOP_PCT", "1.0"))
        profit_gain_pct_cfg = float(os.getenv("PROFIT_TRAIL_GAIN_PCT", "20.0"))
        if exact_net_eur <= start_eur + 1e-9:
            # Ribasso in perdita: max(€0.01, loss_pct_cfg% of purchase cost)
            loss_drop = max(0.01, start_eur * (loss_pct_cfg / 100.0))
            loss_floor = max(0.0, start_eur - loss_drop)
            if exact_net_eur <= loss_floor + 1e-9:
                return {
                    "armed": False, "should_sell": True, "breakeven_exit": False, "stop_loss": True,
                    "new_peak_eur": round(exact_net_eur, 4), "new_peak_net_eur": round(exact_net_eur, 4),
                    "trailing_floor_eur": round(loss_floor, 4), "reason": "loss_drop_stop",
                }
            return {
                "armed": False, "should_sell": False, "breakeven_exit": False, "stop_loss": False,
                "new_peak_eur": round(exact_net_eur, 4), "new_peak_net_eur": round(exact_net_eur, 4),
                "trailing_floor_eur": round(loss_floor, 4), "reason": "waiting",
            }

        # Ribasso in guadagno (> €0.00): profit_gain_pct_cfg% of (peak_high - start_eur).
        # Arms ONLY once drop >= €0.01 so small gains have room to grow and it NEVER sells at €0.00!
        peak_high = max(prev_peak, exact_net_eur) if prev_peak > start_eur + 1e-9 else exact_net_eur
        peak_gain = max(0.0, peak_high - start_eur)
        profit_drop = peak_gain * (profit_gain_pct_cfg / 100.0)
        min_profit_exit = start_eur + 0.01
        raw_profit_floor = max(0.0, peak_high - profit_drop)
        profit_armed = profit_drop >= 0.01 - 1e-9
        profit_floor = max(min_profit_exit, raw_profit_floor)
        if profit_armed and exact_net_eur <= profit_floor + 1e-9 and exact_net_eur >= min_profit_exit - 1e-9:
            return {
                "armed": True, "should_sell": True, "breakeven_exit": False, "stop_loss": False,
                "new_peak_eur": round(peak_high, 4), "new_peak_net_eur": round(peak_high, 4),
                "trailing_floor_eur": round(profit_floor, 4), "reason": "trailing_trigger",
            }
        return {
            "armed": profit_armed, "should_sell": False, "breakeven_exit": False, "stop_loss": False,
            "new_peak_eur": round(peak_high, 4), "new_peak_net_eur": round(peak_high, 4),
            "trailing_floor_eur": round(profit_floor, 4),
            "reason": "trailing_up" if exact_net_eur >= peak_high - 1e-9 else "trailing_hold",
        }

    floor_eur = start_eur + min_net_buffer_eur
    in_profit = is_sell_ready(exact_net_eur, start_eur, min_net_buffer_eur, broker_ppl_eur)
    was_armed = prev_peak >= floor_eur

    if not in_profit:
        loss_pct = ((start_eur - exact_net_eur) / start_eur * 100.0) if start_eur > 0 else 0.0
        # 1. Emergency Stop-Loss (catastrophe protection)
        if stop_loss_pct > 0 and loss_pct >= stop_loss_pct:
            return {
                "armed": False, "should_sell": True, "breakeven_exit": False, "stop_loss": True,
                "new_peak_eur": round(prev_peak, 4), "new_peak_net_eur": round(prev_peak, 4),
                "trailing_floor_eur": round(start_eur * (1.0 - stop_loss_pct / 100.0), 4),
                "reason": "emergency_stop_loss",
            }
        # 2. News-Aware Stop-Loss (early exit on severe negative Gemma news <= -7)
        if news_stop_loss_pct > 0 and float(news_score) <= -7.0 and loss_pct >= news_stop_loss_pct:
            return {
                "armed": False, "should_sell": True, "breakeven_exit": False, "stop_loss": True,
                "new_peak_eur": round(prev_peak, 4), "new_peak_net_eur": round(prev_peak, 4),
                "trailing_floor_eur": round(start_eur * (1.0 - news_stop_loss_pct / 100.0), 4),
                "reason": "news_stop_loss",
            }
        # 3. Time-Stop Breakeven Exit: stagnant lot recovered to €0.00 net loss -> free capital!
        broker_ok = (broker_ppl_eur is None) or (broker_ppl_eur >= 0.0)
        if (
            breakeven_exit_hours > 0
            and hours_held >= breakeven_exit_hours
            and exact_net_eur >= start_eur
            and broker_ok
        ):
            return {
                "armed": False, "should_sell": True, "breakeven_exit": True, "stop_loss": False,
                "new_peak_eur": round(max(prev_peak, exact_net_eur), 4),
                "new_peak_net_eur": round(max(prev_peak, exact_net_eur), 4),
                "trailing_floor_eur": round(start_eur, 4), "reason": "breakeven_time_stop",
            }
        # If it was previously armed and dipped near floor, sell only if broker still confirms >= +€0.01
        if was_armed and broker_ppl_eur is not None and broker_ppl_eur >= 0.01 and exact_net_eur >= start_eur + 0.01:
            return {
                "armed": True, "should_sell": True, "breakeven_exit": False, "stop_loss": False,
                "new_peak_eur": round(prev_peak, 4), "new_peak_net_eur": round(prev_peak, 4),
                "trailing_floor_eur": round(floor_eur, 4), "reason": "floor_lock",
            }
        stop_floor = round(start_eur * (1.0 - stop_loss_pct / 100.0), 4) if stop_loss_pct > 0 else round(floor_eur, 4)
        return {
            "armed": False, "should_sell": False, "breakeven_exit": False, "stop_loss": False,
            "new_peak_eur": round(prev_peak, 4), "new_peak_net_eur": round(prev_peak, 4),
            "trailing_floor_eur": stop_floor, "reason": "waiting",
        }

    new_peak = max(prev_peak, exact_net_eur)
    trail_floor = max(floor_eur, new_peak * (1.0 - trail_drop_pct / 100.0))
    # If this is a brand-new high (or just armed), let the rally run!
    if exact_net_eur >= new_peak - 1e-6:
        return {
            "armed": True, "should_sell": False,
            "new_peak_eur": round(new_peak, 4), "new_peak_net_eur": round(new_peak, 4),
            "trailing_floor_eur": round(trail_floor, 4), "reason": "trailing_up",
        }

    # Check pullback from peak
    pullback_pct = ((new_peak - exact_net_eur) / new_peak) * 100.0 if new_peak > 0 else 0.0
    if pullback_pct >= trail_drop_pct or exact_net_eur <= trail_floor or (exact_net_eur <= floor_eur + 0.002 and exact_net_eur >= floor_eur):
        return {
            "armed": True, "should_sell": True,
            "new_peak_eur": round(new_peak, 4), "new_peak_net_eur": round(new_peak, 4),
            "trailing_floor_eur": round(trail_floor, 4), "reason": "trailing_trigger",
        }

    return {
        "armed": True, "should_sell": False,
        "new_peak_eur": round(new_peak, 4), "new_peak_net_eur": round(new_peak, 4),
        "trailing_floor_eur": round(trail_floor, 4), "reason": "trailing_hold",
    }


def compute_progress_pct(
    current_val: float,
    entry_val: float,
    target_val: float,
    inverse: bool = False,
) -> int:
    """Progress 0..99% from entry toward target (set inverse=True for descending EUR/CCY exit rates)."""
    if inverse:
        span = max(1e-9, entry_val - target_val)
        moved = entry_val - current_val
    else:
        span = max(1e-9, target_val - entry_val)
        moved = current_val - entry_val
    return int(max(0, min(99, round((moved / span) * 100))))


def is_rebound_ready(
    day_change_pct: float,
    min_green_pct: float = 0.10,
    max_chase_pct: float = 4.50,
) -> bool:
    """Anti-falling-knife guard: only allow entry when price is actively turning green
    (>= min_green_pct) and not already overextended (> max_chase_pct).
    """
    chg = float(day_change_pct or 0.0)
    return min_green_pct <= chg <= max_chase_pct


def can_open_additional_lot(
    live_price: float,
    existing_entry_prices: List[float],
    min_drop_pct: float = 2.0,
    max_lots_per_symbol: int = 2,
) -> bool:
    """Shared Multi-Lot Grid guard:
    - If no existing lots on this symbol: allowed (True).
    - If already at `max_lots_per_symbol`: blocked (False).
    - If live price is at least `min_drop_pct` BELOW the lowest existing lot's entry price:
      allowed (True) so we capture the rebound from the lower level as an independent lot!
    - If live price is near an existing lot's entry price: blocked (False) — reuse the existing lot instead.
    """
    if not existing_entry_prices:
        return True
    if len(existing_entry_prices) >= max_lots_per_symbol:
        return False
    lowest_entry = min(float(p) for p in existing_entry_prices if float(p) > 0)
    if lowest_entry <= 0 or live_price <= 0:
        return False
    drop_from_lowest_pct = ((lowest_entry - live_price) / lowest_entry) * 100.0
    return drop_from_lowest_pct >= float(min_drop_pct)


def compute_entry_score(
    hits_90d: int,
    percentile_90d: int,
    day_change_pct: float = 0.0,
    spread_pct: float = 0.0,
    news_score: float = 0.0,
) -> float:
    """Shared Dip + Active Rebound Momentum + Gemma News-Sentiment entry score.
    Strongly rewards verified assets actively rebounding in green (+0.1%..+4.0%)
    and boosts/penalizes using Gemma's Google News sentiment (-10..+10).
    """
    clamped_news = max(-10.0, min(10.0, float(news_score)))
    score = (hits_90d * 1.8) + ((100 - percentile_90d) * 0.7) - (spread_pct * 20.0) + (clamped_news * 3.0)
    if 0.10 <= day_change_pct <= 4.0:
        score += 25.0 + (day_change_pct * 25.0)
    elif day_change_pct <= 0.0:
        score += -25.0 + (day_change_pct * 30.0)
    return round(score, 2)


def compute_rolling_drawdown_bar(pnl_pct: float, threshold_pct: float) -> Dict[str, Any]:
    """Compute rolling drawdown bar (0..99%) that resets automatically after each confirmed hold check."""
    thr = max(0.1, float(threshold_pct))
    drawdown = max(0.0, -float(pnl_pct))
    checks_done = int(drawdown // thr)
    rem_drawdown = drawdown - (checks_done * thr)
    used_pct = int(max(0, min(99, round((rem_drawdown / thr) * 100))))
    return {
        "recalc_threshold_pct": thr,
        "recalc_checks_done": checks_done,
        "recalc_used_pct": used_pct,
    }


def test_empirical_hit_stats_empty_series():
    # Test with an empty series
    series = []
    target = 1.0
    direction = "gte"
    expected_result = {
        "hits_90d": 0,
        "total_days": 0,
        "hit_rate_pct": 0,
        "est_days": None
    }
    actual_result = empirical_hit_stats(series, target, direction)
    assert actual_result == expected_result
