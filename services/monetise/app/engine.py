import asyncio
import datetime as dt
import json
import logging
import math
import os
from typing import Any, Dict, List, Set

import asyncpg
import httpx

logger = logging.getLogger("monetise.engine")

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://portfolio:portfolio@postgres.danisc4rp4-apps.svc.cluster.local:5432/portfolio",
)
WISE_API_TOKEN = (
    os.getenv("WISE_API_TOKEN", "").strip()
    or os.getenv("WISE_SANDBOX_TOKEN", "").strip()
)

CURRENCIES = ["USD", "GBP", "CHF", "NOK", "JPY", "CAD", "AUD"]

FEE_PROFILES = {
    "wise": {
        "name": "Wise Multi-Currency (0.43% fee)",
        "fee_pct": 0.43,
        "roundtrip_pct": 0.86,
    },
    "broker": {
        "name": "FX API Broker / OANDA (0.015% spread)",
        "fee_pct": 0.015,
        "roundtrip_pct": 0.03,
    },
}

FALLBACK_RATES: Dict[str, float] = {
    "USD": 1.0801,
    "GBP": 0.8341,
    "CHF": 0.9223,
    "NOK": 10.7485,
    "JPY": 173.95,
    "CAD": 1.5412,
    "AUD": 1.6444,
}

pool: asyncpg.Pool | None = None
sse_clients: Set[asyncio.Queue] = set()

