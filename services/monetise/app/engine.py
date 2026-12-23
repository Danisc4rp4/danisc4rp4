import asyncio
import datetime as dt
import json
import logging
import math
import os
from typing import Any, Dict, List, Set, Tuple

import asyncpg
import httpx

from .multihop import compute_cross_z_score, scan_multihop_cycles
from .planner import build_guided_plan
from . import bitcoin, stocks

logger = logging.getLogger("monetise.engine")

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://portfolio:portfolio@postgres.danisc4rp4-apps.svc.cluster.local:5432/portfolio",
)
WISE_API_TOKEN = (
    os.getenv("WISE_API_TOKEN", "").strip()
    or os.getenv("WISE_SANDBOX_TOKEN", "").strip()
)

CURRENCIES = ["GBP", "USD", "CHF", "NOK", "JPY", "CAD", "AUD"]

FEE_PROFILES = {
    "wise": {
        "name": "Wise Multi-Currency (0.43% · min €0.01/leg)",
        "fee_pct": 0.43,
        "min_fee_eur": 0.01,
    },
    "broker": {
        "name": "FX API Broker / OANDA (0.015% spread)",
        "fee_pct": 0.015,
        "min_fee_eur": 0.0,
    },
}

FALLBACK_RATES: Dict[str, float] = {
    "GBP": 0.8365,
    "USD": 1.0865,
    "CHF": 0.9223,
    "NOK": 10.7485,
    "JPY": 173.95,
    "CAD": 1.5412,
    "AUD": 1.6444,
}

MONETISE_PROFILE: str = os.getenv("MONETISE_PROFILE", "all").strip().lower()
TRADE_SERVICE_URL: str = os.getenv("TRADE_SERVICE_URL", "http://monetise-trade:8010").rstrip("/")
CRYPTO_SERVICE_URL: str = os.getenv("CRYPTO_SERVICE_URL", "http://monetise-crypto:8010").rstrip("/")
_LOCK_BY_PROFILE = {"all": 884422, "trade": 884423, "crypto": 884424, "hub": 884425}

pool: asyncpg.Pool | None = None
sse_clients: Set[asyncio.Queue] = set()
is_trading_leader: bool = False
LEADER_LOCK_KEY: int = _LOCK_BY_PROFILE.get(MONETISE_PROFILE, 884422)


async def leader_election_loop(stop_event: asyncio.Event) -> None:
    """Hold a PostgreSQL session advisory lock so ONLY ONE pod executes live trades during zero-downtime rollouts."""
    global is_trading_leader
    conn: asyncpg.Connection | None = None
    try:
        while not stop_event.is_set():
            try:
                if conn is None or conn.is_closed():
                    is_trading_leader = False
                    conn = await asyncpg.connect(DATABASE_URL)
                if not is_trading_leader:
                    acquired = await conn.fetchval("SELECT pg_try_advisory_lock($1)", LEADER_LOCK_KEY)
                    if acquired:
                        is_trading_leader = True
                else:
                    # Lightweight heartbeat to ensure session is alive
                    await conn.fetchval("SELECT 1")
            except Exception:
                is_trading_leader = False
                if conn is not None:
                    try:
                        await conn.close()
                    except Exception:
                        pass
                    conn = None
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=3.0)
            except asyncio.TimeoutError:
                pass
    finally:
        is_trading_leader = False
        if conn is not None and not conn.is_closed():
            try:
                await conn.fetchval("SELECT pg_advisory_unlock($1)", LEADER_LOCK_KEY)
                await conn.close()
            except Exception:
                pass

