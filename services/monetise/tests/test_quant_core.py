from app.quant_core import (
    can_open_additional_lot,
    compute_entry_score,
    compute_progress_pct,
    compute_rolling_drawdown_bar,
    compute_target_sell_price,
    empirical_hit_stats,
    evaluate_trailing_take_profit,
    is_rebound_ready,
    is_sell_ready,
    percentile_rank,
)


def test_is_sell_ready_blocks_breakeven_rounding():
    # €1.0351 would round to €1.04, but exact net gain is < €0.01 buffer -> MUST NOT SELL
    assert not is_sell_ready(1.0351, 1.03)
    assert not is_sell_ready(1.039, 1.03)
    # >= start + 0.01 passes
    assert is_sell_ready(1.041, 1.03)
    # Broker ppl check overrides if broker reports < €0.01
    assert not is_sell_ready(1.050, 1.03, broker_ppl_eur=0.00)
    assert is_sell_ready(1.050, 1.03, broker_ppl_eur=0.01)

def test_trailing_take_profit_never_sells_while_climbing():
    # Below floor -> not armed
    r0 = evaluate_trailing_take_profit(1.005, 1.00, 0.0)
    assert not r0["armed"] and not r0["should_sell"]

    # Crosses floor (+0.02) -> armed, holds while climbing
    r1 = evaluate_trailing_take_profit(1.020, 1.00, r0["new_peak_eur"])
    assert r1["armed"] and not r1["should_sell"]
    assert r1["new_peak_eur"] == 1.020

    # Keeps climbing to 1.050 -> still holds, raises peak
    r2 = evaluate_trailing_take_profit(1.050, 1.00, r1["new_peak_eur"])
    assert r2["armed"] and not r2["should_sell"]
    assert r2["new_peak_eur"] == 1.050

    # Small breath (-0.25% from 1.050 -> 1.0474) -> holds (< 0.50% pullback)
    r3 = evaluate_trailing_take_profit(1.0474, 1.00, r2["new_peak_eur"])
    assert r3["armed"] and not r3["should_sell"]

    # Reversal >= 0.50% from peak (1.050 -> 1.044) -> SELLS!
    r4 = evaluate_trailing_take_profit(1.044, 1.00, r2["new_peak_eur"])
    assert r4["armed"] and r4["should_sell"]


def test_trailing_take_profit_protects_minimum_profit_floor():
    # Peaked at 1.019, dips back to 1.016 (within 0.002 of 1.015 floor) -> SELLS to lock >= +€0.01!
    r = evaluate_trailing_take_profit(1.016, 1.00, 1.019)
    assert r["armed"] and r["should_sell"]


def test_trailing_take_profit_floor_lock():
    # Armati a 1.00, peak a 1.02, scende a 1.015 (floor) con broker che conferma +€0.01 -> SELLS!
    r = evaluate_trailing_take_profit(1.015, 1.00, 1.02)
    assert r["armed"] and r["should_sell"]


def test_anti_falling_knife_rebound_guard():
    assert not is_rebound_ready(-1.5)
    assert not is_rebound_ready(0.0)
    assert is_rebound_ready(0.25)
    assert is_rebound_ready(2.50)
    # Overextended spike blocked
    assert not is_rebound_ready(7.50)

    s_green = compute_entry_score(60, 15, day_change_pct=0.8)
    s_red = compute_entry_score(60, 15, day_change_pct=-0.8)
    assert s_green > s_red + 60


def test_news_sentiment_score_boost_and_clamping():
    base = compute_entry_score(40, 25, day_change_pct=0.6, news_score=0.0)
    bullish = compute_entry_score(40, 25, day_change_pct=0.6, news_score=8.0)
    bearish = compute_entry_score(40, 25, day_change_pct=0.6, news_score=-8.0)
    clamped_hi = compute_entry_score(40, 25, day_change_pct=0.6, news_score=99.0)
    assert bullish == round(base + 24.0, 2)
    assert bearish == round(base - 24.0, 2)
    assert clamped_hi == round(base + 30.0, 2)