# In-memory live market cache
market_state: Dict[str, Any] = {
    "base": "EUR",
    "source": "ECB / Frankfurter + Live ER-API",
    "wise_sandbox_connected": False,
    "updated_at": None,
    "rates": dict(FALLBACK_RATES),
    "history": {},  # ccy -> list of {"date": str, "rate": float}
    "signals": {},  # ccy -> quant metrics dict
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS monetise_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    auto_pilot BOOLEAN NOT NULL DEFAULT TRUE,
    fee_profile TEXT NOT NULL DEFAULT 'broker',
    initial_capital_eur DOUBLE PRECISION NOT NULL DEFAULT 1000.0,
    trade_allocation_pct DOUBLE PRECISION NOT NULL DEFAULT 20.0,
    z_entry_threshold DOUBLE PRECISION NOT NULL DEFAULT 1.25,
    min_net_profit_pct DOUBLE PRECISION NOT NULL DEFAULT 0.45,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS monetise_balances (
    currency TEXT PRIMARY KEY,
    amount DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    avg_entry_rate DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    cost_basis_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS monetise_trades (
    id SERIAL PRIMARY KEY,
    executed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    mode TEXT NOT NULL,
    fee_profile TEXT NOT NULL,
    from_currency TEXT NOT NULL,
    to_currency TEXT NOT NULL,
    amount_in DOUBLE PRECISION NOT NULL,
    amount_out DOUBLE PRECISION NOT NULL,
    market_rate DOUBLE PRECISION NOT NULL,
    fee_eur DOUBLE PRECISION NOT NULL,
    realized_pnl_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    reason TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS monetise_equity (
    id SERIAL PRIMARY KEY,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    total_equity_eur DOUBLE PRECISION NOT NULL,
    net_pnl_eur DOUBLE PRECISION NOT NULL,
    fees_paid_eur DOUBLE PRECISION NOT NULL
);
"""


async def init_db() -> asyncpg.Pool:
    global pool
    for attempt in range(1, 31):
        try:
            pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=6)
            break
        except Exception as exc:
            logger.warning("Waiting for PostgreSQL (%d/30): %s", attempt, exc)
            await asyncio.sleep(2)
    else:
        raise RuntimeError("PostgreSQL unreachable")

    async with pool.acquire() as conn:
        await conn.execute(SCHEMA_SQL)
        cfg_exists = await conn.fetchval("SELECT COUNT(*) FROM monetise_config WHERE id = 1")
        if not cfg_exists:
            await conn.execute(
                """
                INSERT INTO monetise_config (
                    id, auto_pilot, fee_profile, initial_capital_eur,
                    trade_allocation_pct, z_entry_threshold, min_net_profit_pct
                ) VALUES (1, TRUE, 'broker', 1000.0, 20.0, 1.25, 0.45)
                """
            )
        bal_exists = await conn.fetchval("SELECT COUNT(*) FROM monetise_balances")
        if not bal_exists:
            await _reset_wallet_rows(conn, 1000.0)

    await refresh_market_rates(include_history=True)
    await record_equity_snapshot()
    return pool


async def close_db() -> None:
    global pool
    if pool:
        await pool.close()
        pool = None


async def _reset_wallet_rows(conn: asyncpg.Connection, capital_eur: float) -> None:
    await conn.execute("DELETE FROM monetise_balances")
    await conn.execute("DELETE FROM monetise_trades")
    await conn.execute("DELETE FROM monetise_equity")
    await conn.execute(
        """
        INSERT INTO monetise_balances (currency, amount, avg_entry_rate, cost_basis_eur)
        VALUES ('EUR', $1, 1.0, $1)
        """,
        capital_eur,
    )
    for ccy in CURRENCIES:
        await conn.execute(
            """
            INSERT INTO monetise_balances (currency, amount, avg_entry_rate, cost_basis_eur)
            VALUES ($1, 0.0, 0.0, 0.0)
            """,
            ccy,
        )


def _compute_rsi(values: List[float], period: int = 14) -> float:
    if len(values) < period + 1:
        return 50.0
    gains = []
    losses = []
    for i in range(-period, 0):
        diff = values[i] - values[i - 1]
        if diff >= 0:
            gains.append(diff)
            losses.append(0.0)
        else:
            gains.append(0.0)
            losses.append(-diff)
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def recompute_signals(cfg: Dict[str, Any]) -> None:
    fee_prof = FEE_PROFILES.get(cfg.get("fee_profile", "broker"), FEE_PROFILES["broker"])
    roundtrip_pct = fee_prof["roundtrip_pct"]
    min_profit = float(cfg.get("min_net_profit_pct", 0.45))
    z_thresh = float(cfg.get("z_entry_threshold", 1.25))
    required_move_pct = round(roundtrip_pct + min_profit, 3)

    signals: Dict[str, Any] = {}
    for ccy in CURRENCIES:
        rate = market_state["rates"].get(ccy, FALLBACK_RATES[ccy])
        hist_entries = market_state["history"].get(ccy, [])
        series = [h["rate"] for h in hist_entries[-25:]] + [rate]
        if len(series) >= 5:
            mean = sum(series) / len(series)
            variance = sum((x - mean) ** 2 for x in series) / len(series)
            std = math.sqrt(variance) if variance > 0 else (mean * 0.005)
            z_score = (rate - mean) / std if std > 0 else 0.0
            dev_pct = ((rate - mean) / mean) * 100.0
        else:
            mean = rate
            std = rate * 0.005
            z_score = 0.0
            dev_pct = 0.0

        rsi = _compute_rsi(series)
        net_expected_edge = round(dev_pct - roundtrip_pct, 3)

        if z_score >= z_thresh and dev_pct >= required_move_pct:
            verdict = "BUY_CCY"
            verdict_label = f"STRONG ENTRY (EUR → {ccy})"
        elif z_score <= -z_thresh:
            verdict = "TAKE_PROFIT_EUR"
            verdict_label = f"REVERT TO EUR ({ccy} → EUR)"
        elif dev_pct > 0 and dev_pct < roundtrip_pct:
            verdict = "FEE_TRAP"
            verdict_label = f"BLOCKED BY FEES (< {roundtrip_pct:.2f}%)"
        else:
            verdict = "HOLD"
            verdict_label = "NEUTRAL / WATCHING"

        signals[ccy] = {
            "currency": ccy,
            "pair": f"EUR/{ccy}",
            "rate": round(rate, 4),
            "sma20": round(mean, 4),
            "std20": round(std, 4),
            "z_score": round(z_score, 2),
            "rsi14": rsi,
            "deviation_pct": round(dev_pct, 2),
            "roundtrip_fee_pct": roundtrip_pct,
            "required_move_pct": required_move_pct,
            "net_expected_edge_pct": net_expected_edge,
            "verdict": verdict,
            "verdict_label": verdict_label,
            "sparkline": [round(x, 4) for x in series[-20:]],
        }
    market_state["signals"] = signals


async def refresh_market_rates(include_history: bool = False) -> None:
    symbols_csv = ",".join(CURRENCIES)
    async with httpx.AsyncClient(timeout=8.0) as client:
        if include_history or not market_state["history"]:
            try:
                end_d = dt.date.today()
                start_d = end_d - dt.timedelta(days=90)
                url = f"https://api.frankfurter.dev/v1/{start_d.isoformat()}..?base=EUR&symbols={symbols_csv}"
                resp = await client.get(url)
                if resp.status_code == 200:
                    payload = resp.json()
                    rates_by_date = payload.get("rates", {})
                    hist: Dict[str, List[Dict[str, Any]]] = {c: [] for c in CURRENCIES}
                    for d_str in sorted(rates_by_date.keys()):
                        day_map = rates_by_date[d_str]
                        for c in CURRENCIES:
                            if c in day_map:
                                hist[c].append({"date": d_str, "rate": float(day_map[c])})
                    market_state["history"] = hist
            except Exception as exc:
                logger.warning("Historical ECB fetch warning: %s", exc)

        # Intraday live FX refresh (prefer real Wise API when WISE_API_TOKEN is set)
        fetched_live = False
        if WISE_API_TOKEN:
            for env_label, base_url in (
                ("Wise Live FX API", "https://api.transferwise.com"),
                ("Wise Sandbox FX API", "https://api.sandbox.transferwise.tech"),
            ):
                try:
                    resp = await client.get(
                        f"{base_url}/v1/rates?source=EUR",
                        headers={
                            "Authorization": f"Bearer {WISE_API_TOKEN}",
                            "User-Agent": "danisc4rp4-monetise/1.0",
                        },
                    )
                    if resp.status_code == 200:
                        for item in resp.json():
                            tgt = item.get("target")
                            if tgt in CURRENCIES:
                                market_state["rates"][tgt] = float(item["rate"])
                        market_state["wise_sandbox_connected"] = True
                        market_state["source"] = f"{env_label} + ECB 90d History"
                        fetched_live = True
                        break
                except Exception as exc:
                    logger.warning("%s probe warning: %s", env_label, exc)

        if not fetched_live:
            try:
                resp = await client.get("https://open.er-api.com/v6/latest/EUR")
                if resp.status_code == 200:
                    data = resp.json().get("rates", {})
                    for c in CURRENCIES:
                        if c in data:
                            market_state["rates"][c] = float(data[c])
                    fetched_live = True
            except Exception:
                pass

        if not fetched_live:
            try:
                resp = await client.get(
                    f"https://api.frankfurter.dev/v1/latest?base=EUR&symbols={symbols_csv}"
                )
                if resp.status_code == 200:
                    data = resp.json().get("rates", {})
                    for c in CURRENCIES:
                        if c in data:
                            market_state["rates"][c] = float(data[c])
            except Exception:
                pass

    market_state["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    cfg = await get_config()
    recompute_signals(cfg)


async def get_config() -> Dict[str, Any]:
    if pool is None:
        return {
            "auto_pilot": True,
            "fee_profile": "broker",
            "initial_capital_eur": 1000.0,
            "trade_allocation_pct": 20.0,
            "z_entry_threshold": 1.25,
            "min_net_profit_pct": 0.45,
        }
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM monetise_config WHERE id = 1")
        return dict(row)


def convert_to_eur_gross(currency: str, amount: float) -> float:
    if currency == "EUR":
        return amount
    rate = market_state["rates"].get(currency, FALLBACK_RATES.get(currency, 1.0))
    return amount / rate if rate > 0 else 0.0


async def get_portfolio_snapshot() -> Dict[str, Any]:
    assert pool is not None
    cfg = await get_config()
    recompute_signals(cfg)
    fee_prof = FEE_PROFILES.get(cfg["fee_profile"], FEE_PROFILES["broker"])

    async with pool.acquire() as conn:
        bal_rows = await conn.fetch(
            "SELECT * FROM monetise_balances ORDER BY CASE WHEN currency='EUR' THEN 0 ELSE 1 END, currency ASC"
        )
        trade_rows = await conn.fetch(
            "SELECT * FROM monetise_trades ORDER BY id DESC LIMIT 40"
        )
        eq_rows = await conn.fetch(
            "SELECT recorded_at, total_equity_eur, net_pnl_eur, fees_paid_eur FROM monetise_equity ORDER BY id DESC LIMIT 60"
        )
        totals = await conn.fetchrow(
            "SELECT COALESCE(SUM(fee_eur), 0.0) AS fees, COALESCE(SUM(realized_pnl_eur), 0.0) AS realized, COUNT(*) AS cnt FROM monetise_trades"
        )

    balances = []
    total_equity_eur = 0.0
    for r in bal_rows:
        ccy = r["currency"]
        amt = float(r["amount"])
        cost_eur = float(r["cost_basis_eur"])
        val_eur = convert_to_eur_gross(ccy, amt)
        total_equity_eur += val_eur
        unrealized = (val_eur - cost_eur) if (ccy != "EUR" and amt > 1e-6) else 0.0
        balances.append(
            {
                "currency": ccy,
                "amount": round(amt, 4),
                "value_eur": round(val_eur, 2),
                "avg_entry_rate": round(float(r["avg_entry_rate"]), 4),
                "current_rate": 1.0 if ccy == "EUR" else round(market_state["rates"].get(ccy, 1.0), 4),
                "cost_basis_eur": round(cost_eur, 2),
                "unrealized_pnl_eur": round(unrealized, 2),
            }
        )

    init_cap = float(cfg["initial_capital_eur"])
    net_pnl_eur = total_equity_eur - init_cap
    net_pnl_pct = (net_pnl_eur / init_cap * 100.0) if init_cap > 0 else 0.0

    trades = [
        {
            "id": r["id"],
            "executed_at": r["executed_at"].isoformat(),
            "mode": r["mode"],
            "fee_profile": r["fee_profile"],
            "from_currency": r["from_currency"],
            "to_currency": r["to_currency"],
            "amount_in": round(float(r["amount_in"]), 4),
            "amount_out": round(float(r["amount_out"]), 4),
            "market_rate": round(float(r["market_rate"]), 4),
            "fee_eur": round(float(r["fee_eur"]), 4),
            "realized_pnl_eur": round(float(r["realized_pnl_eur"]), 4),
            "reason": r["reason"],
        }
        for r in trade_rows
    ]

    equity_curve = [
        {
            "ts": r["recorded_at"].isoformat(),
            "equity_eur": round(float(r["total_equity_eur"]), 2),
            "pnl_eur": round(float(r["net_pnl_eur"]), 2),
        }
        for r in reversed(eq_rows)
    ]

    return {
        "config": {
            "auto_pilot": cfg["auto_pilot"],
            "fee_profile": cfg["fee_profile"],
            "fee_profile_label": fee_prof["name"],
            "fee_pct": fee_prof["fee_pct"],
            "roundtrip_fee_pct": fee_prof["roundtrip_pct"],
            "initial_capital_eur": init_cap,
            "trade_allocation_pct": float(cfg["trade_allocation_pct"]),
            "z_entry_threshold": float(cfg["z_entry_threshold"]),
            "min_net_profit_pct": float(cfg["min_net_profit_pct"]),
        },
        "summary": {
            "total_equity_eur": round(total_equity_eur, 2),
            "net_pnl_eur": round(net_pnl_eur, 2),
            "net_pnl_pct": round(net_pnl_pct, 2),
            "realized_pnl_eur": round(float(totals["realized"]), 2),
            "total_fees_paid_eur": round(float(totals["fees"]), 2),
            "trades_count": int(totals["cnt"]),
        },
        "market": {
            "source": market_state["source"],
            "wise_sandbox_connected": market_state["wise_sandbox_connected"],
            "updated_at": market_state["updated_at"],
            "signals": list(market_state["signals"].values()),
        },
        "balances": balances,
        "trades": trades,
        "equity_curve": equity_curve,
    }


async def execute_swap(
    from_ccy: str,
    to_ccy: str,
    amount_in: float,
    mode: str = "MANUAL",
    reason: str = "Manual operator conversion",
) -> Dict[str, Any]:
    assert pool is not None
    from_ccy = from_ccy.upper()
    to_ccy = to_ccy.upper()
    if from_ccy == to_ccy:
        raise ValueError("Source and target currencies must differ")
    if amount_in <= 0:
        raise ValueError("Amount must be positive")

    cfg = await get_config()
    fee_key = cfg["fee_profile"]
    fee_pct = FEE_PROFILES.get(fee_key, FEE_PROFILES["broker"])["fee_pct"] / 100.0

    async with pool.acquire() as conn:
        async with conn.transaction():
            src_row = await conn.fetchrow(
                "SELECT * FROM monetise_balances WHERE currency = $1 FOR UPDATE",
                from_ccy,
            )
            dst_row = await conn.fetchrow(
                "SELECT * FROM monetise_balances WHERE currency = $1 FOR UPDATE",
                to_ccy,
            )
            if not src_row or not dst_row:
                raise ValueError("Unsupported currency")
            if float(src_row["amount"]) + 1e-9 < amount_in:
                raise ValueError(f"Insufficient {from_ccy} balance")

            # Convert source -> EUR gross -> subtract fee -> target
            gross_eur = convert_to_eur_gross(from_ccy, amount_in)
            fee_eur = gross_eur * fee_pct
            net_eur = gross_eur - fee_eur

            if to_ccy == "EUR":
                target_rate = 1.0
                amount_out = net_eur
            else:
                target_rate = market_state["rates"][to_ccy]
                amount_out = net_eur * target_rate

            if from_ccy == "EUR":
                effective_market_rate = target_rate
            elif to_ccy == "EUR":
                effective_market_rate = market_state["rates"][from_ccy]
            else:
                effective_market_rate = target_rate / market_state["rates"][from_ccy]

            # Cost basis & realized PnL accounting in EUR
            src_amt_before = float(src_row["amount"])
            src_cost_before = float(src_row["cost_basis_eur"])
            fraction = min(1.0, amount_in / src_amt_before) if src_amt_before > 0 else 1.0
            released_cost_eur = src_cost_before * fraction
            realized_pnl_eur = (net_eur - released_cost_eur) if from_ccy != "EUR" else -fee_eur

            new_src_amt = max(0.0, src_amt_before - amount_in)
            new_src_cost = max(0.0, src_cost_before - released_cost_eur) if new_src_amt > 1e-7 else 0.0

            await conn.execute(
                """
                UPDATE monetise_balances
                SET amount = $1, cost_basis_eur = $2, updated_at = NOW()
                WHERE currency = $3
                """,
                new_src_amt,
                new_src_cost,
                from_ccy,
            )

            dst_amt_before = float(dst_row["amount"])
            dst_cost_before = float(dst_row["cost_basis_eur"])
            new_dst_amt = dst_amt_before + amount_out
            new_dst_cost = (dst_cost_before + net_eur) if to_ccy != "EUR" else new_dst_amt
            new_avg_rate = (new_dst_amt / new_dst_cost) if (to_ccy != "EUR" and new_dst_cost > 0) else 1.0

            await conn.execute(
                """
                UPDATE monetise_balances
                SET amount = $1, cost_basis_eur = $2, avg_entry_rate = $3, updated_at = NOW()
                WHERE currency = $4
                """,
                new_dst_amt,
                new_dst_cost,
                new_avg_rate,
                to_ccy,
            )

            trade_row = await conn.fetchrow(
                """
                INSERT INTO monetise_trades (
                    mode, fee_profile, from_currency, to_currency,
                    amount_in, amount_out, market_rate, fee_eur,
                    realized_pnl_eur, reason
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)
                RETURNING *
                """,
                mode,
                fee_key,
                from_ccy,
                to_ccy,
                amount_in,
                amount_out,
                effective_market_rate,
                fee_eur,
                realized_pnl_eur,
                reason,
            )

    await record_equity_snapshot()
    await broadcast_snapshot()
    return dict(trade_row)


async def evaluate_autopilot_cycle() -> None:
    if pool is None:
        return
    cfg = await get_config()
    if not cfg["auto_pilot"]:
        return

    recompute_signals(cfg)
    fee_key = cfg["fee_profile"]
    fee_pct = FEE_PROFILES.get(fee_key, FEE_PROFILES["broker"])["fee_pct"] / 100.0
    min_profit_pct = float(cfg["min_net_profit_pct"])

    async with pool.acquire() as conn:
        bal_rows = await conn.fetch("SELECT * FROM monetise_balances")
    bal_map = {r["currency"]: dict(r) for r in bal_rows}
    eur_avail = float(bal_map.get("EUR", {}).get("amount", 0.0))

    # 1. Check existing foreign currency holdings for profitable mean-reversion exit -> EUR
    for ccy in CURRENCIES:
        row = bal_map.get(ccy)
        if not row or float(row["amount"]) <= 1e-4:
            continue
        amt = float(row["amount"])
        cost_eur = float(row["cost_basis_eur"])
        if cost_eur <= 0:
            continue
        gross_eur_now = convert_to_eur_gross(ccy, amt)
        net_eur_after_exit_fee = gross_eur_now * (1.0 - fee_pct)
        net_gain_pct = ((net_eur_after_exit_fee - cost_eur) / cost_eur) * 100.0

        if net_gain_pct >= min_profit_pct:
            await execute_swap(
                from_ccy=ccy,
                to_ccy="EUR",
                amount_in=amt,
                mode="AUTO",
                reason=f"Take-profit +{net_gain_pct:.2f}% net after {fee_key} fee",
            )
            return

    # 2. Check for high Z-Score cheap foreign currency entry (EUR -> CCY)
    alloc_eur = (float(cfg["initial_capital_eur"]) * float(cfg["trade_allocation_pct"])) / 100.0
    if eur_avail >= max(25.0, alloc_eur):
        candidates = [
            sig
            for sig in market_state["signals"].values()
            if sig["verdict"] == "BUY_CCY"
            and float(bal_map.get(sig["currency"], {}).get("amount", 0.0)) <= 1e-4
        ]
        candidates.sort(key=lambda s: s["net_expected_edge_pct"], reverse=True)
        if candidates:
            best = candidates[0]
            ccy = best["currency"]
            trade_eur = min(eur_avail, alloc_eur)
            await execute_swap(
                from_ccy="EUR",
                to_ccy=ccy,
                amount_in=round(trade_eur, 2),
                mode="AUTO",
                reason=f"Mean-reversion entry Z={best['z_score']} (expected net edge +{best['net_expected_edge_pct']:.2f}%)",
            )


async def record_equity_snapshot() -> None:
    if pool is None:
        return
    snap = await get_portfolio_snapshot()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO monetise_equity (total_equity_eur, net_pnl_eur, fees_paid_eur)
            VALUES ($1, $2, $3)
            """,
            snap["summary"]["total_equity_eur"],
            snap["summary"]["net_pnl_eur"],
            snap["summary"]["total_fees_paid_eur"],
        )


async def run_comparative_backtest(
    initial_capital: float = 1000.0,
    z_threshold: float = 1.15,
    min_net_profit_pct: float = 0.35,
    allocation_pct: float = 25.0,
) -> Dict[str, Any]:
    """Run identical 90-day ECB historical strategy on Wise (0.43% fee) vs FX Broker (0.015% spread)."""
    hist = market_state["history"]
    if not hist or not hist.get("USD"):
        await refresh_market_rates(include_history=True)
        hist = market_state["history"]

    dates = [x["date"] for x in hist.get("USD", [])]
    if len(dates) < 22:
        return {"dates": [], "wise": {}, "broker": {}}

    def _simulate(fee_rate_pct: float) -> Dict[str, Any]:
        f = fee_rate_pct / 100.0
        eur = initial_capital
        holdings: Dict[str, Dict[str, float]] = {}
        trades = 0
        fees_eur = 0.0
        blocked_by_fees = 0
        curve = []

        for idx, d_str in enumerate(dates):
            if idx < 15:
                continue
            # Check exits first
            for ccy in list(holdings.keys()):
                ccy_series = hist.get(ccy, [])
                if idx >= len(ccy_series):
                    continue
                rate = ccy_series[idx]["rate"]
                pos = holdings[ccy]
                gross_eur = pos["amount"] / rate
                fee = gross_eur * f
                net_eur = gross_eur - fee
                gain_pct = ((net_eur - pos["cost_eur"]) / pos["cost_eur"]) * 100.0
                if gain_pct >= min_net_profit_pct:
                    eur += net_eur
                    fees_eur += fee
                    trades += 1
                    del holdings[ccy]

            # Check entries
            alloc = initial_capital * (allocation_pct / 100.0)
            if eur >= alloc:
                for ccy in CURRENCIES:
                    if ccy in holdings:
                        continue
                    ccy_series = hist.get(ccy, [])
                    if idx >= len(ccy_series):
                        continue
                    window = [ccy_series[j]["rate"] for j in range(max(0, idx - 15), idx + 1)]
                    mean = sum(window) / len(window)
                    var = sum((x - mean) ** 2 for x in window) / len(window)
                    std = math.sqrt(var) if var > 0 else mean * 0.004
                    rate = ccy_series[idx]["rate"]
                    z = (rate - mean) / std if std > 0 else 0.0
                    dev_pct = ((rate - mean) / mean) * 100.0
                    if z >= z_threshold:
                        if dev_pct >= (2 * fee_rate_pct + min_net_profit_pct):
                            fee = alloc * f
                            net_in = alloc - fee
                            holdings[ccy] = {
                                "amount": net_in * rate,
                                "cost_eur": alloc,
                            }
                            eur -= alloc
                            fees_eur += fee
                            trades += 1
                            break
                        else:
                            blocked_by_fees += 1

            eq = eur
            for ccy, pos in holdings.items():
                ccy_series = hist.get(ccy, [])
                r = ccy_series[min(idx, len(ccy_series) - 1)]["rate"]
                eq += pos["amount"] / r
            curve.append({"date": d_str, "equity": round(eq, 2)})

        final_eq = curve[-1]["equity"] if curve else initial_capital
        return {
            "final_equity_eur": round(final_eq, 2),
            "net_pnl_eur": round(final_eq - initial_capital, 2),
            "net_pnl_pct": round(((final_eq - initial_capital) / initial_capital) * 100.0, 2),
            "trades_executed": trades,
            "opportunities_blocked_by_fees": blocked_by_fees,
            "total_fees_eur": round(fees_eur, 2),
            "curve": curve,
        }

    return {
        "period_days": len(dates),
        "initial_capital_eur": initial_capital,
        "broker": _simulate(FEE_PROFILES["broker"]["fee_pct"]),
        "wise": _simulate(FEE_PROFILES["wise"]["fee_pct"]),
    }


async def fetch_private_wise_account() -> Dict[str, Any]:
    """Fetch real Wise multi-currency balances & fee-aware conversion advice.
    Strictly invoked ONLY by authenticated ADMIN_TOKEN requests — never exposed publicly.
    """
    if not WISE_API_TOKEN:
        return {"connected": False, "reason": "WISE_API_TOKEN secret not configured"}

    headers = {
        "Authorization": f"Bearer {WISE_API_TOKEN}",
        "User-Agent": "danisc4rp4-monetise/1.0",
    }
    wise_fee_oneway = FEE_PROFILES["wise"]["fee_pct"]
    wise_fee_rt = FEE_PROFILES["wise"]["roundtrip_pct"]

    async with httpx.AsyncClient(timeout=10.0) as client:
        for env_name, base_url in (
            ("live", "https://api.transferwise.com"),
            ("sandbox", "https://api.sandbox.transferwise.tech"),
        ):
            p_resp = await client.get(f"{base_url}/v1/profiles", headers=headers)
            if p_resp.status_code != 200:
                continue
            profiles = p_resp.json()
            if not profiles:
                return {"connected": False, "reason": "No Wise profiles found"}

            # Prefer personal profile first, or first available
            prof = next((p for p in profiles if p.get("type") == "personal"), profiles[0])
            pid = prof["id"]

            b_resp = await client.get(
                f"{base_url}/v4/profiles/{pid}/balances?types=STANDARD",
                headers=headers,
            )
            if b_resp.status_code != 200:
                return {
                    "connected": False,
                    "environment": env_name,
                    "reason": f"Wise balances endpoint returned HTTP {b_resp.status_code}",
                }

            raw_balances = b_resp.json()
            cfg = await get_config()
            recompute_signals(cfg)

            jars = []
            total_eur = 0.0
            for b in raw_balances:
                ccy = b.get("currency", "EUR")
                val = float(b.get("amount", {}).get("value", 0.0))
                reserved = float(b.get("reservedAmount", {}).get("value", 0.0))
                if ccy == "EUR":
                    rate = 1.0
                    eur_equiv = val
                else:
                    rate = float(market_state["rates"].get(ccy, 0.0))
                    eur_equiv = (val / rate) if rate > 0 else 0.0
                total_eur += eur_equiv

                sig = market_state["signals"].get(ccy)
                if ccy == "EUR":
                    best_buy = [
                        s
                        for s in market_state["signals"].values()
                        if s["deviation_pct"] >= (wise_fee_rt + 0.35) and s["z_score"] >= 1.25
                    ]
                    best_buy.sort(key=lambda x: x["deviation_pct"], reverse=True)
                    if best_buy:
                        top = best_buy[0]
                        net_edge = round(top["deviation_pct"] - wise_fee_rt, 2)
                        advice_status = "OPPORTUNITY"
                        advice_text = (
                            f"Consider EUR → {top['currency']} in Wise App "
                            f"(Z={top['z_score']:+.2f}σ, +{net_edge:.2f}% net edge after Wise {wise_fee_rt}% round-trip fee)"
                        )
                    else:
                        advice_status = "HOLD"
                        advice_text = (
                            f"Hold EUR — no foreign currency currently beats Wise's {wise_fee_rt}% round-trip fee hurdle"
                        )
                elif sig:
                    # Holding foreign currency: converting back to EUR gains when EUR/CCY drops below SMA20 by > one-way Wise fee
                    ccy_strength_pct = -sig["deviation_pct"]
                    net_vs_sma = round(ccy_strength_pct - wise_fee_oneway, 2)
                    if sig["z_score"] <= -1.15 and net_vs_sma >= 0.25 and val > 0:
                        advice_status = "TAKE_PROFIT"
                        advice_text = (
                            f"{ccy} is strong vs 20d mean (Z={sig['z_score']:+.2f}σ): "
                            f"favorable window to convert {ccy} → EUR (+{net_vs_sma:.2f}% net of Wise {wise_fee_oneway}% fee)"
                        )
                    else:
                        advice_status = "HOLD"
                        advice_text = (
                            f"Hold {ccy} (EUR/{ccy}={rate:.4f}, Z={sig['z_score']:+.2f}σ) — "
                            f"swing vs 20d mean ({ccy_strength_pct:+.2f}%) below Wise {wise_fee_oneway}% fee target"
                        )
                else:
                    advice_status = "HOLD"
                    advice_text = "Hold balance"

                jars.append(
                    {
                        "currency": ccy,
                        "amount": round(val, 2),
                        "reserved_amount": round(reserved, 2),
                        "eur_equivalent": round(eur_equiv, 2),
                        "live_eur_rate": round(rate, 5),
                        "advice_status": advice_status,
                        "advice": advice_text,
                    }
                )

            return {
                "connected": True,
                "environment": env_name,
                "profile_type": prof.get("type", "personal"),
                "access_mode": "Read-Only Personal Token (PSD2/ToS Safe)",
                "total_equity_eur": round(total_eur, 2),
                "wise_oneway_fee_pct": wise_fee_oneway,
                "wise_roundtrip_fee_pct": wise_fee_rt,
                "balances": jars,
                "checked_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            }

    return {"connected": False, "reason": "Wise API authentication rejected (check token)"}


async def broadcast_snapshot() -> None:
    if not sse_clients or pool is None:
        return
    try:
        snap = await get_portfolio_snapshot()
        payload = json.dumps(snap)
    except Exception:
        return
    for q in list(sse_clients):
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            pass


async def background_fx_worker(stop_event: asyncio.Event) -> None:
    tick = 0
    while not stop_event.is_set():
        try:
            await asyncio.sleep(30)
            tick += 1
            await refresh_market_rates(include_history=(tick % 60 == 0))
            await evaluate_autopilot_cycle()
            if tick % 10 == 0:
                await record_equity_snapshot()
            await broadcast_snapshot()
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("FX background worker error: %s", exc)
