"""Unit tests for separated Trade (trade_calc) and Crypto (crypto_calc) calculation modules."""

from app import crypto_calc, trade_calc


def test_trade_calc_simulation_eu_zero_fee():
    res = trade_calc.calculate_trade_simulation({
        "category": "stocks",
        "entry_price": 20.0,
        "live_price": 20.5,
        "lot_eur": 4.0,
        "hits_90d": 60,
        "percentile_90d": 20,
        "day_change_pct": 0.8,
    })
    assert res["venue"] == "t212"
    assert res["region"] == "eu"
    assert res["fx_fee_pct_per_leg"] == 0.0
    assert res["buy_fee_eur"] == 0.0
    assert res["sell_fee_eur"] == 0.0
    assert res["net_pnl_eur"] == 0.1


def test_trade_calc_region_budgets_40_40_20():
    rb = trade_calc.compute_trade_region_budgets(
        [
            {"category": "stocks", "start_eur": 8.0},
            {"category": "us_stocks", "start_eur": 4.0},
            {"category": "china", "start_eur": 2.0},
        ],
        total_eur=40.0,
        cash_eur=26.0,
    )
    assert rb["eu"]["cap_eur"] == 16.0 and rb["eu"]["remaining_eur"] == 8.0
    assert rb["usa"]["cap_eur"] == 16.0 and rb["usa"]["remaining_eur"] == 12.0
    assert rb["china"]["cap_eur"] == 8.0 and rb["china"]["remaining_eur"] == 6.0


def test_crypto_sniper_score_blocks_chop_and_bearish_news():
    # Weak +0.2% rebound with bearish news (-7) must NOT trigger Sniper All-In
    sniper = crypto_calc.compute_crypto_sniper_score(
        hits_90d=85,
        percentile_90d=10,
        day_change_pct=0.2,
        spread_pct=0.04,
        vol_eur_24h=2_000_000,
        news_score=-7.0,
    )
    assert sniper["score"] < crypto_calc.CRYPTO_SNIPER_MIN_SCORE
    assert not crypto_calc.is_crypto_sniper_ready(
        sniper["score"], True, 2_000_000, 0.04, 0.2, 85, -7.0
    )


def test_crypto_sniper_score_triggers_on_strong_rebound():
    # Deep discount + strong +2.6% rebound + liquid + neutral/positive news => Sniper READY!
    sniper = crypto_calc.compute_crypto_sniper_score(
        hits_90d=80,
        percentile_90d=15,
        day_change_pct=2.6,
        spread_pct=0.03,
        vol_eur_24h=3_000_000,
        news_score=2.0,
    )
    assert sniper["score"] >= 80.0
    assert crypto_calc.is_crypto_sniper_ready(
        sniper["score"], True, 3_000_000, 0.03, 2.6, 80, 2.0
    )


def test_crypto_all_in_order_sizing():
    sizing = crypto_calc.compute_crypto_all_in_order(
        cash_eur=15.36,
        bid_price=100.0,
        ordermin=0.01,
        lot_decimals=4,
        min_eur=1.0,
    )
    assert sizing["ok"] is True
    assert sizing["est_cost_eur"] == 15.26
    assert sizing["vol"] == 0.1526


def test_crypto_calc_simulation():
    res = crypto_calc.calculate_crypto_simulation({
        "entry_price": 100.0,
        "live_price": 103.0,
        "cash_eur": 15.0,
        "hits_90d": 80,
        "percentile_90d": 15,
        "day_change_pct": 2.6,
        "spread_pct": 0.03,
        "vol_eur_24h": 3_000_000,
        "news_score": 2.0,
    })
    assert res["venue"] == "kraken"
    assert res["mode"] == "ALL_IN_SNIPER"
    assert res["sniper_ready"] is True
    assert res["net_pnl_eur"] > 0.30
