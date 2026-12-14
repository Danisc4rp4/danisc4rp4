#!/usr/bin/env python3
"""
Deterministic Profit & Cycle Backtester for Monetise (`quant_core.py`).
Evaluates `services/monetise/app/quant_core.py` across realistic multi-regime 90-day
price series (oscillating blue-chips, US tech momentum, volatile crypto, dip & recovery)
using a realistic €10 T212 + €9 Kraken capital simulation.

Used by `ai/autonomous_loop.py` as an objective gate: any PR modifying `quant_core.py`
must NOT regress simulated net profit or completed profitable cycles.
"""
from __future__ import annotations

import json
import math
import pathlib
import sys
from typing import Any, Dict, List

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "services" / "monetise"))

from app.quant_core import (  # noqa: E402
    can_open_additional_lot,
    compute_entry_score,
    compute_target_sell_price,
    evaluate_trailing_take_profit,
    is_rebound_ready,
)


def _generate_scenarios() -> List[Dict[str, Any]]:
    """Deterministic multi-regime intraday/daily price paths (no network flakiness)."""
    scenarios: List[Dict[str, Any]] = []

    # 1. EU Blue-Chip Oscillating (like STLAM / INGA / ISP): +/- 1.8% waves
    eu_prices = [round(10.0 * (1.0 + 0.018 * math.sin(i * 0.42) + 0.006 * math.cos(i * 0.17)), 4) for i in range(180)]
    scenarios.append({"name": "eu_bluechip_oscillating", "prices": eu_prices, "fee_pct": 0.0, "lot_eur": 1.10, "min_drop_pct": 2.0})

    # 2. US Tech Momentum + Pullbacks (like INTC / AMD / NVDA): 0.15% FX fee
    us_prices = [round(50.0 * (1.0 + 0.0005 * i + 0.022 * math.sin(i * 0.35) - 0.01 * math.sin(i * 0.9)), 4) for i in range(180)]
    scenarios.append({"name": "us_tech_momentum", "prices": us_prices, "fee_pct": 0.15, "lot_eur": 1.10, "min_drop_pct": 2.0})

    # 3. EUR ETF Smooth Waves (like SMH / XNAS): smaller +/- 1.4% swings
    etf_prices = [round(25.0 * (1.0 + 0.014 * math.sin(i * 0.31) + 0.0003 * i), 4) for i in range(180)]
    scenarios.append({"name": "eur_etf_waves", "prices": etf_prices, "fee_pct": 0.0, "lot_eur": 1.25, "min_drop_pct": 2.0})

    # 4. Kraken Pro Crypto Volatile (like ADA / SUI / LINK): +/- 4.5% swings, 0.25% Maker fee
    crypto_prices = [round(2.0 * (1.0 + 0.045 * math.sin(i * 0.38) + 0.02 * math.cos(i * 0.85)), 4) for i in range(180)]
    scenarios.append({"name": "kraken_crypto_volatile", "prices": crypto_prices, "fee_pct": 0.25, "lot_eur": 2.60, "min_drop_pct": 4.0})

    return scenarios


def simulate_scenario(sc: Dict[str, Any], trail_drop_pct: float = 0.25) -> Dict[str, Any]:
    prices: List[float] = sc["prices"]
    fee_pct: float = sc["fee_pct"]
    lot_eur: float = sc["lot_eur"]
    min_drop_pct: float = sc["min_drop_pct"]
    fee_mult = 1.0 - (fee_pct / 100.0)

    cash = lot_eur * 3.0
    lots: List[Dict[str, float]] = []
    cycles = 0
    total_profit = 0.0

    for i in range(2, len(prices)):
        p = prices[i]
        prev = prices[i - 1]
        change_pct = ((p - prev) / prev * 100.0) if prev > 0 else 0.0

        # 1. Check Trailing Take-Profit on all open lots
        remaining_lots: List[Dict[str, float]] = []
        for lot in lots:
            exact_net = lot["qty"] * p * fee_mult
            tp = evaluate_trailing_take_profit(
                exact_net_eur=exact_net,
                start_eur=lot["cost_eur"],
                peak_net_eur=lot["peak_net_eur"],
                min_net_buffer_eur=0.015,
                trail_drop_pct=trail_drop_pct,
            )
            lot["peak_net_eur"] = tp["new_peak_net_eur"]
            if tp["should_sell"]:
                gain = exact_net - lot["cost_eur"]
                cash += exact_net
                total_profit += gain
                cycles += 1
            else:
                remaining_lots.append(lot)
        lots = remaining_lots

        # 2. Check BUY entry using real quant_core functions
        if cash >= lot_eur and len(lots) < 2:
            window = prices[max(0, i - 60) : i + 1]
            pct_rank = int(round(sum(1 for x in window if x <= p) / len(window) * 100))
            entries = [l["entry_price"] for l in lots]
            if (
                is_rebound_ready(change_pct, min_green_pct=0.10, max_chase_pct=4.5)
                and can_open_additional_lot(p, entries, min_drop_pct=min_drop_pct, max_lots_per_symbol=2)
            ):
                qty = (lot_eur * fee_mult) / p
                target_p = compute_target_sell_price(lot_eur, qty, exit_fee_pct=fee_pct)
                req_move = max(0.1, ((target_p - p) / p) * 100.0)
                score = compute_entry_score(
                    hits_90d=20,
                    percentile_90d=pct_rank,
                    day_change_pct=change_pct,
                    spread_pct=0.05,
                )
                if score > 0:
                    cash -= lot_eur
                    lots.append({"qty": qty, "entry_price": p, "cost_eur": lot_eur, "peak_net_eur": 0.0})

    return {
        "scenario": sc["name"],
        "cycles": cycles,
        "profit_eur": round(total_profit, 4),
        "open_lots_end": len(lots),
    }


def run_backtest(trail_drop_pct: float = 0.25) -> Dict[str, Any]:
    results = [simulate_scenario(sc, trail_drop_pct=trail_drop_pct) for sc in _generate_scenarios()]
    total_cycles = sum(r["cycles"] for r in results)
    total_profit = round(sum(r["profit_eur"] for r in results), 4)
    return {
        "trail_drop_pct": trail_drop_pct,
        "total_cycles": total_cycles,
        "total_profit_eur": total_profit,
        "scenarios": results,
    }


if __name__ == "__main__":
    print(json.dumps(run_backtest(), indent=2))