def test_breakeven_time_stop_exit():
    # Held only 48h (< 120h) at breakeven -> HOLD (wait for real profit)
    r_young = evaluate_trailing_take_profit(1.002, 1.00, 0.0, hours_held=48.0, breakeven_exit_hours=120.0)
    assert not r_young["should_sell"]

    # Held 130h (>= 120h) but still at a loss -> NEVER sell at a loss
    r_loss = evaluate_trailing_take_profit(0.995, 1.00, 0.0, hours_held=130.0, breakeven_exit_hours=120.0)
    assert not r_loss["should_sell"]

    # Held 130h (>= 120h) and recovered to breakeven (>= 1.00) -> SELL to free capital!
    r_be = evaluate_trailing_take_profit(1.002, 1.00, 0.0, hours_held=130.0, breakeven_exit_hours=120.0)
    assert r_be["should_sell"] and r_be["reason"] == "breakeven_time_stop"


def test_dual_smart_stop_loss():
    # Normal -4% dip with neutral news -> HOLD
    r_hold = evaluate_trailing_take_profit(0.96, 1.00, 0.0, stop_loss_pct=10.0, news_stop_loss_pct=5.0, news_score=0.0)
    assert not r_hold["should_sell"]

    # -5.5% dip + severe negative Gemma news (-8) -> News Stop-Loss triggers!
    r_news = evaluate_trailing_take_profit(0.945, 1.00, 0.0, stop_loss_pct=10.0, news_stop_loss_pct=5.0, news_score=-8.0)
    assert r_news["should_sell"] and r_news["reason"] == "news_stop_loss"

    # -11% crash even with neutral news -> Emergency Stop-Loss triggers!
    r_em = evaluate_trailing_take_profit(0.89, 1.00, 0.0, stop_loss_pct=10.0, news_stop_loss_pct=5.0, news_score=0.0)
    assert r_em["should_sell"] and r_em["reason"] == "emergency_stop_loss"

def test_target_sell_price_and_progress_and_drawdown():
    tp_no_fee = compute_target_sell_price(1.00, 1.0, exit_fee_pct=0.0)
    assert tp_no_fee == 1.01
    tp_fee = compute_target_sell_price(1.00, 1.0, exit_fee_pct=0.25)
    assert tp_fee > 1.012

    assert compute_progress_pct(1.0075, 1.00, 1.015) == 50
    assert compute_progress_pct(1.59, 1.65, 1.59, inverse=True) == 99

    dd = compute_rolling_drawdown_bar(-1.16, threshold_pct=1.0)
    assert dd["recalc_checks_done"] == 1
    assert dd["recalc_used_pct"] == 16

    stats = empirical_hit_stats([1.0, 1.02, 1.05, 0.99], 1.02, "gte")
    assert stats["hits_90d"] == 2
    assert percentile_rank([10.0, 20.0, 30.0, 40.0], 20.0) == 50


def test_can_open_additional_lot_grid_rules():
    # No existing lot -> always allowed
    assert can_open_additional_lot(10.0, [], min_drop_pct=2.0, max_lots_per_symbol=2)
    # Near same price (9.90 vs 10.00 = -1.0% < 2.0%) -> reuse existing lot (False)
    assert not can_open_additional_lot(9.90, [10.0], min_drop_pct=2.0, max_lots_per_symbol=2)
    # Dropped significantly (9.50 vs 10.00 = -5.0% >= 2.0%) -> open independent lower lot (True!)
    assert can_open_additional_lot(9.50, [10.0], min_drop_pct=2.0, max_lots_per_symbol=2)
    # Already at max_lots_per_symbol=2 -> blocked (False)
    assert not can_open_additional_lot(8.00, [10.0, 9.50], min_drop_pct=2.0, max_lots_per_symbol=2)
    # Crypto requires >= 4.0% drop
    assert not can_open_additional_lot(9.70, [10.0], min_drop_pct=4.0, max_lots_per_symbol=2)
    assert can_open_additional_lot(9.50, [10.0], min_drop_pct=4.0, max_lots_per_symbol=2)