market_state: Dict[str, Any] = {
    "base": "EUR",
    "source": "Wise Live FX API + ECB 90d History",
    "wise_connected": False,
    "wise_env": "disconnected",
    "wise_live_balances": [],
    "wise_live_total_eur": 0.0,
    "updated_at": None,
    "rates": dict(FALLBACK_RATES),
    "history": {},
    "signals": {},
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS monetise_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    auto_pilot BOOLEAN NOT NULL DEFAULT TRUE,
    fee_profile TEXT NOT NULL DEFAULT 'wise',
    initial_capital_eur DOUBLE PRECISION NOT NULL DEFAULT 4.0,
    trade_amount_eur DOUBLE PRECISION NOT NULL DEFAULT 4.0,
    z_entry_threshold DOUBLE PRECISION NOT NULL DEFAULT 1.25,
    min_net_profit_pct DOUBLE PRECISION NOT NULL DEFAULT 0.45,
    seeded_from_wise BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE monetise_config ADD COLUMN IF NOT EXISTS trade_amount_eur DOUBLE PRECISION NOT NULL DEFAULT 4.0;
ALTER TABLE monetise_config ADD COLUMN IF NOT EXISTS seeded_from_wise BOOLEAN NOT NULL DEFAULT FALSE;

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

CREATE TABLE IF NOT EXISTS monetise_mission (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    status TEXT NOT NULL DEFAULT 'IDLE',
    initial_eur DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    current_currency TEXT NOT NULL DEFAULT 'EUR',
    current_amount DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    entry_rate DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    completed_steps JSONB NOT NULL DEFAULT '[]'::jsonb,
    last_wise_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_event_message TEXT NOT NULL DEFAULT '',
    completed_missions_count INTEGER NOT NULL DEFAULT 0,
    total_realized_gain_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS monetise_cycle_history (
    id SERIAL PRIMARY KEY,
    closed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    section TEXT NOT NULL,
    venue TEXT NOT NULL,
    asset TEXT NOT NULL,
    start_eur DOUBLE PRECISION NOT NULL,
    exit_eur DOUBLE PRECISION NOT NULL,
    gain_eur DOUBLE PRECISION NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
"""


def compute_exact_fee_eur(gross_eur: float, fee_key: str) -> float:
    """Exact fee computation including 2-decimal cent rounding on Wise micro-swaps (e.g. €4.00 -> €0.02)."""
    prof = FEE_PROFILES.get(fee_key, FEE_PROFILES["wise"])
    raw_fee = gross_eur * (prof["fee_pct"] / 100.0)
    if fee_key == "wise":
        return max(prof["min_fee_eur"], round(raw_fee, 2))
    return round(raw_fee, 4)


def compute_roundtrip_fee_pct_for_lot(lot_eur: float, fee_key: str) -> Tuple[float, float]:
    """Return (total_roundtrip_fee_eur, effective_roundtrip_pct) for a specific micro-lot like €0.50 or €1.00."""
    lot = max(0.50, lot_eur)
    leg1 = compute_exact_fee_eur(lot, fee_key)
    leg2 = compute_exact_fee_eur(max(0.01, lot - leg1), fee_key)
    tot = round(leg1 + leg2, 4)
    pct = round((tot / lot) * 100.0, 3)
    return tot, pct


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
        await stocks.init_stock_tables(conn)
        await bitcoin.init_btc_tables(conn)
        cfg_exists = await conn.fetchval("SELECT COUNT(*) FROM monetise_config WHERE id = 1")
        if not cfg_exists:
            await conn.execute(
                """
                INSERT INTO monetise_config (
                    id, auto_pilot, fee_profile, initial_capital_eur,
                    trade_amount_eur, z_entry_threshold, min_net_profit_pct, seeded_from_wise
                ) VALUES (1, TRUE, 'wise', 4.0, 1.0, 1.25, 1.0, FALSE)
                """
            )
        m_exists = await conn.fetchval("SELECT COUNT(*) FROM monetise_mission WHERE id = 1")
        if not m_exists:
            await conn.execute("INSERT INTO monetise_mission (id) VALUES (1)")

    await refresh_market_rates(include_history=True)
    await poll_wise_live_balances()
    await detect_wise_real_changes()

    async with pool.acquire() as conn:
        cfg = await conn.fetchrow("SELECT * FROM monetise_config WHERE id = 1")
        if not cfg["seeded_from_wise"]:
            await sync_wallet_from_wise_or_default(conn)

    await record_equity_snapshot()
    await evaluate_autopilot_cycle()
    return pool


async def close_db() -> None:
    global pool
    if pool:
        await pool.close()
        pool = None


async def poll_wise_live_balances() -> Dict[str, Any]:
    """Read live Wise multi-currency balances using Read-Only token."""
    if not WISE_API_TOKEN:
        market_state["wise_connected"] = False
        return {"connected": False}

    headers = {
        "Authorization": f"Bearer {WISE_API_TOKEN}",
        "User-Agent": "danisc4rp4-monetise/1.0",
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        for env_name, base_url in (
            ("live", "https://api.transferwise.com"),
            ("sandbox", "https://api.sandbox.transferwise.tech"),
        ):
            try:
                p_resp = await client.get(f"{base_url}/v1/profiles", headers=headers)
                if p_resp.status_code != 200:
                    continue
                profiles = p_resp.json()
                if not profiles:
                    continue
                prof = next((p for p in profiles if p.get("type") == "personal"), profiles[0])
                pid = prof["id"]
                b_resp = await client.get(
                    f"{base_url}/v4/profiles/{pid}/balances?types=STANDARD",
                    headers=headers,
                )
                if b_resp.status_code != 200:
                    continue
                raw_balances = b_resp.json()
                jars = []
                tot_eur = 0.0
                for b in raw_balances:
                    ccy = b.get("currency", "EUR")
                    val = float(b.get("amount", {}).get("value", 0.0))
                    rate = 1.0 if ccy == "EUR" else float(market_state["rates"].get(ccy, 0.0))
                    eur_val = val if ccy == "EUR" else ((val / rate) if rate > 0 else 0.0)
                    tot_eur += eur_val
                    jars.append(
                        {
                            "currency": ccy,
                            "amount": round(val, 2),
                            "value_eur": round(eur_val, 2),
                            "rate": round(rate, 5),
                        }
                    )
                market_state["wise_connected"] = True
                market_state["wise_env"] = env_name
                market_state["wise_live_balances"] = jars
                market_state["wise_live_total_eur"] = round(tot_eur, 2)
                return {
                    "connected": True,
                    "environment": env_name,
                    "balances": jars,
                    "total_eur": round(tot_eur, 2),
                }
            except Exception as exc:
                logger.warning("Wise balance poll warning (%s): %s", env_name, exc)

    market_state["wise_connected"] = False
    return {"connected": False}


async def sync_wallet_from_wise_or_default(conn: asyncpg.Connection) -> float:
    """Seed engine balances & initial capital directly from real Wise balances (or €4.00 fallback)."""
    await poll_wise_live_balances()
    jars = market_state.get("wise_live_balances", [])
    tot_eur = float(market_state.get("wise_live_total_eur", 0.0))

    await conn.execute("DELETE FROM monetise_balances")
    await conn.execute("DELETE FROM monetise_trades")
    await conn.execute("DELETE FROM monetise_equity")

    all_ccys = ["EUR"] + CURRENCIES
    jar_map = {j["currency"]: j for j in jars}

    if market_state["wise_connected"] and jars:
        # Mirror exact Wise balances into engine
        for ccy in all_ccys:
            j = jar_map.get(ccy)
            amt = float(j["amount"]) if j else 0.0
            rate = 1.0 if ccy == "EUR" else float(market_state["rates"].get(ccy, 1.0))
            cost_eur = amt if ccy == "EUR" else (amt / rate if rate > 0 else 0.0)
            await conn.execute(
                """
                INSERT INTO monetise_balances (currency, amount, avg_entry_rate, cost_basis_eur)
                VALUES ($1, $2, $3, $4)
                """,
                ccy,
                amt,
                rate if amt > 0 else (1.0 if ccy == "EUR" else 0.0),
                cost_eur,
            )
        base_cap = round(tot_eur, 2) if tot_eur > 0 else 4.0
        default_lot = min(0.50, base_cap) if base_cap >= 0.50 else 0.50
        await conn.execute(
            """
            UPDATE monetise_config
            SET initial_capital_eur = $1,
                trade_amount_eur = $2,
                fee_profile = 'wise',
                seeded_from_wise = TRUE,
                updated_at = NOW()
            WHERE id = 1
            """,
            base_cap,
            round(default_lot, 2),
        )
        return base_cap

    # Fallback if Wise token not present: €4.00 micro-budget
    await conn.execute(
        "INSERT INTO monetise_balances (currency, amount, avg_entry_rate, cost_basis_eur) VALUES ('EUR', 4.0, 1.0, 4.0)"
    )
    for ccy in CURRENCIES:
        await conn.execute(
            "INSERT INTO monetise_balances (currency, amount, avg_entry_rate, cost_basis_eur) VALUES ($1, 0.0, 0.0, 0.0)",
            ccy,
        )
    await conn.execute(
        "UPDATE monetise_config SET initial_capital_eur = 4.0, trade_amount_eur = 4.0, fee_profile = 'wise', seeded_from_wise = TRUE WHERE id = 1"
    )
    return 4.0


def _compute_rsi(values: List[float], period: int = 14) -> float:
    if len(values) < period + 1:
        return 50.0
    gains, losses = [], []
    for i in range(-period, 0):
        diff = values[i] - values[i - 1]
        gains.append(diff if diff >= 0 else 0.0)
        losses.append(-diff if diff < 0 else 0.0)
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def recompute_signals(cfg: Dict[str, Any]) -> None:
    fee_key = cfg.get("fee_profile", "wise")
    lot_eur = max(0.50, float(cfg.get("trade_amount_eur", 0.50)))
    rt_fee_eur, roundtrip_pct = compute_roundtrip_fee_pct_for_lot(lot_eur, fee_key)
    leg1_fee_eur = compute_exact_fee_eur(lot_eur, fee_key)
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
        net_expected_edge = round(dev_pct - roundtrip_pct, 2)

        # Micro-lot (€1.00) concrete conversion preview with strict +€0.01 minimum net profit guard
        net_eur_in = max(0.01, lot_eur - leg1_fee_eur)
        lot_ccy_out = round(net_eur_in * rate, 2 if ccy != "JPY" else 0)
        # Require BOTH min_profit% AND at least +€0.01 real net cent gain after exit Wise fee
        target_net_eur_back = max(
            round(lot_eur + 0.01, 2),
            round(lot_eur * (1.0 + min_profit / 100.0), 2),
        )
        exit_fee_est = compute_exact_fee_eur(target_net_eur_back, fee_key)
        target_eur_gross_back = target_net_eur_back + exit_fee_est
        target_exit_rate = round((lot_ccy_out) / target_eur_gross_back, 4) if target_eur_gross_back > 0 else rate
        expected_net_eur_profit = round(lot_eur * (net_expected_edge / 100.0), 2)

        if z_score >= z_thresh and dev_pct >= required_move_pct:
            verdict = "BUY_CCY"
            verdict_label = f"CONVERT €{lot_eur:.2f} → {ccy}"
        elif z_score <= -z_thresh:
            verdict = "TAKE_PROFIT_EUR"
            verdict_label = f"STRONG {ccy} ({ccy} → EUR)"
        elif dev_pct > 0 and dev_pct < required_move_pct:
            verdict = "FEE_TRAP"
            verdict_label = f"FEE > GAIN (€{rt_fee_eur:.2f} RT)"
        else:
            verdict = "HOLD"
            verdict_label = "WAIT / HOLD"

        signals[ccy] = {
            "currency": ccy,
            "pair": f"EUR/{ccy}",
            "rate": round(rate, 4),
            "sma20": round(mean, 4),
            "std20": round(std, 4),
            "z_score": round(z_score, 2),
            "rsi14": rsi,
            "deviation_pct": round(dev_pct, 2),
            "lot_eur": round(lot_eur, 2),
            "lot_ccy_received": lot_ccy_out,
            "lot_roundtrip_fee_eur": round(rt_fee_eur, 2),
            "roundtrip_fee_pct": roundtrip_pct,
            "required_move_pct": required_move_pct,
            "target_exit_rate": target_exit_rate,
            "net_expected_edge_pct": net_expected_edge,
            "expected_net_eur_profit": expected_net_eur_profit,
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
                    rates_by_date = resp.json().get("rates", {})
                    hist: Dict[str, List[Dict[str, Any]]] = {c: [] for c in CURRENCIES}
                    for d_str in sorted(rates_by_date.keys()):
                        day_map = rates_by_date[d_str]
                        for c in CURRENCIES:
                            if c in day_map:
                                hist[c].append({"date": d_str, "rate": float(day_map[c])})
                    market_state["history"] = hist
            except Exception as exc:
                logger.warning("Historical ECB fetch warning: %s", exc)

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
                    market_state["source"] = "Live FX Feed + ECB 90d History"
            except Exception:
                pass

    market_state["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    cfg = await get_config()
    recompute_signals(cfg)


async def get_config() -> Dict[str, Any]:
    if pool is None:
        return {
            "auto_pilot": True,
            "fee_profile": "wise",
            "initial_capital_eur": 4.0,
            "trade_amount_eur": 4.0,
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


async def detect_wise_real_changes() -> Dict[str, Any]:
    """Compare current real Wise balances against last snapshot and auto-advance active guided mission."""
    if pool is None or not market_state.get("wise_connected"):
        return {"detected": False}

    curr_map = {
        j["currency"]: round(float(j["amount"]), 4)
        for j in market_state.get("wise_live_balances", [])
    }

    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM monetise_mission WHERE id = 1")
        if not row:
            return {"detected": False}

        prev_raw = row["last_wise_snapshot"]
        prev_map = json.loads(prev_raw) if isinstance(prev_raw, str) else dict(prev_raw or {})
        steps_raw = row["completed_steps"]
        completed_steps = json.loads(steps_raw) if isinstance(steps_raw, str) else list(steps_raw or [])

        if not prev_map:
            await conn.execute(
                "UPDATE monetise_mission SET last_wise_snapshot = $1::jsonb, updated_at = NOW() WHERE id = 1",
                json.dumps(curr_map),
            )
            return {"detected": False, "initialized": True}

        # Compute deltas across all currencies
        all_ccys = set(prev_map.keys()) | set(curr_map.keys())
        dropped = []
        gained = []
        for c in all_ccys:
            delta = round(curr_map.get(c, 0.0) - prev_map.get(c, 0.0), 4)
            if delta <= -0.05:
                dropped.append((c, -delta))
            elif delta >= 0.05:
                gained.append((c, delta))

        detected_msg = ""
        status_now = row["status"]
        init_eur = float(row["initial_eur"])
        cur_ccy = row["current_currency"]
        cur_amt = float(row["current_amount"])
        entry_rate = float(row["entry_rate"])
        done_cnt = int(row["completed_missions_count"])
        tot_gain = float(row["total_realized_gain_eur"])

        if dropped and gained:
            from_c, amt_out = sorted(dropped, key=lambda x: x[1], reverse=True)[0]
            to_c, amt_in = sorted(gained, key=lambda x: x[1], reverse=True)[0]
            now_str = dt.datetime.now(dt.timezone.utc).strftime("%d/%m %H:%M UTC")

            if from_c == "EUR" and to_c != "EUR":
                # Started a new real Wise mission EUR -> to_c!
                init_eur = round(amt_out, 2)
                cur_ccy = to_c
                cur_amt = round(amt_in, 4)
                entry_rate = float(market_state["rates"].get(to_c, 1.0))
                status_now = "ACTIVE"
                completed_steps = [
                    {
                        "step_num": 1,
                        "status": "DONE",
                        "from_currency": "EUR",
                        "to_currency": to_c,
                        "amount_in": init_eur,
                        "expected_out": round(amt_in, 2),
                        "instruction": f"Cambiato €{init_eur:.2f} EUR → {amt_in:.2f} {to_c}",
                        "detail": f"Rilevato automaticamente sul tuo conto Wise ({now_str})",
                        "progress_pct": 100,
                    }
                ]
                detected_msg = f"✓ Cambio rilevato su Wise: €{init_eur:.2f} EUR → {amt_in:.2f} {to_c}! Passo 1 completato."

            elif from_c != "EUR" and to_c == "EUR" and status_now == "ACTIVE":
                # Closed mission back to EUR!
                real_gain = round(amt_in - init_eur, 2)
                done_cnt += 1
                tot_gain = round(tot_gain + real_gain, 2)
                status_now = "IDLE"
                cur_ccy = "EUR"
                cur_amt = 0.0
                completed_steps = []
                sign = "+" if real_gain >= 0 else ""
                detected_msg = f"🎉 Ciclo chiuso su Wise! Ricevuti €{amt_in:.2f} ({sign}€{real_gain:.2f} netti). Pronto per il prossimo piano!"

            elif from_c != "EUR" and to_c != "EUR":
                # Cross-currency relay hop detected on Wise!
                cur_ccy = to_c
                cur_amt = round(amt_in, 4)
                entry_rate = float(market_state["rates"].get(to_c, 1.0))
                status_now = "ACTIVE"
                completed_steps.append(
                    {
                        "step_num": len(completed_steps) + 1,
                        "status": "DONE",
                        "from_currency": from_c,
                        "to_currency": to_c,
                        "amount_in": round(amt_out, 2),
                        "expected_out": round(amt_in, 2),
                        "instruction": f"Salto rilevato: {amt_out:.2f} {from_c} → {amt_in:.2f} {to_c}",
                        "detail": f"Rilevato automaticamente sul tuo conto Wise ({now_str})",
                        "progress_pct": 100,
                    }
                )
                detected_msg = f"✓ Salto rilevato su Wise: {amt_out:.2f} {from_c} → {amt_in:.2f} {to_c}!"

            await conn.execute(
                """
                UPDATE monetise_mission SET
                    status = $1,
                    initial_eur = $2,
                    current_currency = $3,
                    current_amount = $4,
                    entry_rate = $5,
                    completed_steps = $6::jsonb,
                    last_wise_snapshot = $7::jsonb,
                    last_event_message = $8,
                    completed_missions_count = $9,
                    total_realized_gain_eur = $10,
                    updated_at = NOW()
                WHERE id = 1
                """,
                status_now,
                init_eur,
                cur_ccy,
                cur_amt,
                entry_rate,
                json.dumps(completed_steps),
                json.dumps(curr_map),
                detected_msg,
                done_cnt,
                tot_gain,
            )
            return {"detected": True, "message": detected_msg}

        # No swap, just refresh snapshot if balances drifted slightly
        if curr_map != prev_map:
            await conn.execute(
                "UPDATE monetise_mission SET last_wise_snapshot = $1::jsonb, updated_at = NOW() WHERE id = 1",
                json.dumps(curr_map),
            )
        return {"detected": False}


async def get_guided_plan_snapshot() -> Dict[str, Any]:
    assert pool is not None
    cfg = await get_config()
    lot_eur = max(1.00, float(cfg.get("trade_amount_eur", 1.00)))
    async with pool.acquire() as conn:
        m = await conn.fetchrow("SELECT * FROM monetise_mission WHERE id = 1")
        peak_rows = await conn.fetch("SELECT symbol, peak_net_eur FROM monetise_slot_peaks WHERE section = 'fx'")
    slot_peaks = {r["symbol"]: float(r["peak_net_eur"] or 0.0) for r in peak_rows}
    wise_balances: Dict[str, float] = {}
    active_mission = None
    last_msg = ""
    completed_cnt = 0
    total_gain = 0.0
    if m:
        last_msg = m["last_event_message"] or ""
        completed_cnt = int(m["completed_missions_count"] or 0)
        total_gain = float(m["total_realized_gain_eur"] or 0.0)
        snap_raw = m["last_wise_snapshot"]
        if snap_raw:
            parsed_snap = json.loads(snap_raw) if isinstance(snap_raw, str) else dict(snap_raw)
            wise_balances = {k: float(v) for k, v in parsed_snap.items()}
        if m["status"] == "ACTIVE" and m["current_currency"] != "EUR":
            steps_raw = m["completed_steps"]
            active_mission = {
                "initial_eur": float(m["initial_eur"]),
                "current_currency": m["current_currency"],
                "current_amount": float(m["current_amount"]),
                "entry_rate": float(m["entry_rate"]),
                "updated_at": m["updated_at"],
                "completed_steps": json.loads(steps_raw) if isinstance(steps_raw, str) else list(steps_raw or []),
            }

    plan = build_guided_plan(
        lot_eur=lot_eur,
        currencies=CURRENCIES,
        live_rates=market_state["rates"],
        history=market_state["history"],
        fee_fn=compute_exact_fee_eur,
        active_mission=active_mission,
        slot_peaks=slot_peaks,
        wise_balances=wise_balances,
    )
    # Persist any new Trailing Take-Profit peak for FX slots
    for sl in (plan.get("slots") or []):
        if sl.get("trailing_armed") and float(sl.get("peak_net_eur") or 0.0) > slot_peaks.get(sl["symbol"], 0.0) + 1e-5:
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO monetise_slot_peaks (section, symbol, peak_net_eur, updated_at)
                    VALUES ('fx', $1, $2, NOW())
                    ON CONFLICT (section, symbol) DO UPDATE SET peak_net_eur = EXCLUDED.peak_net_eur, updated_at = NOW()
                    """,
                    sl["symbol"], float(sl["peak_net_eur"]),
                )
    plan["wise_connected"] = market_state["wise_connected"]
    wise_eur = next(
        (float(j.get("amount") or 0.0) for j in (market_state.get("wise_live_balances") or []) if j.get("currency") == "EUR"),
        None,
    )
    plan["wise_eur_cash"] = round(wise_eur, 2) if wise_eur is not None else None
    min_fx_lot = max(1.00, float(lot_eur))
    if (
        market_state["wise_connected"]
        and wise_eur is not None
        and len(plan.get("slots") or []) < int(plan.get("max_slots") or 5)
        and wise_eur < min_fx_lot
    ):
        plan["cash_warning"] = (
            f"💳 In attesa di liquidità EUR su Wise: €{wise_eur:.2f} disponibili "
            f"(minimo prossimo lotto €{min_fx_lot:.2f}). Riparte appena chiude una valuta."
        )
    else:
        plan["cash_warning"] = ""
    plan["last_event_message"] = last_msg
    plan["completed_missions_count"] = completed_cnt
    plan["total_realized_gain_eur"] = round(total_gain, 2)
    plan["updated_at"] = market_state["updated_at"]
    return plan


async def get_portfolio_snapshot() -> Dict[str, Any]:
    assert pool is not None
    cfg = await get_config()
    recompute_signals(cfg)
    fee_key = cfg["fee_profile"]
    fee_prof = FEE_PROFILES.get(fee_key, FEE_PROFILES["wise"])
    lot_eur = max(0.50, float(cfg.get("trade_amount_eur", 0.50)))
    rt_fee_eur, rt_fee_pct = compute_roundtrip_fee_pct_for_lot(lot_eur, fee_key)
    multihop_report = scan_multihop_cycles(
        currencies=CURRENCIES,
        live_rates=market_state["rates"],
        history=market_state["history"],
        lot_eur=lot_eur,
        fee_key=fee_key,
        fee_fn=compute_exact_fee_eur,
    )

    async with pool.acquire() as conn:
        bal_rows = await conn.fetch(
            "SELECT * FROM monetise_balances ORDER BY CASE WHEN currency='EUR' THEN 0 WHEN currency='GBP' THEN 1 ELSE 2 END, currency ASC"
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

    gp = await get_guided_plan_snapshot() if MONETISE_PROFILE in ("all", "trade") else {}
    sp: Dict[str, Any] = {}
    cp: Dict[str, Any] = {}
    ep: Dict[str, Any] = {}
    up: Dict[str, Any] = {}
    chp: Dict[str, Any] = {}
    chep: Dict[str, Any] = {}
    region_budgets: Dict[str, Any] = {}
    bp: Dict[str, Any] = {}
    if MONETISE_PROFILE == "hub":
        # Global Hub fetches live state from monetise-trade & monetise-crypto without running broker loops
        async with httpx.AsyncClient(timeout=2.5) as client:
            async def _fetch_child(url: str) -> Dict[str, Any]:
                try:
                    resp = await client.get(f"{url}/api/monetise/state")
                    if resp.status_code == 200:
                        return resp.json()
                except Exception:
                    pass
                return {}
            t_snap, c_snap = await asyncio.gather(
                _fetch_child(TRADE_SERVICE_URL),
                _fetch_child(CRYPTO_SERVICE_URL),
            )
        sp = t_snap.get("stock_plan") or {}
        cp = t_snap.get("commodities_plan") or {}
        ep = t_snap.get("etfs_plan") or {}
        up = t_snap.get("us_stocks_plan") or {}
        chp = t_snap.get("china_plan") or {}
        chep = t_snap.get("china_etfs_plan") or {}
        region_budgets = t_snap.get("region_budgets") or {}
        bp = c_snap.get("btc_plan") or {}
    else:
        if MONETISE_PROFILE in ("all", "trade"):
            t212_plans = await _get_t212_all_plans(lot_eur)
            sp = t212_plans["stocks"]
            cp = t212_plans["commodities"]
            ep = t212_plans["etfs"]
            up = t212_plans["us_stocks"]
            chp = t212_plans["china"]
            chep = t212_plans["china_etfs"]
            region_budgets = t212_plans.get("_region_budgets") or {}
        if MONETISE_PROFILE in ("all", "crypto"):
            bp = await bitcoin.get_btc_plan_snapshot(pool, lot_eur)

    return {
        "profile": MONETISE_PROFILE,
        "strategy_rules": {
            "loss_stop_pct": float(os.getenv("LOSS_STOP_PCT", "1.0")),
            "profit_trail_gain_pct": float(os.getenv("PROFIT_TRAIL_GAIN_PCT", "20.0")),
        },
        "config": {
            "auto_pilot": cfg["auto_pilot"],
            "fee_profile": fee_key,
            "fee_profile_label": fee_prof["name"],
            "fee_pct": fee_prof["fee_pct"],
            "roundtrip_fee_eur": rt_fee_eur,
            "roundtrip_fee_pct": rt_fee_pct,
            "initial_capital_eur": round(init_cap, 2),
            "trade_amount_eur": round(lot_eur, 2),
            "z_entry_threshold": float(cfg["z_entry_threshold"]),
            "min_net_profit_pct": float(cfg["min_net_profit_pct"]),
        },
        "summary": {
            "total_equity_eur": round(total_equity_eur, 2),
            "wise_live_total_eur": market_state["wise_live_total_eur"],
            "wise_connected": market_state["wise_connected"],
            "net_pnl_eur": round(net_pnl_eur, 2),
            "net_pnl_pct": round(net_pnl_pct, 2),
            "realized_pnl_eur": round(float(totals["realized"]), 2),
            "total_fees_paid_eur": round(float(totals["fees"]), 2),
            "trades_count": int(totals["cnt"]),
        },
        "market": {
            "source": market_state["source"],
            "wise_connected": market_state["wise_connected"],
            "updated_at": market_state["updated_at"],
            "signals": list(market_state["signals"].values()),
        },
        "balances": balances,
        "trades": trades,
        "equity_curve": equity_curve,
        "multihop": multihop_report,
        "guided_plan": gp,
        "stock_plan": sp,
        "commodities_plan": cp,
        "etfs_plan": ep,
        "us_stocks_plan": up,
        "china_plan": chp,
        "china_etfs_plan": chep,
        "region_budgets": region_budgets,
        "btc_plan": bp,
        "earnings": await get_earnings_dashboard(gp, sp, bp, cp=cp, ep=ep, up=up, chp=chp, chep=chep),
        "market_hours": stocks.get_market_hours_summary(),
    }


async def _get_t212_all_plans(lot_eur: float) -> Dict[str, Dict[str, Any]]:
    assert pool is not None
    if market_state["rates"].get("USD"):
        stocks.stock_market_state["eur_usd_rate"] = float(market_state["rates"]["USD"])
    return await stocks.get_t212_category_plans(pool, lot_eur)


async def get_earnings_dashboard(
    gp: Dict[str, Any],
    sp: Dict[str, Any],
    bp: Dict[str, Any],
    cp: Dict[str, Any] | None = None,
    ep: Dict[str, Any] | None = None,
    up: Dict[str, Any] | None = None,
    chp: Dict[str, Any] | None = None,
    chep: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Unified earnings dashboard across Wise FX, Trading 212 Stocks, and Kraken Pro Crypto."""
    assert pool is not None
    if MONETISE_PROFILE == "trade":
        sec_where = "WHERE section IN ('stocks', 'us_stocks', 'etfs', 'commodities', 'china', 'china_etfs')"
        allowed_sec_keys = {"stocks", "commodities", "etfs", "us_stocks", "china", "china_etfs"}
    elif MONETISE_PROFILE == "crypto":
        sec_where = "WHERE section = 'crypto'"
        allowed_sec_keys = {"crypto"}
    else:
        sec_where = ""
        allowed_sec_keys = {"stocks", "commodities", "etfs", "us_stocks", "china", "china_etfs", "crypto"}

    async with pool.acquire() as conn:
        all_rows = await conn.fetch(
            f"""
            SELECT closed_at, section, start_eur, exit_eur, gain_eur, note
            FROM monetise_cycle_history
            {sec_where}
            """
        )
        hist_rows = await conn.fetch(
            f"""
            SELECT id, closed_at, section, venue, asset, start_eur, exit_eur, gain_eur, note
            FROM monetise_cycle_history
            {sec_where}
            ORDER BY closed_at DESC, id DESC
            LIMIT 100
            """
        )

    def _cycle_fees_split(section: str, start_v: float, exit_v: float, note: str) -> tuple[float, float]:
        sec = str(section or "")
        if sec == "crypto":
            buy_f = round(start_v * 0.0040, 4)
            sell_rate = 0.0025 if "LIMIT Maker" in str(note or "") else 0.0040
            sell_f = round(exit_v * sell_rate, 4)
            return buy_f, sell_f
        if sec in ("us_stocks", "china"):
            return round(start_v * 0.0015, 4), round(exit_v * 0.0015, 4)
        return 0.0, 0.0

    def _cycle_fee_eur(section: str, start_v: float, exit_v: float, note: str) -> float:
        bf, sf = _cycle_fees_split(section, start_v, exit_v, note)
        return round(bf + sf, 4)

    fx_slots = list(gp.get("slots") or []) + list(gp.get("parked_slots") or [])
    st_slots = list(sp.get("slots") or []) + list(sp.get("parked_slots") or [])
    cp_slots = list((cp or {}).get("slots") or []) + list((cp or {}).get("parked_slots") or [])
    ep_slots = list((ep or {}).get("slots") or []) + list((ep or {}).get("parked_slots") or [])
    up_slots = list((up or {}).get("slots") or []) + list((up or {}).get("parked_slots") or [])
    ch_slots = list((chp or {}).get("slots") or []) + list((chp or {}).get("parked_slots") or [])
    che_slots = list((chep or {}).get("slots") or []) + list((chep or {}).get("parked_slots") or [])
    cr_slots = list(bp.get("slots") or []) + list(bp.get("parked_slots") or [])

    def _fmt_slots(slots_list: List[Dict[str, Any]], max_s: int, use_name: bool = False, empty_txt: str = "Nessuna") -> str:
        if not slots_list:
            return empty_txt
        labels = [str(s.get("name") if use_name else s.get("symbol")) for s in slots_list]
        return f"{', '.join(labels)} ({len(slots_list)}/{max_s})"

    def _cat_open(slots_list: List[Dict[str, Any]]) -> tuple[float, float]:
        if not slots_list:
            return 0.0, 0.0
        val = round(sum(float(s.get("current_value_eur") or 0.0) for s in slots_list), 2)
        cost = round(sum(float(s.get("start_eur") or 0.0) for s in slots_list), 2)
        return val, round(val - cost, 2)

    fx_gain = round(float(gp.get("total_realized_gain_eur") or 0.0), 2)
    fx_cycles = int(gp.get("completed_missions_count") or 0)
    fx_open, fx_unreal = _cat_open(fx_slots)

    st_total_t212_gain = round(float(sp.get("total_realized_gain_eur") or 0.0), 2)
    st_total_t212_cycles = int(sp.get("completed_missions_count") or 0)
    st_open, st_unreal = _cat_open(st_slots)
    cp_open, cp_unreal = _cat_open(cp_slots)
    ep_open, ep_unreal = _cat_open(ep_slots)
    up_open, up_unreal = _cat_open(up_slots)
    ch_open, ch_unreal = _cat_open(ch_slots)
    che_open, che_unreal = _cat_open(che_slots)

    # Split Trading 212 realized gains & cycles cleanly across all T212 categories
    cat_hist_gain: Dict[str, float] = {"commodities": 0.0, "etfs": 0.0, "us_stocks": 0.0, "china": 0.0, "china_etfs": 0.0}
    cat_hist_cycles: Dict[str, int] = {"commodities": 0, "etfs": 0, "us_stocks": 0, "china": 0, "china_etfs": 0}
    gross_gains_acc = 0.0
    gross_losses_acc = 0.0
    gains_price_acc = 0.0
    gains_fees_acc = 0.0
    losses_price_acc = 0.0
    losses_fees_acc = 0.0
    total_fees_acc = 0.0
    win_cycles = 0
    loss_cycles = 0
    breakeven_cycles = 0
    for r in all_rows:
        sec_k = str(r["section"] or "")
        s_eur = float(r["start_eur"] or 0.0)
        e_eur = float(r["exit_eur"] or 0.0)
        g_eur = float(r["gain_eur"] or 0.0)
        fee_v = _cycle_fee_eur(sec_k, s_eur, e_eur, str(r["note"] or ""))
        price_g = g_eur + fee_v
        total_fees_acc += fee_v
        if sec_k in cat_hist_gain:
            cat_hist_gain[sec_k] = round(cat_hist_gain[sec_k] + g_eur, 2)
            cat_hist_cycles[sec_k] += 1
        if g_eur > 0:
            win_cycles += 1
            gross_gains_acc += g_eur
            gains_price_acc += price_g
            gains_fees_acc += fee_v
        elif g_eur < 0:
            loss_cycles += 1
            gross_losses_acc += g_eur
            losses_price_acc += price_g
            losses_fees_acc += fee_v
        else:
            breakeven_cycles += 1
            losses_price_acc += price_g
            losses_fees_acc += fee_v

    other_t212_gain = round(sum(cat_hist_gain.values()), 2)
    other_t212_cycles = sum(cat_hist_cycles.values())
    st_gain = round(st_total_t212_gain - other_t212_gain, 2)
    st_cycles = max(0, st_total_t212_cycles - other_t212_cycles)

    cr_gain = round(float(bp.get("total_realized_gain_eur") or 0.0), 2)
    cr_cycles = int(bp.get("completed_missions_count") or 0)
    cr_open, cr_unreal = _cat_open(cr_slots)

    st_is_real = bool(sp.get("t212_connected") and sp.get("t212_env") == "live")
    total_realized = round(fx_gain + st_gain + other_t212_gain + cr_gain, 2)
    real_money_gain = round(fx_gain + cr_gain + (st_total_t212_gain if st_is_real else 0.0), 2)
    demo_gain = 0.0 if st_is_real else st_total_t212_gain
    total_cycles = fx_cycles + st_cycles + other_t212_cycles + cr_cycles
    total_open_eur = round(fx_open + st_open + cp_open + ep_open + up_open + ch_open + che_open + cr_open, 2)
    total_unrealized = round(fx_unreal + st_unreal + cp_unreal + ep_unreal + up_unreal + ch_unreal + che_unreal + cr_unreal, 2)

    history = []
    for r in hist_rows:
        s_v = float(r["start_eur"] or 0.0)
        e_v = float(r["exit_eur"] or 0.0)
        g_v = float(r["gain_eur"] or 0.0)
        bf_v, sf_v = _cycle_fees_split(str(r["section"] or ""), s_v, e_v, str(r["note"] or ""))
        start_r = round(s_v, 3)
        exit_r = round(e_v, 3)
        buy_fee_r = round(bf_v, 3)
        sell_fee_r = round(sf_v, 3)
        buy_price_r = round(start_r - buy_fee_r, 3)
        sell_price_r = round(exit_r + sell_fee_r, 3)
        f_v = bf_v + sf_v
        history.append(
            {
                "id": int(r["id"]),
                "closed_at": r["closed_at"].isoformat(),
                "section": r["section"],
                "venue": r["venue"],
                "asset": r["asset"],
                "buy_price_eur": buy_price_r,
                "buy_fee_eur": buy_fee_r,
                "start_eur": start_r,
                "gross_exit_eur": sell_price_r,
                "sell_fee_eur": sell_fee_r,
                "exit_eur": exit_r,
                "gain_eur": round(g_v, 3),
                "fee_eur": round(f_v, 3),
                "price_gain_eur": round(g_v + f_v, 3),
                "note": r["note"],
            }
        )

    # Build cumulative earnings curve (chronological)
    cum = 0.0
    curve = [{"label": "Start", "cum_eur": 0.0, "gain_eur": 0.0, "section": "start"}]
    for item in reversed(history):
        cum = round(cum + item["gain_eur"], 2)
        curve.append({
            "label": item["asset"],
            "ts": item["closed_at"],
            "cum_eur": cum,
            "gain_eur": item["gain_eur"],
            "section": item["section"],
        })

    gross_gains_eur = round(gross_gains_acc, 3)
    gross_losses_eur = round(gross_losses_acc, 3)
    net_from_history = round(gross_gains_eur + gross_losses_eur, 3)
    gains_price_eur = round(gains_price_acc, 3)
    gains_fees_eur = round(gains_fees_acc, 3)
    losses_price_eur = round(losses_price_acc, 3)
    losses_fees_eur = round(losses_fees_acc, 3)
    total_fees_eur = round(total_fees_acc, 3)
    total_price_gain_eur = round(net_from_history + total_fees_eur, 3)

    # Build "since last changes" view (2026-12-22 18:35 CET = 17:35 UTC, when -1% loss + Trade/Crypto split went live)
    cutoff_utc = dt.datetime(2026, 12, 22, 17, 35, 0, tzinfo=dt.timezone.utc)
    recent_sec_gain: Dict[str, float] = {"stocks": 0.0, "commodities": 0.0, "etfs": 0.0, "us_stocks": 0.0, "china": 0.0, "china_etfs": 0.0, "crypto": 0.0}
    recent_sec_cycles: Dict[str, int] = {"stocks": 0, "commodities": 0, "etfs": 0, "us_stocks": 0, "china": 0, "china_etfs": 0, "crypto": 0}
    r_gross_gains = r_gross_losses = r_gains_price = r_gains_fees = r_losses_price = r_losses_fees = r_total_fees = 0.0
    r_win = r_loss = r_be = 0
    for r in all_rows:
        ca = r["closed_at"]
        if ca is None:
            continue
        ca_utc = ca if ca.tzinfo else ca.replace(tzinfo=dt.timezone.utc)
        if ca_utc < cutoff_utc:
            continue
        sec_k = str(r["section"] or "")
        s_eur = float(r["start_eur"] or 0.0)
        e_eur = float(r["exit_eur"] or 0.0)
        g_eur = float(r["gain_eur"] or 0.0)
        fee_v = _cycle_fee_eur(sec_k, s_eur, e_eur, str(r["note"] or ""))
        price_g = g_eur + fee_v
        r_total_fees += fee_v
        if sec_k in recent_sec_gain:
            recent_sec_gain[sec_k] = round(recent_sec_gain[sec_k] + g_eur, 2)
            recent_sec_cycles[sec_k] += 1
        if g_eur > 0:
            r_win += 1
            r_gross_gains += g_eur
            r_gains_price += price_g
            r_gains_fees += fee_v
        elif g_eur < 0:
            r_loss += 1
            r_gross_losses += g_eur
            r_losses_price += price_g
            r_losses_fees += fee_v
        else:
            r_be += 1
            r_losses_price += price_g
            r_losses_fees += fee_v

    recent_history = [
        item for item in history
        if dt.datetime.fromisoformat(item["closed_at"]) >= cutoff_utc
    ]
    r_cum = 0.0
    recent_curve = [{"label": "Start", "cum_eur": 0.0, "gain_eur": 0.0, "section": "start"}]
    for item in reversed(recent_history):
        r_cum = round(r_cum + item["gain_eur"], 2)
        recent_curve.append({
            "label": item["asset"],
            "ts": item["closed_at"],
            "cum_eur": r_cum,
            "gain_eur": item["gain_eur"],
            "section": item["section"],
        })
    r_gross_gains_r = round(r_gross_gains, 3)
    r_gross_losses_r = round(r_gross_losses, 3)
    r_net = round(r_gross_gains_r + r_gross_losses_r, 3)
    r_total_fees_r = round(r_total_fees, 3)
    r_total_cycles = r_win + r_loss + r_be

    all_sections = [
            {
                "key": "stocks",
                "title": "Azioni EU (Trading 212)",
                "badge": "LIVE REALE" if st_is_real else ("DEMO AUTO" if sp.get("t212_connected") else "GUIDATA"),
                "is_real": st_is_real,
                "cycles": st_cycles,
                "realized_gain_eur": st_gain,
                "open_asset": _fmt_slots(st_slots, int(sp.get("max_slots") or 5), use_name=True, empty_txt="Nessuna"),
                "open_value_eur": st_open,
                "unrealized_pnl_eur": st_unreal,
                "auto_pilot": bool(sp.get("auto_trade_enabled")),
            },
            {
                "key": "commodities",
                "title": "Materie Prime (Trading 212)",
                "badge": "LIVE REALE" if st_is_real else "GUIDATA",
                "is_real": st_is_real,
                "cycles": cat_hist_cycles["commodities"],
                "realized_gain_eur": cat_hist_gain["commodities"],
                "open_asset": _fmt_slots(cp_slots, 2, use_name=True, empty_txt="Nessuna"),
                "open_value_eur": cp_open,
                "unrealized_pnl_eur": cp_unreal,
                "auto_pilot": bool(sp.get("auto_trade_enabled")),
            },
            {
                "key": "etfs",
                "title": "ETF EUR (Trading 212)",
                "badge": "LIVE REALE" if st_is_real else "GUIDATA",
                "is_real": st_is_real,
                "cycles": cat_hist_cycles["etfs"],
                "realized_gain_eur": cat_hist_gain["etfs"],
                "open_asset": _fmt_slots(ep_slots, 2, use_name=True, empty_txt="Nessuna"),
                "open_value_eur": ep_open,
                "unrealized_pnl_eur": ep_unreal,
                "auto_pilot": bool(sp.get("auto_trade_enabled")),
            },
            {
                "key": "us_stocks",
                "title": "Azioni USA (Trading 212)",
                "badge": "LIVE REALE" if st_is_real else "GUIDATA",
                "is_real": st_is_real,
                "cycles": cat_hist_cycles["us_stocks"],
                "realized_gain_eur": cat_hist_gain["us_stocks"],
                "open_asset": _fmt_slots(up_slots, 5, use_name=True, empty_txt="Nessuna"),
                "open_value_eur": up_open,
                "unrealized_pnl_eur": up_unreal,
                "auto_pilot": bool(sp.get("auto_trade_enabled")),
            },
            {
                "key": "china",
                "title": "Azioni Cina (Trading 212)",
                "badge": "LIVE REALE" if st_is_real else "GUIDATA",
                "is_real": st_is_real,
                "cycles": cat_hist_cycles["china"],
                "realized_gain_eur": cat_hist_gain["china"],
                "open_asset": _fmt_slots(ch_slots, 5, use_name=True, empty_txt="Nessuna"),
                "open_value_eur": ch_open,
                "unrealized_pnl_eur": ch_unreal,
                "auto_pilot": bool(sp.get("auto_trade_enabled")),
            },
            {
                "key": "china_etfs",
                "title": "ETF Cina (Trading 212)",
                "badge": "LIVE REALE" if st_is_real else "GUIDATA",
                "is_real": st_is_real,
                "cycles": cat_hist_cycles["china_etfs"],
                "realized_gain_eur": cat_hist_gain["china_etfs"],
                "open_asset": _fmt_slots(che_slots, 5, use_name=True, empty_txt="Nessuna"),
                "open_value_eur": che_open,
                "unrealized_pnl_eur": che_unreal,
                "auto_pilot": bool(sp.get("auto_trade_enabled")),
            },
            {
                "key": "crypto",
                "title": "Cripto (Kraken Pro)",
                "badge": "LIVE REALE" if bp.get("kraken_connected") else "SIMULAZIONE",
                "is_real": bool(bp.get("kraken_connected")),
                "cycles": cr_cycles,
                "realized_gain_eur": cr_gain,
                "open_asset": _fmt_slots(cr_slots, int(bp.get("max_slots") or 5), use_name=False, empty_txt="Nessuna"),
                "open_value_eur": cr_open,
                "unrealized_pnl_eur": cr_unreal,
                "auto_pilot": bool(bp.get("auto_sim_enabled")),
            },
    ]
    all_sections = [s for s in all_sections if s["key"] in allowed_sec_keys]
    recent_sections = [
        {
            **sec,
            "cycles": recent_sec_cycles.get(sec["key"], 0),
            "realized_gain_eur": recent_sec_gain.get(sec["key"], 0.0),
        }
        for sec in all_sections
    ]
    hub_summary = {
        "trade": {
            "realized_recent_eur": round(sum(recent_sec_gain[k] for k in ("stocks", "commodities", "etfs", "us_stocks", "china", "china_etfs")), 2),
            "cycles_recent": sum(recent_sec_cycles[k] for k in ("stocks", "commodities", "etfs", "us_stocks", "china", "china_etfs")),
            "open_value_eur": round(st_open + cp_open + ep_open + up_open + ch_open + che_open, 2),
            "unrealized_pnl_eur": round(st_unreal + cp_unreal + ep_unreal + up_unreal + ch_unreal + che_unreal, 2),
            "cash_eur": sp.get("t212_cash_eur"),
            "open_slots": len(st_slots) + len(cp_slots) + len(ep_slots) + len(up_slots) + len(ch_slots) + len(che_slots),
        },
        "crypto": {
            "realized_recent_eur": round(recent_sec_gain["crypto"], 2),
            "cycles_recent": recent_sec_cycles["crypto"],
            "open_value_eur": round(cr_open, 2),
            "unrealized_pnl_eur": round(cr_unreal, 2),
            "cash_eur": bp.get("kraken_eur_cash"),
            "open_slots": len(cr_slots),
        },
    }

    return {
        "total_realized_gain_eur": total_realized,
        "real_money_gain_eur": real_money_gain,
        "gross_gains_eur": gross_gains_eur,
        "gross_losses_eur": gross_losses_eur,
        "net_history_gain_eur": net_from_history,
        "gains_price_eur": gains_price_eur,
        "gains_fees_eur": gains_fees_eur,
        "losses_price_eur": losses_price_eur,
        "losses_fees_eur": losses_fees_eur,
        "total_price_gain_eur": total_price_gain_eur,
        "total_fees_eur": total_fees_eur,
        "win_cycles": win_cycles,
        "loss_cycles": loss_cycles,
        "breakeven_cycles": breakeven_cycles,
        "demo_gain_eur": demo_gain,
        "total_cycles": total_cycles,
        "total_open_value_eur": total_open_eur,
        "total_unrealized_pnl_eur": total_unrealized,
        "avg_gain_per_cycle_eur": round(total_realized / total_cycles, 3) if total_cycles > 0 else 0.0,
        "sections": all_sections,
        "hub_summary": hub_summary,
        "since_changes_label": "22/12/2026 18:35",
        "since_changes": {
            "total_realized_gain_eur": r_net,
            "real_money_gain_eur": r_net,
            "gross_gains_eur": r_gross_gains_r,
            "gross_losses_eur": r_gross_losses_r,
            "net_history_gain_eur": r_net,
            "gains_price_eur": round(r_gains_price, 3),
            "gains_fees_eur": round(r_gains_fees, 3),
            "losses_price_eur": round(r_losses_price, 3),
            "losses_fees_eur": round(r_losses_fees, 3),
            "total_price_gain_eur": round(r_net + r_total_fees_r, 3),
            "total_fees_eur": r_total_fees_r,
            "win_cycles": r_win,
            "loss_cycles": r_loss,
            "breakeven_cycles": r_be,
            "demo_gain_eur": 0.0,
            "total_cycles": r_total_cycles,
            "total_open_value_eur": total_open_eur,
            "total_unrealized_pnl_eur": total_unrealized,
            "avg_gain_per_cycle_eur": round(r_net / r_total_cycles, 3) if r_total_cycles > 0 else 0.0,
            "sections": recent_sections,
            "curve": recent_curve,
            "history": recent_history,
        },
        "curve": curve,
        "history": history,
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
                raise ValueError(f"Insufficient {from_ccy} balance ({float(src_row['amount']):.2f} available)")

            gross_eur = convert_to_eur_gross(from_ccy, amount_in)
            fee_eur = compute_exact_fee_eur(gross_eur, fee_key)
            if fee_eur >= gross_eur:
                raise ValueError("Amount too small relative to conversion fee")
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

            src_amt_before = float(src_row["amount"])
            src_cost_before = float(src_row["cost_basis_eur"])
            fraction = min(1.0, amount_in / src_amt_before) if src_amt_before > 0 else 1.0
            released_cost_eur = src_cost_before * fraction
            # When closing back to EUR, realize full cycle P&L against original EUR cost basis;
            # on cross-currency relay hops (CCY_A -> CCY_B), carry original EUR cost basis forward!
            if to_ccy == "EUR":
                realized_pnl_eur = (net_eur - released_cost_eur) if from_ccy != "EUR" else -fee_eur
            elif from_ccy == "EUR":
                realized_pnl_eur = -fee_eur
            else:
                realized_pnl_eur = -fee_eur

            new_src_amt = max(0.0, src_amt_before - amount_in)
            new_src_cost = max(0.0, src_cost_before - released_cost_eur) if new_src_amt > 1e-7 else 0.0

            await conn.execute(
                "UPDATE monetise_balances SET amount = $1, cost_basis_eur = $2, updated_at = NOW() WHERE currency = $3",
                new_src_amt,
                new_src_cost,
                from_ccy,
            )

            dst_amt_before = float(dst_row["amount"])
            dst_cost_before = float(dst_row["cost_basis_eur"])
            new_dst_amt = dst_amt_before + amount_out
            carried_cost_eur = released_cost_eur if from_ccy != "EUR" else amount_in
            new_dst_cost = (dst_cost_before + carried_cost_eur) if to_ccy != "EUR" else new_dst_amt
            new_avg_rate = (new_dst_amt / new_dst_cost) if (to_ccy != "EUR" and new_dst_cost > 0) else 1.0

            await conn.execute(
                "UPDATE monetise_balances SET amount = $1, cost_basis_eur = $2, avg_entry_rate = $3, updated_at = NOW() WHERE currency = $4",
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
    min_profit_pct = float(cfg["min_net_profit_pct"])
    z_thresh = float(cfg["z_entry_threshold"])
    lot_eur = max(0.50, float(cfg.get("trade_amount_eur", 0.50)))

    async with pool.acquire() as conn:
        bal_rows = await conn.fetch("SELECT * FROM monetise_balances")
    bal_map = {r["currency"]: dict(r) for r in bal_rows}
    eur_avail = float(bal_map.get("EUR", {}).get("amount", 0.0))

    # 1. Multi-Hop State Machine for held foreign currencies:
    #    Compare Cross-Currency RELAY HOP (CCY_A -> CCY_B) vs CYCLE CLOSE (CCY_A -> EUR)
    for ccy in CURRENCIES:
        row = bal_map.get(ccy)
        if not row or float(row["amount"]) <= 1e-4:
            continue
        amt = float(row["amount"])
        cost_eur = float(row["cost_basis_eur"])
        if cost_eur <= 0:
            continue
        gross_eur_now = convert_to_eur_gross(ccy, amt)
        hop_fee = compute_exact_fee_eur(gross_eur_now, fee_key)
        hop_fee_pct = (hop_fee / max(0.01, gross_eur_now)) * 100.0

        # Check if a direct cross-currency relay (ccy -> next_ccy) unlocks higher compounded edge
        best_relay = None
        for next_ccy in CURRENCIES:
            if next_ccy == ccy:
                continue
            if float(bal_map.get(next_ccy, {}).get("amount", 0.0)) > 1e-4:
                continue
            next_sig = market_state["signals"].get(next_ccy)
            if not next_sig or next_sig["z_score"] < z_thresh:
                continue
            cx = compute_cross_z_score(ccy, next_ccy, market_state["rates"], market_state["history"])
            if cx["z_cross"] >= (z_thresh + 0.35) and cx["dev_pct"] >= (2 * hop_fee_pct + min_profit_pct):
                if best_relay is None or cx["dev_pct"] > best_relay["dev_pct"]:
                    best_relay = {"next_ccy": next_ccy, **cx}

        if best_relay is not None:
            nxt = best_relay["next_ccy"]
            await execute_swap(
                from_ccy=ccy,
                to_ccy=nxt,
                amount_in=amt,
                mode="RELAY-HOP",
                reason=(
                    f"Multi-hop relay {ccy} → {nxt} (Cross Z=+{best_relay['z_cross']:.2f}σ, "
                    f"+{best_relay['dev_pct']:.2f}% cross edge, saved EUR fee leg)"
                ),
            )
            return

        # Strict €0.01 minimum real net-cent profit guard before closing back to EUR!
        net_eur_after_exit = round(gross_eur_now - hop_fee, 2)
        real_net_gain_eur = round(net_eur_after_exit - cost_eur, 2)
        net_gain_pct = ((net_eur_after_exit - cost_eur) / cost_eur) * 100.0
        if real_net_gain_eur >= 0.01 and net_gain_pct >= min_profit_pct:
            await execute_swap(
                from_ccy=ccy,
                to_ccy="EUR",
                amount_in=amt,
                mode="CYCLE-CLOSE",
                reason=f"Cycle closed → EUR +€{real_net_gain_eur:.2f} (+{net_gain_pct:.2f}% net after €{hop_fee:.2f} fee)",
            )
            return

    # 2. Check €1.00 micro-lot cycle start (EUR -> CCY_1) using BOTH direct 2-hop AND Multi-Hop Relay scanner!
    if eur_avail >= 0.50:
        trade_eur = round(min(eur_avail, lot_eur), 2)
        candidates = [
            sig
            for sig in market_state["signals"].values()
            if sig["verdict"] == "BUY_CCY"
            and float(bal_map.get(sig["currency"], {}).get("amount", 0.0)) <= 1e-4
        ]
        candidates.sort(key=lambda s: s["net_expected_edge_pct"], reverse=True)
        if candidates and trade_eur >= 0.50:
            best = candidates[0]
            ccy = best["currency"]
            await execute_swap(
                from_ccy="EUR",
                to_ccy=ccy,
                amount_in=trade_eur,
                mode="HOP-1",
                reason=f"2-hop start €{trade_eur:.2f} EUR → {ccy} (target ≥ €{trade_eur + 0.01:.2f} @ exit ≤ {best['target_exit_rate']})",
            )
            return

        # If no single 2-hop beats fees, launch the highest-ranked profitable Multi-Hop Relay (EUR -> A -> B -> ... -> EUR)
        mh = scan_multihop_cycles(
            currencies=CURRENCIES,
            live_rates=market_state["rates"],
            history=market_state["history"],
            lot_eur=trade_eur,
            fee_key=fee_key,
            fee_fn=compute_exact_fee_eur,
        )
        mh_ready = [
            r
            for r in mh.get("top_multihop_relays", [])
            if r["ready_now"]
            and round(r["expected_out_eur"] - trade_eur, 2) >= 0.01
            and float(bal_map.get(r["path"][1], {}).get("amount", 0.0)) <= 1e-4
        ]
        if mh_ready and trade_eur >= 0.50:
            best_mh = mh_ready[0]
            c1 = best_mh["path"][1]
            await execute_swap(
                from_ccy="EUR",
                to_ccy=c1,
                amount_in=trade_eur,
                mode="HOP-1",
                reason=(
                    f"Multi-hop start [{best_mh['path_label']}]: €{trade_eur:.2f} EUR → {c1} "
                    f"(projected €{best_mh['expected_out_eur']:.3f}, ≥ +€0.01 net)"
                ),
            )


async def record_equity_snapshot() -> None:
    if pool is None:
        return
    snap = await get_portfolio_snapshot()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO monetise_equity (total_equity_eur, net_pnl_eur, fees_paid_eur) VALUES ($1, $2, $3)",
            snap["summary"]["total_equity_eur"],
            snap["summary"]["net_pnl_eur"],
            snap["summary"]["total_fees_paid_eur"],
        )


async def run_comparative_backtest(
    z_threshold: float = 1.15,
    min_net_profit_pct: float = 0.35,
) -> Dict[str, Any]:
    """Run 90-day ECB backtest calibrated on the user's ACTUAL Wise budget and €4.00 micro-lot size."""
    cfg = await get_config()
    initial_capital = max(1.0, float(cfg.get("initial_capital_eur", 4.0)))
    lot_eur = max(0.50, min(initial_capital, float(cfg.get("trade_amount_eur", 0.50))))

    hist = market_state["history"]
    if not hist or not hist.get("USD"):
        await refresh_market_rates(include_history=True)
        hist = market_state["history"]

    dates = [x["date"] for x in hist.get("USD", [])]
    if len(dates) < 22:
        return {"dates": [], "wise": {}, "broker": {}}

    def _simulate(fee_key: str) -> Dict[str, Any]:
        eur = initial_capital
        holdings: Dict[str, Dict[str, float]] = {}
        trades = 0
        fees_eur = 0.0
        blocked_by_fees = 0
        curve = []

        _, rt_fee_pct = compute_roundtrip_fee_pct_for_lot(lot_eur, fee_key)

        for idx, d_str in enumerate(dates):
            if idx < 15:
                continue
            relay_hops = 0
            for ccy in list(holdings.keys()):
                ccy_series = hist.get(ccy, [])
                if idx >= len(ccy_series):
                    continue
                rate = ccy_series[idx]["rate"]
                pos = holdings[ccy]
                gross_eur = pos["amount"] / rate
                fee = compute_exact_fee_eur(gross_eur, fee_key)
                fee_pct_leg = (fee / max(0.01, gross_eur)) * 100.0

                # Multi-hop relay check during backtest (up to 3 hops per chain)
                relayed = False
                if pos.get("hops", 1) < 3 and gross_eur > pos["cost_eur"] * 1.002:
                    for nxt in CURRENCIES:
                        if nxt == ccy or nxt in holdings:
                            continue
                        nxt_series = hist.get(nxt, [])
                        if idx >= len(nxt_series):
                            continue
                        n_win = [nxt_series[j]["rate"] for j in range(max(0, idx - 15), idx + 1)]
                        n_mean = sum(n_win) / len(n_win)
                        n_std = math.sqrt(sum((x - n_mean) ** 2 for x in n_win) / len(n_win)) or (n_mean * 0.004)
                        n_rate = nxt_series[idx]["rate"]
                        n_z = (n_rate - n_mean) / n_std
                        n_dev = ((n_rate - n_mean) / n_mean) * 100.0
                        if n_z >= z_threshold and n_dev >= (2 * fee_pct_leg + min_net_profit_pct):
                            net_relay_eur = gross_eur - fee
                            holdings[nxt] = {
                                "amount": net_relay_eur * n_rate,
                                "cost_eur": pos["cost_eur"],
                                "hops": pos.get("hops", 1) + 1,
                            }
                            fees_eur += fee
                            trades += 1
                            relay_hops += 1
                            del holdings[ccy]
                            relayed = True
                            break
                if relayed:
                    continue

                net_eur = gross_eur - fee
                gain_pct = ((net_eur - pos["cost_eur"]) / pos["cost_eur"]) * 100.0
                if gain_pct >= min_net_profit_pct:
                    eur += net_eur
                    fees_eur += fee
                    trades += 1
                    del holdings[ccy]

            if eur >= 0.50:
                step_lot = min(eur, lot_eur)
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
                        if dev_pct >= (rt_fee_pct + min_net_profit_pct):
                            fee = compute_exact_fee_eur(step_lot, fee_key)
                            net_in = step_lot - fee
                            holdings[ccy] = {"amount": net_in * rate, "cost_eur": step_lot}
                            eur -= step_lot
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
        "initial_capital_eur": round(initial_capital, 2),
        "lot_eur": round(lot_eur, 2),
        "broker": _simulate("broker"),
        "wise": _simulate("wise"),
    }


async def fetch_private_wise_account() -> Dict[str, Any]:
    res = await poll_wise_live_balances()
    if not res.get("connected"):
        return {"connected": False, "reason": "WISE_API_TOKEN not configured or rejected"}
    cfg = await get_config()
    recompute_signals(cfg)
    lot_eur = max(1.0, float(cfg.get("trade_amount_eur", 4.0)))
    rt_fee_eur, rt_fee_pct = compute_roundtrip_fee_pct_for_lot(lot_eur, "wise")

    enriched = []
    for j in market_state["wise_live_balances"]:
        ccy = j["currency"]
        sig = market_state["signals"].get(ccy)
        if ccy == "EUR":
            best = [s for s in market_state["signals"].values() if s["verdict"] == "BUY_CCY"]
            if best:
                top = best[0]
                adv_status = "OPPORTUNITY"
                adv = f"Convert €{min(j['amount'], lot_eur):.2f} → {top['currency']} (target exit <= {top['target_exit_rate']})"
            else:
                adv_status = "HOLD"
                adv = f"Hold EUR — no pair beats Wise's €{rt_fee_eur:.2f} ({rt_fee_pct:.2f}%) round-trip fee on €{lot_eur:.2f}"
        elif sig:
            leg_fee = compute_exact_fee_eur(max(1.0, j["value_eur"]), "wise")
            strength = -sig["deviation_pct"]
            if sig["z_score"] <= -1.15 and strength > 0.6 and j["amount"] > 0:
                adv_status = "TAKE_PROFIT"
                adv = f"{ccy} strong (Z={sig['z_score']:+.2f}σ): favorable to convert {ccy} → EUR (fee ≈ €{leg_fee:.2f})"
            else:
                adv_status = "HOLD"
                adv = f"Hold {ccy} (EUR/{ccy}={j['rate']:.4f}) — swing ({strength:+.2f}%) below Wise fee target"
        else:
            adv_status = "HOLD"
            adv = "Hold balance"

        enriched.append(
            {
                "currency": ccy,
                "amount": j["amount"],
                "eur_equivalent": j["value_eur"],
                "live_eur_rate": j["rate"],
                "advice_status": adv_status,
                "advice": adv,
            }
        )

    return {
        "connected": True,
        "environment": market_state["wise_env"],
        "access_mode": "Read-Only Personal Token (Synced)",
        "total_equity_eur": market_state["wise_live_total_eur"],
        "balances": enriched,
        "checked_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }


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
            await asyncio.sleep(20)
            tick += 1
            await refresh_market_rates(include_history=(tick % 90 == 0))
            await poll_wise_live_balances()
            await detect_wise_real_changes()
            await evaluate_autopilot_cycle()
            if tick % 15 == 0:
                await record_equity_snapshot()
            await broadcast_snapshot()
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("FX background worker error: %s", exc)