def test_universal_half_next_cent_stop():
    # Ribasso in perdita: -2% from purchase cost (min €0.01)
    # €3.00 lot -> -2% floor is €2.94; at €2.95 holds, at €2.94 sells!
    res_wait = evaluate_trailing_take_profit(
        start_eur=3.00, exact_net_eur=2.95, peak_net_eur=3.00,
        universal_cent_drop_eur=0.01,
    )
    assert not res_wait["should_sell"]
    assert not res_wait["armed"]
    assert res_wait["trailing_floor_eur"] == 2.94

    res_sell = evaluate_trailing_take_profit(
        start_eur=3.00, exact_net_eur=2.94, peak_net_eur=2.95,
        universal_cent_drop_eur=0.01, last_net_eur=2.95,
    )
    assert res_sell["should_sell"]
    assert res_sell["reason"] == "loss_drop_2pct"
    assert res_sell["trailing_floor_eur"] == 2.94


def test_proportional_10pct_profit_lock():
    # Ribasso in guadagno (> €0.00): -2% consecutive drop from start of descent, zig-zag rebound >= €0.01 resets!
    # 1. Bought €2.00, rises to €2.10 -> armed, drop_start = €2.10, floor = 2.10 - 0.042 = €2.058
    r1 = evaluate_trailing_take_profit(
        start_eur=2.00, exact_net_eur=2.10, peak_net_eur=2.00,
        universal_cent_drop_eur=0.01, last_net_eur=2.00,
    )
    assert r1["armed"] and not r1["should_sell"]
    assert r1["new_peak_eur"] == 2.10
    assert r1["trailing_floor_eur"] == 2.058

    # 2. Drops to €2.061 (-1.85% < 2%) -> holds, drop_start stays €2.10
    r2 = evaluate_trailing_take_profit(
        start_eur=2.00, exact_net_eur=2.061, peak_net_eur=r1["new_peak_eur"],
        universal_cent_drop_eur=0.01, last_net_eur=2.10,
    )
    assert r2["armed"] and not r2["should_sell"]
    assert r2["new_peak_eur"] == 2.10

    # 2b. Sub-cent jitter up (€2.061 -> €2.062, still €2.06!) -> does NOT reset drop_start!
    r2b = evaluate_trailing_take_profit(
        start_eur=2.00, exact_net_eur=2.062, peak_net_eur=r2["new_peak_eur"],
        universal_cent_drop_eur=0.01, last_net_eur=2.061,
    )
    assert r2b["armed"] and not r2b["should_sell"]
    assert r2b["new_peak_eur"] == 2.10

    # 3. Zig-zag tick UP by >= €0.01 (€2.062 -> €2.07) -> resets drop_start to €2.07, new floor = 2.07 - 0.0414 = €2.0286!
    r3 = evaluate_trailing_take_profit(
        start_eur=2.00, exact_net_eur=2.07, peak_net_eur=r2b["new_peak_eur"],
        universal_cent_drop_eur=0.01, last_net_eur=2.062,
    )
    assert r3["armed"] and not r3["should_sell"]
    assert r3["new_peak_eur"] == 2.07
    assert r3["trailing_floor_eur"] == 2.0286

    # 4. Drops to €2.04 (below old 2.058 floor, but above new 2.0286 floor!) -> still holds!
    r4 = evaluate_trailing_take_profit(
        start_eur=2.00, exact_net_eur=2.04, peak_net_eur=r3["new_peak_eur"],
        universal_cent_drop_eur=0.01, last_net_eur=2.07,
    )
    assert r4["armed"] and not r4["should_sell"]
    assert r4["new_peak_eur"] == 2.07

    # 5. Continues consecutive drop to €2.028 (<= €2.0286) -> SELLS!
    r5 = evaluate_trailing_take_profit(
        start_eur=2.00, exact_net_eur=2.028, peak_net_eur=r4["new_peak_eur"],
        universal_cent_drop_eur=0.01, last_net_eur=2.04,
    )
    assert r5["armed"] and r5["should_sell"]
    assert r5["reason"] == "trailing_trigger"
    assert r5["trailing_floor_eur"] == 2.0286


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
