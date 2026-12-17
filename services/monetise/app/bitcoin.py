import asyncio
import base64
import datetime as dt
import hashlib
import hmac
import json
import math
import os
import time
import urllib.parse
from typing import Any, Dict, List

import asyncpg
import httpx

from . import gemma_brain
from .news_sentiment import get_news_signal
from .quant_core import (
    can_open_additional_lot,
    compute_entry_score,
    compute_progress_pct,
    compute_rolling_drawdown_bar,
    compute_target_sell_price,
    empirical_hit_stats as _empirical_hit_stats,
    evaluate_trailing_take_profit,
    is_rebound_ready,
    is_sell_ready,
    load_strategy_params,
    percentile_rank as _percentile_rank,
)

# Kraken Pro Maker (post-only LIMIT) fee: 0.25% per leg (vs 0.80% market taker!)
CRYPTO_FEE_PCT = 0.25
MAX_KRAKEN_ORDER_EUR = 3.50  # Strict hard safety cap per real Kraken order
MAX_CRYPTO_SLOTS = 5         # Up to 5 independent crypto lots on Kraken Pro
MAX_CRYPTO_TOTAL_SLOTS = 5   # Hard total cap on Kraken Pro
CRYPTO_PARK_THRESHOLD_PCT = 2.0  # Below -2.0%: park slot in recovery & unlock a slot for another dip crypto

KRAKEN_CREDS = os.getenv("KRAKEN_CREDS", "").strip()

# Exclude fiat currencies and pegged stablecoins (they don't swing +2% like real cryptos)
EXCLUDED_BASES = {
    "USD", "ZUSD", "GBP", "ZGBP", "CHF", "AUD", "CAD", "JPY", "ZJPY", "EUR", "ZEUR",
    "USDT", "USDC", "DAI", "EURT", "EURR", "EUROC", "EURC", "PYUSD", "USDS", "FDUSD",
    "RLUSD", "USDG", "USDE", "TUSD", "USDP", "GUSD", "AEUR", "EURI", "PAXG", "XAUT",
    "TBTC", "WBTC", "STETH", "WETH", "MSOL",
}

FRIENDLY_NAMES: Dict[str, str] = {
    "BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana", "XRP": "XRP",
    "ADA": "Cardano", "DOGE": "Dogecoin", "AVAX": "Avalanche", "DOT": "Polkadot",
    "LINK": "Chainlink", "LTC": "Litecoin", "BCH": "Bitcoin Cash", "UNI": "Uniswap",
    "AAVE": "Aave", "ATOM": "Cosmos", "NEAR": "NEAR Protocol", "SUI": "Sui",
    "XLM": "Stellar", "ALGO": "Algorand", "HBAR": "Hedera", "ARB": "Arbitrum",
    "OP": "Optimism", "APT": "Aptos", "FIL": "Filecoin", "ICP": "Internet Computer",
    "ETC": "Ethereum Classic", "POL": "Polygon", "INJ": "Injective", "RENDER": "Render",
    "TAO": "Bittensor", "PEPE": "Pepe", "SHIB": "Shiba Inu", "TRX": "TRON",
    "TON": "Toncoin", "KAS": "Kaspa", "FET": "Fetch.ai", "GRT": "The Graph",
    "MKR": "Maker", "LDO": "Lido DAO", "SEI": "Sei", "ENA": "Ethena",
    "WIF": "dogwifhat", "BONK": "Bonk", "ONDO": "Ondo", "CRV": "Curve",
    "COMP": "Compound", "SNX": "Synthetix", "SAND": "The Sandbox", "MANA": "Decentraland",
    "GALA": "Gala", "IMX": "Immutable", "VET": "VeChain", "XTZ": "Tezos",
    "EOS": "EOS", "FLOW": "Flow", "KSM": "Kusama", "ZEC": "Zcash", "DASH": "Dash",
}

crypto_market_state: Dict[str, Any] = {
    "pairs_meta": {},   # kraken_pair -> {pair, altname, base, symbol, name, ordermin, costmin, lot_decimals}
    "coins": {},        # symbol -> {...}
    "total_listed_eur": 0,
    "verified_liquid_count": 0,
    "updated_at": None,
    "source": "Kraken EU Verified Spot (EUR · 24/7)",
    "kraken_connected": False,
    "kraken_balances": {},  # normalized symbol -> float amount
    "kraken_open_orders": {},  # txid -> order dict
    "kraken_eur_cash": None,
    "slot_peaks": {},       # symbol -> peak_net_eur for Trailing TP
    "pending_buys": {},     # symbol -> {price, est_cost, name, pair}
    "pending_sells": {},    # symbol -> {start_eur, est_exit, name}
    "last_order_error": "",
    "last_auto_attempt_ts": 0.0,
}


def _kraken_sign(path: str, data: Dict[str, Any]) -> Dict[str, str] | None:
    if not KRAKEN_CREDS or ":" not in KRAKEN_CREDS:
        return None
    api_key, api_secret = KRAKEN_CREDS.split(":", 1)
    nonce = str(int(time.time() * 1000))
    data["nonce"] = nonce
    postdata = urllib.parse.urlencode(data)
    encoded = (nonce + postdata).encode("utf-8")
    message = path.encode("utf-8") + hashlib.sha256(encoded).digest()
    mac = hmac.new(base64.b64decode(api_secret), message, hashlib.sha512)
    sig = base64.b64encode(mac.digest()).decode("utf-8")
    return {
        "API-Key": api_key,
        "API-Sign": sig,
        "Content-Type": "application/x-www-form-urlencoded",
        "_postdata": postdata,
    }


async def _kraken_private_post(path: str, data: Dict[str, Any]) -> Dict[str, Any]:
    signed = _kraken_sign(path, dict(data))
    if not signed:
        return {"error": ["KRAKEN_CREDS not configured"]}
    postdata = signed.pop("_postdata")
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            r = await client.post(
                "https://api.kraken.com" + path,
                content=postdata.encode("utf-8"),
                headers=signed,
            )
            if r.status_code == 200:
                return r.json()
            return {"error": [f"HTTP {r.status_code}: {r.text[:160]}"]}
    except Exception as exc:
        return {"error": [str(exc)]}


async def poll_kraken_balances() -> None:
    if not KRAKEN_CREDS or ":" not in KRAKEN_CREDS:
        crypto_market_state["kraken_connected"] = False
        return
    res = await _kraken_private_post("/0/private/Balance", {})
    if res.get("error"):
        return
    raw_bal = res.get("result") or {}
    norm: Dict[str, float] = {}
    eur_cash = 0.0
    for asset, val_str in raw_bal.items():
        val = float(val_str or 0.0)
        if val <= 0:
            continue
        if asset in ("ZEUR", "EUR"):
            eur_cash += val
            continue
        sym = _normalize_symbol("", asset)
        norm[sym] = norm.get(sym, 0.0) + val
    crypto_market_state["kraken_connected"] = True
    crypto_market_state["kraken_balances"] = norm
    crypto_market_state["kraken_eur_cash"] = round(eur_cash, 2)

    # Also check OpenOrders and cancel any stale LIMIT order older than 4 minutes
    oo = await _kraken_private_post("/0/private/OpenOrders", {})
    if not oo.get("error"):
        open_map = (oo.get("result") or {}).get("open") or {}
        crypto_market_state["kraken_open_orders"] = open_map
        now_ts = time.time()
        for txid, od in list(open_map.items()):
            opentm = float(od.get("opentm") or now_ts)
            if now_ts - opentm > 240.0:
                await _kraken_private_post("/0/private/CancelOrder", {"txid": txid})


async def place_kraken_limit_order(
    pair: str,
    side: str,
    volume: float,
    price: float,
    lot_decimals: int = 4,
    pair_decimals: int = 3,
    fallback_market: bool = False,
) -> Dict[str, Any]:
    """Place a post-only LIMIT (Maker ~0.25% fee) order on Kraken Pro, with optional market fallback."""
    ld = max(0, min(8, lot_decimals))
    pd = max(0, min(6, pair_decimals))
    vol_str = f"{round(float(volume), ld):.{ld}f}"
    price_str = f"{round(float(price), pd):.{pd}f}"
    res = await _kraken_private_post(
        "/0/private/AddOrder",
        {
            "pair": pair,
            "type": side,
            "ordertype": "limit",
            "price": price_str,
            "volume": vol_str,
            "oflags": "post",
        },
    )
    errs = res.get("error") or []
    if not errs:
        crypto_market_state["last_order_error"] = ""
        return {"ok": True, "order_type": "limit_maker", "result": res.get("result") or {}}
    if fallback_market:
        return await place_kraken_market_order(pair, side, volume, lot_decimals)
    crypto_market_state["last_order_error"] = "; ".join(errs)
    return {"ok": False, "error": "; ".join(errs)}


async def place_kraken_market_order(pair: str, side: str, volume: float, lot_decimals: int = 4) -> Dict[str, Any]:
    vol_str = f"{round(float(volume), max(0, min(8, lot_decimals))):.{max(0, min(8, lot_decimals))}f}"
    res = await _kraken_private_post(
        "/0/private/AddOrder",
        {
            "pair": pair,
            "type": side,
            "ordertype": "market",
            "volume": vol_str,
        },
    )
    errs = res.get("error") or []
    if errs:
        crypto_market_state["last_order_error"] = "; ".join(errs)
        return {"ok": False, "error": "; ".join(errs)}
    crypto_market_state["last_order_error"] = ""
    return {"ok": True, "order_type": "market", "result": res.get("result") or {}}


def _normalize_symbol(wsname: str, base: str) -> str:
    if wsname and "/" in wsname:
        sym = wsname.split("/")[0].upper()
    else:
        sym = base.upper()
    if sym in ("XBT", "XXBT"):
        return "BTC"
    if sym == "XETH":
        return "ETH"
    if sym == "XXRP":
        return "XRP"
    if sym == "XLTC":
        return "LTC"
    if sym == "XXLM":
        return "XLM"
    if sym in ("XDG", "XXDG"):
        return "DOGE"
    if sym == "XZEC":
        return "ZEC"
    if sym == "XETC":
        return "ETC"
    return sym


def _fmt_price(p: float) -> str:
    if p >= 100:
        return f"€{p:,.2f}"
    if p >= 1:
        return f"€{p:.3f}"
    if p >= 0.01:
        return f"€{p:.4f}"
    return f"€{p:.6f}"


async def init_btc_tables(conn: asyncpg.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS monetise_btc_mission (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            status TEXT NOT NULL DEFAULT 'IDLE',
            symbol TEXT NOT NULL DEFAULT 'BTC',
            name TEXT NOT NULL DEFAULT 'Bitcoin',
            btc_qty DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            sats INTEGER NOT NULL DEFAULT 0,
            entry_price_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            initial_eur DOUBLE PRECISION NOT NULL DEFAULT 1.00,
            goal_eur DOUBLE PRECISION NOT NULL DEFAULT 1.01,
            started_at TIMESTAMPTZ,
            completed_steps_json TEXT NOT NULL DEFAULT '[]',
            recalc_count INTEGER NOT NULL DEFAULT 0,
            recalc_reason TEXT NOT NULL DEFAULT '',
            auto_sim_enabled BOOLEAN NOT NULL DEFAULT FALSE,
            last_event_message TEXT NOT NULL DEFAULT '',
            completed_missions_count INTEGER NOT NULL DEFAULT 0,
            total_realized_gain_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )
    await conn.execute(
        "INSERT INTO monetise_btc_mission (id) VALUES (1) ON CONFLICT (id) DO NOTHING"
    )
    await conn.execute(
        "ALTER TABLE monetise_btc_mission ADD COLUMN IF NOT EXISTS symbol TEXT NOT NULL DEFAULT 'BTC'"
    )
    await conn.execute(
        "ALTER TABLE monetise_btc_mission ADD COLUMN IF NOT EXISTS name TEXT NOT NULL DEFAULT 'Bitcoin'"
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS monetise_crypto_slots (
            symbol TEXT PRIMARY KEY,
            name TEXT NOT NULL DEFAULT '',
            pair TEXT NOT NULL DEFAULT '',
            qty DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            entry_price_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            initial_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            peak_net_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS monetise_lots (
            id SERIAL PRIMARY KEY,
            venue TEXT NOT NULL,
            category TEXT NOT NULL,
            symbol TEXT NOT NULL,
            t212_ticker TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL DEFAULT '',
            qty DOUBLE PRECISION NOT NULL,
            entry_price_eur DOUBLE PRECISION NOT NULL,
            cost_eur DOUBLE PRECISION NOT NULL,
            peak_net_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            status TEXT NOT NULL DEFAULT 'OPEN',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            closed_at TIMESTAMPTZ
        );
        """
    )
    # One-time seamless migration of existing monetise_crypto_slots rows into monetise_lots
    lot_cnt = await conn.fetchval("SELECT COUNT(*) FROM monetise_lots WHERE venue = 'kraken'")
    if not lot_cnt:
        old_slots = await conn.fetch("SELECT * FROM monetise_crypto_slots ORDER BY started_at ASC")
        for r in old_slots:
            if float(r["qty"] or 0.0) <= 0:
                continue
            await conn.execute(
                """
                INSERT INTO monetise_lots (venue, category, symbol, t212_ticker, name, qty, entry_price_eur, cost_eur, peak_net_eur, status, created_at)
                VALUES ('kraken', 'crypto', $1, $2, $3, $4, $5, $6, $7, 'OPEN', COALESCE($8, NOW()))
                """,
                r["symbol"],
                r["pair"] or "",
                r["name"] or FRIENDLY_NAMES.get(r["symbol"], r["symbol"]),
                float(r["qty"]),
                float(r["entry_price_eur"] or 0.0),
                float(r["initial_eur"] or 1.0),
                float(r["peak_net_eur"] or 0.0),
                r["started_at"],
            )


async def _load_kraken_eur_pairs(client: httpx.AsyncClient) -> None:
    r = await client.get("https://api.kraken.com/0/public/AssetPairs")
    if r.status_code != 200:
        return
    pairs = (r.json().get("result") or {})
    meta_map: Dict[str, Dict[str, str]] = {}
    for pair_key, info in pairs.items():
        if info.get("status") != "online" or ".d" in pair_key:
            continue
        if info.get("quote") not in ("ZEUR", "EUR"):
            continue
        sym = _normalize_symbol(info.get("wsname", ""), info.get("base", ""))
        if not sym or sym in EXCLUDED_BASES:
            continue
        meta_map[pair_key] = {
            "pair": pair_key,
            "altname": info.get("altname", pair_key),
            "base": info.get("base", ""),
            "symbol": sym,
            "name": FRIENDLY_NAMES.get(sym, sym),
            "ordermin": float(info.get("ordermin") or 0.0),
            "costmin": float(info.get("costmin") or 0.45),
            "lot_decimals": int(info.get("lot_decimals") or 4),
            "pair_decimals": int(info.get("pair_decimals") or 3),
        }
    crypto_market_state["pairs_meta"] = meta_map
    crypto_market_state["total_listed_eur"] = len(meta_map)


async def refresh_btc_market(include_history: bool = True) -> None:
    """Refresh ALL verified Kraken EUR cryptocurrencies in 1 batch ticker call + 90d OHLC on top liquid coins."""
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            if not crypto_market_state["pairs_meta"]:
                await _load_kraken_eur_pairs(client)

            pairs_meta = crypto_market_state["pairs_meta"]
            if not pairs_meta:
                return

            # Single batch call for ALL Kraken tickers
            r_tick = await client.get("https://api.kraken.com/0/public/Ticker")
            if r_tick.status_code != 200:
                return
            tick_res = r_tick.json().get("result") or {}

            existing_coins = crypto_market_state["coins"]
            new_coins: Dict[str, Dict[str, Any]] = {}

            for pair_key, meta in pairs_meta.items():
                td = tick_res.get(pair_key)
                if not td:
                    continue
                try:
                    price = float(td["c"][0])
                    ask = float(td["a"][0])
                    bid = float(td["b"][0])
                    open_24h = float(td["o"])
                    high_24h = float(td["h"][1])
                    low_24h = float(td["l"][1])
                    vol_base_24h = float(td["v"][1])
                except Exception:
                    continue
                if price <= 0 or ask <= 0 or bid <= 0:
                    continue

                vol_eur_24h = vol_base_24h * price
                spread_pct = ((ask - bid) / ask * 100.0) if ask > 0 else 99.0
                chg_24h = ((price - open_24h) / open_24h * 100.0) if open_24h > 0 else 0.0
                sym = meta["symbol"]

                # Keep all listed coins with at least €1,000 24h volume & reasonable spread (< 2.5%)
                if vol_eur_24h < 1000.0 or spread_pct > 2.5:
                    continue

                prev = existing_coins.get(sym, {})
                closes = prev.get("history_closes") or []
                highs = prev.get("history_highs") or []
                pct_rank = _percentile_rank(closes, price) if closes else 50
                sma20 = prev.get("sma20") or price
                high_90d = max(prev.get("high_90d") or price, price)
                low_90d = min(prev.get("low_90d") or price, price)

                # If duplicate symbol exists, keep the higher-volume pair
                if sym in new_coins and new_coins[sym]["vol_eur_24h"] >= vol_eur_24h:
                    continue

                new_coins[sym] = {
                    "symbol": sym,
                    "name": meta["name"],
                    "pair": pair_key,
                    "altname": meta["altname"],
                    "ordermin": meta["ordermin"],
                    "costmin": meta["costmin"],
                    "lot_decimals": meta["lot_decimals"],
                    "pair_decimals": meta["pair_decimals"],
                    "min_eur": round(max(meta["ordermin"] * price, meta["costmin"]), 2),
                    "price": price,
                    "ask": ask,
                    "bid": bid,
                    "spread_pct": round(spread_pct, 3),
                    "open_24h": open_24h,
                    "high_24h": high_24h,
                    "low_24h": low_24h,
                    "change_24h_pct": round(chg_24h, 2),
                    "vol_eur_24h": round(vol_eur_24h, 0),
                    "high_90d": high_90d,
                    "low_90d": low_90d,
                    "sma20": sma20,
                    "percentile_90d": pct_rank,
                    "history_closes": closes,
                    "history_highs": highs,
                }

            crypto_market_state["coins"] = new_coins
            crypto_market_state["verified_liquid_count"] = len(new_coins)
            crypto_market_state["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()

            # Fetch 90-day daily OHLC for top 16 most liquid verified coins (always including BTC, ETH, SOL, XRP)
            if include_history:
                ranked = sorted(new_coins.values(), key=lambda c: c["vol_eur_24h"], reverse=True)
                top_syms = []
                for must in ("BTC", "ETH", "SOL", "XRP", "ADA", "DOGE", "LINK", "AVAX"):
                    if must in new_coins and must not in top_syms:
                        top_syms.append(must)
                for c in ranked:
                    if len(top_syms) >= 16:
                        break
                    if c["symbol"] not in top_syms:
                        top_syms.append(c["symbol"])

                for sym in top_syms:
                    coin = new_coins.get(sym)
                    if not coin:
                        continue
                    try:
                        r_ohlc = await client.get(
                            f"https://api.kraken.com/0/public/OHLC?pair={coin['pair']}&interval=1440"
                        )
                        if r_ohlc.status_code == 200:
                            res = r_ohlc.json().get("result") or {}
                            candles = res.get(coin["pair"]) or (
                                next((v for k, v in res.items() if k != "last" and isinstance(v, list)), [])
                            )
                            last90 = candles[-90:]
                            closes = [float(c[4]) for c in last90 if len(c) >= 5]
                            highs = [float(c[2]) for c in last90 if len(c) >= 5]
                            if closes:
                                coin["history_closes"] = closes
                                coin["history_highs"] = highs
                                coin["high_90d"] = max(highs + [coin["price"]])
                                coin["low_90d"] = min(closes + [coin["price"]])
                                coin["sma20"] = sum(closes[-20:]) / len(closes[-20:])
                                coin["percentile_90d"] = _percentile_rank(closes, coin["price"])
                        await asyncio.sleep(0.18)
                    except Exception:
                        continue
    except Exception:
        pass


def _score_crypto_candidates(lot_eur: float) -> List[Dict[str, Any]]:
    base_lot = max(1.00, round(float(lot_eur), 2))
    fee_mult = 1.0 - (CRYPTO_FEE_PCT / 100.0)
    kraken_live = bool(crypto_market_state.get("kraken_connected"))

    out: List[Dict[str, Any]] = []
    for c in crypto_market_state["coins"].values():
        price = float(c["price"])
        if price <= 0:
            continue
        min_eur = float(c.get("min_eur") or 1.00)
        # When connected to real Kraken Pro, use exact pair minimum (+3% buffer) capped at MAX_KRAKEN_ORDER_EUR
        eff_lot = round(max(base_lot, min_eur * 1.03), 2) if kraken_live else base_lot
        eff_goal = round(eff_lot + 0.01, 2)
        net_buy = eff_lot * fee_mult
        qty = net_buy / price
        req_gross = (eff_goal + 0.001) / fee_mult
        target_price = req_gross / qty
        req_move_pct = ((target_price - price) / price) * 100.0

        highs = c.get("history_highs") or []
        closes = c.get("history_closes") or []
        has_hist = len(closes) >= 20
        stats = _empirical_hit_stats(highs or closes, target_price) if has_hist else {
            "hits_90d": 0, "total_days": 0, "hit_rate_pct": 0, "est_days": None
        }
        pct_rank = int(c.get("percentile_90d", 50))
        sma20 = float(c.get("sma20") or price)
        below_sma_pct = ((price - sma20) / sma20 * 100.0) if sma20 > 0 else 0.0

        # Good verified entry: has 90d history, tight spread (<0.30%), liquid (>€50k/24h), under safety cap,
        # discounted vs 90d/SMA20, target hit >= 10d, AND actively rebounding in green (no falling knives!)
        within_cap = (eff_lot <= MAX_KRAKEN_ORDER_EUR) if kraken_live else True
        kr_params = load_strategy_params()["kraken"]
        news_sig = get_news_signal(c["symbol"], sector="crypto", category="crypto")
        n_score = float(news_sig["score"])
        is_dip = (
            has_hist
            and within_cap
            and c["vol_eur_24h"] >= 50000
            and c["spread_pct"] <= 0.30
            and (pct_rank <= 55 or below_sma_pct <= -1.0)
            and stats["hits_90d"] >= 10
            and n_score > -9.5
            and is_rebound_ready(
                float(c.get("change_24h_pct") or 0.0),
                min_green_pct=kr_params["min_green_pct"],
                max_chase_pct=kr_params["max_chase_pct"],
            )
        )
        score = (
            compute_entry_score(
                stats["hits_90d"],
                pct_rank,
                day_change_pct=float(c.get("change_24h_pct") or 0.0),
                spread_pct=float(c.get("spread_pct") or 0.0),
                news_score=n_score,
            )
            if has_hist
            else 0.0
        )
        out.append({
            "symbol": c["symbol"],
            "name": c["name"],
            "pair": c["pair"],
            "news_score": n_score,
            "news_reason": news_sig["reason"],
            "ordermin": float(c.get("ordermin") or 0.0),
            "lot_decimals": int(c.get("lot_decimals") or 4),
            "min_eur": round(min_eur, 2),
            "eff_lot_eur": eff_lot,
            "eff_goal_eur": eff_goal,
            "price": price,
            "price_fmt": _fmt_price(price),
            "change_24h_pct": c["change_24h_pct"],
            "spread_pct": c["spread_pct"],
            "vol_eur_24h": c["vol_eur_24h"],
            "high_90d": c["high_90d"],
            "low_90d": c["low_90d"],
            "sma20": sma20,
            "percentile_90d": pct_rank,
            "qty": qty,
            "target_price": target_price,
            "target_price_fmt": _fmt_price(target_price),
            "req_move_pct": round(req_move_pct, 2),
            "hits_90d": stats["hits_90d"],
            "total_days": stats["total_days"],
            "est_days": stats["est_days"],
            "has_hist": has_hist,
            "is_dip": is_dip,
            "score": round(score, 2),
        })

    out.sort(key=lambda x: (x["is_dip"], x["has_hist"], x["score"], x["vol_eur_24h"]), reverse=True)
    return out


def _open_orders_by_symbol() -> Dict[str, List[Dict[str, Any]]]:
    """Map normalized symbol -> list of currently open Kraken limit orders."""
    res: Dict[str, List[Dict[str, Any]]] = {}
    for txid, od in (crypto_market_state.get("kraken_open_orders") or {}).items():
        descr = od.get("descr") or {}
        pair_str = str(descr.get("pair") or "").upper()
        # Match pair_str against coins
        matched_sym = None
        for sym, c in crypto_market_state["coins"].items():
            if pair_str in (str(c.get("pair") or "").upper(), str(c.get("altname") or "").upper(), f"{sym}EUR"):
                matched_sym = sym
                break
        if matched_sym:
            res.setdefault(matched_sym, []).append({
                "txid": txid,
                "type": descr.get("type", ""),
                "price": float(descr.get("price") or 0.0),
                "vol": float(od.get("vol") or 0.0),
            })
    return res


def _evaluate_crypto_slots(slot_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    fee_mult = 1.0 - (CRYPTO_FEE_PCT / 100.0)
    open_by_sym = _open_orders_by_symbol()
    sym_counts: Dict[str, int] = {}
    for r in slot_rows:
        s_key = str(r["symbol"]).upper()
        sym_counts[s_key] = sym_counts.get(s_key, 0) + 1
    sym_seen: Dict[str, int] = {}

    evaluated: List[Dict[str, Any]] = []
    for row in slot_rows:
        sym = str(row["symbol"]).upper()
        lot_id = row.get("id")
        base_name = row.get("name") or FRIENDLY_NAMES.get(sym, sym)
        sym_seen[sym] = sym_seen.get(sym, 0) + 1
        name = f"{base_name} #{sym_seen[sym]}" if sym_counts.get(sym, 0) > 1 else base_name
        qty = float(row["qty"])
        if qty <= 0:
            continue
        entry_price = float(row.get("entry_price_eur") or 1.0)
        start_eur = float(row.get("cost_eur") or row.get("initial_eur") or 1.0)
        m_goal_eur = round(start_eur + 0.01, 2)
        stored_peak = float(row.get("peak_net_eur") or 0.0)
        peak_key = f"{sym}#{lot_id}" if lot_id else sym
        mem_peak = float(crypto_market_state["slot_peaks"].get(peak_key) or 0.0)
        prev_peak = max(stored_peak, mem_peak)

        coin = crypto_market_state["coins"].get(sym)
        price = float(coin["price"]) if coin else entry_price
        sell_price = float(coin.get("bid") or price) if coin else price
        ask_price = float(coin.get("ask") or price) if coin else price
        highs = list((coin or {}).get("history_highs") or [])
        closes = list((coin or {}).get("history_closes") or [])

        gross_now = qty * sell_price
        exact_net_now = gross_now * fee_mult
        net_now = round(exact_net_now, 2)
        pnl_pct = ((sell_price - entry_price) / entry_price * 100.0) if entry_price > 0 else 0.0

        target_sell_price = compute_target_sell_price(start_eur, qty, exit_fee_pct=CRYPTO_FEE_PCT)
        stats = _empirical_hit_stats(highs or closes, target_sell_price)
        progress = compute_progress_pct(sell_price, entry_price, target_sell_price, inverse=False)
        dd = compute_rolling_drawdown_bar(pnl_pct, threshold_pct=CRYPTO_PARK_THRESHOLD_PCT)
        parked = pnl_pct <= -CRYPTO_PARK_THRESHOLD_PCT
        kr_p = load_strategy_params()["kraken"]
        created_at = row.get("created_at") or row.get("started_at")
        hours_held = 0.0
        if isinstance(created_at, dt.datetime):
            now_utc = dt.datetime.now(dt.timezone.utc)
            c_utc = created_at if created_at.tzinfo else created_at.replace(tzinfo=dt.timezone.utc)
            hours_held = max(0.0, (now_utc - c_utc).total_seconds() / 3600.0)
        kr_news = get_news_signal(sym, sector="crypto", category="crypto")
        tp = evaluate_trailing_take_profit(
            exact_net_eur=exact_net_now,
            start_eur=start_eur,
            peak_net_eur=prev_peak,
            min_net_buffer_eur=0.015,
            trail_drop_pct=kr_p["trail_drop_pct"],
            hours_held=hours_held,
            breakeven_exit_hours=kr_p["breakeven_exit_hours"],
            stop_loss_pct=kr_p["stop_loss_pct"],
            news_stop_loss_pct=kr_p["news_stop_loss_pct"],
            news_score=float(kr_news["score"]),
        )
        if tp["new_peak_net_eur"] > mem_peak:
            crypto_market_state["slot_peaks"][peak_key] = tp["new_peak_net_eur"]

        open_orders = open_by_sym.get(sym) or []
        evaluated.append({
            "lot_id": lot_id,
            "peak_key": peak_key,
            "symbol": sym,
            "name": name,
            "pair": (coin or {}).get("pair") or row.get("t212_ticker") or row.get("pair") or "",
            "qty": qty,
            "entry_price_eur": entry_price,
            "price": price,
            "sell_price": sell_price,
            "ask_price": ask_price,
            "price_fmt": _fmt_price(price),
            "start_eur": round(start_eur, 2),
            "goal_eur": m_goal_eur,
            "current_value_eur": net_now,
            "exact_net_eur": exact_net_now,
            "pnl_pct": round(pnl_pct, 2),
            "target_price_eur": target_sell_price,
            "target_price_fmt": _fmt_price(target_sell_price),
            "progress_pct": 100 if tp["armed"] else progress,
            "hits_90d": stats["hits_90d"],
            "total_days": stats["total_days"],
            "est_days": stats["est_days"],
            "recalc_threshold_pct": dd["recalc_threshold_pct"],
            "recalc_used_pct": dd["recalc_used_pct"],
            "recalc_checks_done": dd["recalc_checks_done"],
            "trailing_armed": tp["armed"],
            "trailing_should_sell": tp["should_sell"],
            "parked": parked,
            "peak_net_eur": round(tp["new_peak_net_eur"], 4),
            "trailing_floor_eur": tp["trailing_floor_eur"],
            "has_open_order": bool(open_orders),
            "open_orders": open_orders,
        })
    return evaluated


async def sync_kraken_slots(pool: asyncpg.Pool) -> None:
    """Reconcile live Kraken balances + open Maker LIMIT fills with independent monetise_lots rows and persist Trailing TP peaks."""
    if not crypto_market_state.get("kraken_connected") or not crypto_market_state.get("coins"):
        return
    balances = crypto_market_state.get("kraken_balances") or {}
    open_by_sym = _open_orders_by_symbol()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM monetise_lots WHERE venue = 'kraken' AND status = 'OPEN' ORDER BY id ASC"
        )
        lots_by_sym: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            lots_by_sym.setdefault(str(r["symbol"]).upper(), []).append(dict(r))

        # 1. Detect filled Maker LIMIT BUY orders (new independent lot when live qty exceeds tracked lots by >= €1.00)
        for sym, held_amt in balances.items():
            coin = crypto_market_state["coins"].get(sym)
            if not coin:
                continue
            price = float(coin["price"])
            sym_lots = lots_by_sym.get(sym) or []
            tracked_qty = sum(float(l["qty"]) for l in sym_lots)
            delta_qty = float(held_amt) - tracked_qty
            if delta_qty * price >= 1.00:
                pb = crypto_market_state["pending_buys"].pop(sym, None)
                entry_p = float((pb or {}).get("price") or price)
                init_eur = round(
                    float((pb or {}).get("est_cost") or (delta_qty * entry_p)) * (1.0 + CRYPTO_FEE_PCT / 100.0),
                    2,
                )
                name = coin["name"]
                new_row = await conn.fetchrow(
                    """
                    INSERT INTO monetise_lots (venue, category, symbol, t212_ticker, name, qty, entry_price_eur, cost_eur, peak_net_eur, status)
                    VALUES ('kraken', 'crypto', $1, $2, $3, $4, $5, $6, 0.0, 'OPEN')
                    RETURNING *
                    """,
                    sym, coin["pair"], name, float(delta_qty), entry_p, init_eur,
                )
                if new_row:
                    lots_by_sym.setdefault(sym, []).append(dict(new_row))
                lot_n = len(lots_by_sym.get(sym) or [])
                lot_sfx = f" (Lotto #{lot_n})" if lot_n > 1 else ""
                msg = f"🤖 Ordine LIMIT Maker (0.25% fee) eseguito su Kraken Pro: €{init_eur:.2f} di {name}{lot_sfx} ({delta_qty:.6f} {sym})!"
                await conn.execute(
                    "UPDATE monetise_btc_mission SET last_event_message = $1, updated_at = NOW() WHERE id = 1",
                    msg,
                )

            # Persist per-lot Trailing TP peak_net_eur
            for l in lots_by_sym.get(sym) or []:
                peak_key = f"{sym}#{l['id']}"
                mem_peak = float(crypto_market_state["slot_peaks"].get(peak_key) or 0.0)
                db_peak = float(l.get("peak_net_eur") or 0.0)
                if mem_peak > db_peak + 1e-5:
                    await conn.execute(
                        "UPDATE monetise_lots SET peak_net_eur = $1 WHERE id = $2",
                        mem_peak, l["id"],
                    )

        # 2. Detect filled Maker LIMIT SELL orders (full or independent single-lot partial sell)
        for sym, sym_lots in list(lots_by_sym.items()):
            if open_by_sym.get(sym):
                continue
            held_amt = float(balances.get(sym) or 0.0)
            coin = crypto_market_state["coins"].get(sym)
            price = float(coin["price"]) if coin else float(sym_lots[0]["entry_price_eur"] or 1.0)
            tracked_qty = sum(float(l["qty"]) for l in sym_lots)
            sold_qty = tracked_qty - held_amt

            lots_to_close: List[Dict[str, Any]] = []
            if held_amt * price < 0.30:
                lots_to_close = list(sym_lots)
            elif sold_qty > 0:
                ps_peek = crypto_market_state["pending_sells"].get(sym) or {}
                ps_lot_id = ps_peek.get("lot_id")
                matched = next((l for l in sym_lots if ps_lot_id and l["id"] == ps_lot_id), None)
                if not matched:
                    # Fallback: lowest-entry lot whose qty was sold
                    by_entry = sorted(sym_lots, key=lambda x: float(x["entry_price_eur"]))
                    matched = next((l for l in by_entry if sold_qty >= 0.5 * float(l["qty"])), None)
                if matched and sold_qty >= 0.5 * float(matched["qty"]):
                    lots_to_close = [matched]

            for lot in lots_to_close:
                ps = crypto_market_state["pending_sells"].pop(sym, None)
                start_eur = float(lot["cost_eur"] or 1.0)
                exit_eur = round(
                    float((ps or {}).get("est_exit") or (float(lot["qty"]) * price * (1.0 - CRYPTO_FEE_PCT / 100.0))),
                    2,
                )
                gain = round(exit_eur - start_eur, 2)
                name = lot["name"] or sym
                peak_note = ""
                if ps and ps.get("peak_eur"):
                    peak_note = f" · Picco €{float(ps['peak_eur']):.3f} → Inversione -{float(ps.get('drop_pct') or 0.0):.2f}%"
                msg = f"🎉 Vendita LIMIT Maker (0.25% fee) eseguita su Kraken Pro: {name} ({sym}) → €{exit_eur:.2f} ({gain:+.2f}€ netti){peak_note}!"
                await conn.execute(
                    "UPDATE monetise_lots SET status = 'CLOSED', closed_at = NOW() WHERE id = $1",
                    lot["id"],
                )
                crypto_market_state["slot_peaks"].pop(f"{sym}#{lot['id']}", None)
                await conn.execute(
                    """
                    UPDATE monetise_btc_mission
                    SET completed_missions_count = completed_missions_count + 1,
                        total_realized_gain_eur = total_realized_gain_eur + $1,
                        last_event_message = $2, updated_at = NOW()
                    WHERE id = 1
                    """,
                    gain, msg,
                )
                await conn.execute(
                    """
                    INSERT INTO monetise_cycle_history (section, venue, asset, start_eur, exit_eur, gain_eur, note)
                    VALUES ('crypto', 'Kraken Pro', $1, $2, $3, $4, $5)
                    """,
                    f"{name} ({sym})", start_eur, exit_eur, gain, msg,
                )
                asyncio.create_task(
                    gemma_brain.record_trade_lesson(
                        pool,
                        venue="kraken",
                        category="crypto",
                        symbol=str(sym),
                        name=str(name),
                        gain_eur=float(gain),
                        exit_reason="LIMIT Maker Fill",
                        news_score=float((get_news_signal(sym, "crypto") or {}).get("score") or 0.0),
                    )
                )


def build_btc_guided_plan(
    lot_eur: float,
    mission: Dict[str, Any] | None = None,
    slot_rows: List[Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    lot = max(1.00, round(float(lot_eur), 2))
    goal_eur = round(lot + 0.01, 2)
    auto_sim = bool((mission or {}).get("auto_sim_enabled", False))

    candidates = _score_crypto_candidates(lot)
    btc_coin = crypto_market_state["coins"].get("BTC")
    live_slots = _evaluate_crypto_slots(slot_rows or [])
    live_slots.sort(
        key=lambda s: (s["trailing_should_sell"], s["trailing_armed"], s["progress_pct"], s["pnl_pct"]),
        reverse=True,
    )
    active_slots = live_slots
    parked_slots: List[Dict[str, Any]] = []
    open_orders_count = len(crypto_market_state.get("kraken_open_orders") or {})
    held_syms = {s["symbol"] for s in live_slots}

    eur_cash = crypto_market_state.get("kraken_eur_cash")
    next_dip = next((c for c in candidates if c.get("is_dip")), None)
    min_needed = round(float((next_dip or {}).get("eff_lot_eur") or 2.50) + 0.10, 2)
    cash_warning = ""
    if (
        crypto_market_state.get("kraken_connected")
        and eur_cash is not None
        and len(active_slots) < MAX_CRYPTO_SLOTS
        and float(eur_cash) < min_needed
    ):
        cash_warning = (
            f"💳 In attesa di liquidità EUR su Kraken Pro: €{float(eur_cash):.2f} disponibili "
            f"(minimo prossimo ordine ~€{min_needed:.2f}). Riparte in automatico appena chiude un lotto."
        )

    base_meta = {
        "price_eur": btc_coin["price"] if btc_coin else 0.0,
        "change_24h_pct": btc_coin["change_24h_pct"] if btc_coin else 0.0,
        "total_listed_eur": crypto_market_state.get("total_listed_eur", 0),
        "verified_liquid_count": crypto_market_state.get("verified_liquid_count", 0),
        "fee_pct_per_leg": CRYPTO_FEE_PCT,
        "kraken_connected": bool(crypto_market_state.get("kraken_connected")),
        "kraken_eur_cash": eur_cash,
        "cash_warning": cash_warning,
        "last_order_error": crypto_market_state.get("last_order_error", ""),
        "auto_sim_enabled": auto_sim,
        "updated_at": crypto_market_state.get("updated_at"),
        "source": crypto_market_state.get("source"),
        "last_event_message": (mission or {}).get("last_event_message", ""),
        "completed_missions_count": (mission or {}).get("completed_missions_count", 0),
        "total_realized_gain_eur": (mission or {}).get("total_realized_gain_eur", 0.0),
        "slots": active_slots,
        "parked_slots": parked_slots,
        "max_slots": MAX_CRYPTO_SLOTS,
        "open_orders_count": open_orders_count,
        "trailing_tp_enabled": True,
        "maker_limit_enabled": True,
        "coins": candidates[:120],
    }

    if not candidates:
        return {
            **base_meta,
            "mode": "READY_TO_START",
            "action_status": "WAIT",
            "action_type": "WAIT",
            "symbol": "BTC",
            "name": "Bitcoin",
            "headline": "Caricamento criptovalute verificate (Kraken EUR)...",
            "subheadline": "Sto scaricando i prezzi live 24/7 e lo storico a 90 giorni di tutte le criptovalute verificate in Euro.",
            "start_eur": lot,
            "goal_eur": goal_eur,
            "current_value_eur": lot,
            "target_price_eur": 0.0,
            "recalculated": False,
            "recalc_reason": "",
            "steps": [],
        }

    # --- CASE A: HOLDING 1..MAX_CRYPTO_SLOTS VERIFIED CRYPTOS ---
    if live_slots:
        tot_start = round(sum(s["start_eur"] for s in live_slots), 2)
        tot_now = round(sum(s["current_value_eur"] for s in live_slots), 2)
        tot_goal = round(sum(s["goal_eur"] for s in live_slots), 2)

        # 1. Any slot triggered Trailing Take-Profit SELL?
        sell_slot = next((s for s in live_slots if s["trailing_should_sell"]), None)
        if sell_slot:
            gain_est = round(sell_slot["current_value_eur"] - sell_slot["start_eur"], 2)
            step_sell = {
                "step_num": 1,
                "status": "ACTION_NOW",
                "action": "SELL",
                "symbol": sell_slot["symbol"],
                "name": sell_slot["name"],
                "instruction": f"🚀 VENDI (Trailing TP) {sell_slot['qty']:.6f} {sell_slot['symbol']} ({sell_slot['name']}) → EUR",
                "detail": f"Picco €{sell_slot['peak_net_eur']:.2f} → incassi €{sell_slot['current_value_eur']:.2f} netti (+€{gain_est:.2f} reale, fee Maker 0.25%).",
                "progress_pct": 100,
                "hits_90d": sell_slot["hits_90d"],
            }
            return {
                **base_meta,
                "price_eur": sell_slot["price"],
                "mode": "ACTIVE_MISSION",
                "action_status": "ACTION_NOW",
                "action_type": "SELL",
                "symbol": sell_slot["symbol"],
                "name": sell_slot["name"],
                "headline": f"🚀 VENDI ADESSO (TRAILING TP): {sell_slot['name']} ({sell_slot['symbol']}) → €{sell_slot['current_value_eur']:.2f}",
                "subheadline": f"Obiettivo superato e picco catturato! Chiudo con ordine Maker LIMIT a +€{gain_est:.2f} netti reali.",
                "start_eur": tot_start,
                "goal_eur": tot_goal,
                "current_value_eur": tot_now,
                "target_price_eur": sell_slot["target_price_eur"],
                "recalculated": False,
                "recalc_reason": "",
                "steps": [step_sell],
            }

        # Pick primary focus slot from active slots (trailing armed first, then highest progress)
        display_slots = active_slots if active_slots else live_slots
        primary = sorted(display_slots, key=lambda s: (s["trailing_armed"], s["progress_pct"]), reverse=True)[0]
        steps: List[Dict[str, Any]] = []
        for idx, s in enumerate(active_slots, start=1):
            missing_pct = max(0.0, ((s["target_price_eur"] - s["price"]) / s["price"]) * 100.0) if s["price"] > 0 else 0.0
            est_txt = f" (~{s['est_days']}g stimati)" if s.get("est_days") else ""
            if s["trailing_armed"]:
                instr = f"🚀 TRAILING ATTIVO su {s['name']} ({s['symbol']}): picco €{s['peak_net_eur']:.2f}, floor €{s['trailing_floor_eur']:.2f}"
                det = f"Profitto già blindato! Lascio correre finché sale; vendo automaticamente se arretra dello 0.50% dal picco."
            else:
                instr = f"Lotto #{idx}: tieni {s['name']} ({s['symbol']}) fino a ≥ {s['target_price_fmt']}"
                det = (
                    f"Sotto ingresso di {s['pnl_pct']:+.2f}% (live {s['price_fmt']} → target {s['target_price_fmt']})."
                    if s["pnl_pct"] < 0
                    else f"Sopra ingresso ({s['pnl_pct']:+.2f}% · live {s['price_fmt']}, manca +{missing_pct:.2f}%)."
                )
            steps.append({
                "step_num": idx,
                "status": "WAITING",
                "action": "SELL",
                "symbol": s["symbol"],
                "name": s["name"],
                "instruction": instr,
                "detail": det,
                "progress_pct": s["progress_pct"],
                "pnl_pct": s["pnl_pct"],
                "hits_90d": s["hits_90d"],
            })
        if len(active_slots) < MAX_CRYPTO_SLOTS:
            free_c = MAX_CRYPTO_SLOTS - len(active_slots)
            steps.append({
                "step_num": len(active_slots) + 1,
                "status": "UPCOMING",
                "action": "BUY",
                "symbol": "",
                "name": "",
                "instruction": f"Slot libero ({len(active_slots)}/{MAX_CRYPTO_SLOTS} attivi): pronto ad aprire {free_c} nuova cripto verde in salita",
                "detail": "Appena una cripto verificata gira in verde (≥ +0.10%), entra automaticamente con ordine LIMIT Maker (0.25% fee).",
                "progress_pct": 0,
                "hits_90d": 0,
            })

        headline = (
            f"🚀 TRAILING TP ATTIVO su {primary['name']} ({primary['symbol']}) · {len(active_slots)}/{MAX_CRYPTO_SLOTS} slot attivi"
            if primary["trailing_armed"]
            else f"ATTIVI {len(active_slots)}/{MAX_CRYPTO_SLOTS} SLOT: {', '.join(s['symbol'] for s in active_slots) or 'in attesa cripto verde'}"
        )
        subheadline = (
            f"Valore netto totale portafoglio: €{tot_now:.2f} su €{tot_start:.2f} investiti. "
            + (f"{len(parked_slots)} cripto tornata nel mucchio (rientra appena risale). " if parked_slots else "")
            + f"Ordini Maker LIMIT (0.25% fee) + Trailing TP attivi 24/7"
            + (f" · {open_orders_count} ordine LIMIT in book." if open_orders_count else ".")
        )
        return {
            **base_meta,
            "price_eur": primary["price"],
            "mode": "ACTIVE_MISSION",
            "action_status": "WAIT",
            "action_type": "WAIT",
            "symbol": primary["symbol"],
            "name": primary["name"],
            "headline": headline,
            "subheadline": subheadline,
            "start_eur": tot_start,
            "goal_eur": tot_goal,
            "current_value_eur": tot_now,
            "target_price_eur": primary["target_price_eur"],
            "recalculated": False,
            "recalc_reason": "",
            "steps": steps,
        }

    # --- CASE B: IDLE (0 SLOTS — PICK THE #1 BEST VERIFIED CRYPTO RIGHT NOW) ---
    best = next((c for c in candidates if c["symbol"] not in held_syms), candidates[0])
    eff_lot = float(best.get("eff_lot_eur") or lot)
    eff_goal = float(best.get("eff_goal_eur") or goal_eur)
    if best["is_dip"]:
        est_txt = f" (~{best['est_days']}g stimati)" if best.get("est_days") else ""
        step1 = {
            "step_num": 1,
            "status": "ACTION_NOW",
            "action": "BUY",
            "symbol": best["symbol"],
            "name": best["name"],
            "instruction": f"Compra €{eff_lot:.2f} di {best['name']} ({best['symbol']}/EUR) con LIMIT Maker",
            "detail": f"Prezzo live {best['price_fmt']} (minimo Kraken €{best['min_eur']:.2f}, fee Maker {CRYPTO_FEE_PCT:.2f}%, spread {best['spread_pct']:.2f}%). Più conveniente del {100 - best['percentile_90d']}% degli ultimi 90g.",
            "progress_pct": max(15, 100 - best["percentile_90d"]),
            "hits_90d": best["hits_90d"],
        }
        step2 = {
            "step_num": 2,
            "status": "UPCOMING",
            "action": "SELL",
            "symbol": best["symbol"],
            "name": best["name"],
            "instruction": f"Quando {best['name']} sale a ≥ {best['target_price_fmt']} (+{best['req_move_pct']:.2f}%), attiva Trailing TP e vendi",
            "detail": f"Incassi ≥ €{eff_goal:.2f} netti (+€0.01 minimo garantito). Prezzo toccato {best['hits_90d']}/{best['total_days']}g in 90g{est_txt}.",
            "progress_pct": 0,
            "hits_90d": best["hits_90d"],
        }
        return {
            **base_meta,
            "price_eur": best["price"],
            "mode": "READY_TO_START",
            "action_status": "ACTION_NOW",
            "action_type": "BUY",
            "symbol": best["symbol"],
            "name": best["name"],
            "headline": f"COMPRA ADESSO (MAKER 0.25%): €{eff_lot:.2f} di {best['name']} ({best['symbol']})",
            "subheadline": (
                f"Migliore tra {crypto_market_state['verified_liquid_count']} cripto verificate su Kraken (fino a {MAX_CRYPTO_SLOTS} slot paralleli). "
                f"Serve solo +{best['req_move_pct']:.2f}% (a {best['target_price_fmt']}) per armare il Trailing TP."
            ),
            "start_eur": eff_lot,
            "goal_eur": eff_goal,
            "current_value_eur": eff_lot,
            "target_price_eur": best["target_price"],
            "recalculated": False,
            "recalc_reason": "",
            "steps": [step1, step2],
        }

    step_watch = {
        "step_num": 1,
        "status": "WAITING",
        "action": "BUY",
        "symbol": best["symbol"],
        "name": best["name"],
        "instruction": f"Aspetta un piccolo calo su {best['name']} ({best['symbol']}) o un'altra cripto verificata",
        "detail": f"Le principali criptovalute verificate sono tutte vicine ai massimi a 90 giorni. Appena una scende in zona sconto scatterà l'ordine LIMIT Maker.",
        "progress_pct": max(5, 100 - best["percentile_90d"]),
        "hits_90d": best["hits_90d"],
    }
    return {
        **base_meta,
        "price_eur": best["price"],
        "mode": "READY_TO_START",
        "action_status": "WAIT",
        "action_type": "WAIT",
        "symbol": best["symbol"],
        "name": best["name"],
        "headline": "ASPETTA: nessuna cripto verificata è a sconto adesso",
        "subheadline": f"Monitoraggio 24/7 attivo su {crypto_market_state['verified_liquid_count']} cripto EUR · Maker 0.25% · {MAX_CRYPTO_SLOTS} slot.",
        "start_eur": lot,
        "goal_eur": goal_eur,
        "current_value_eur": lot,
        "target_price_eur": best["target_price"],
        "recalculated": False,
        "recalc_reason": "",
        "steps": [step_watch],
    }


async def get_btc_plan_snapshot(pool: asyncpg.Pool, lot_eur: float) -> Dict[str, Any]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM monetise_btc_mission WHERE id = 1")
        slot_rows = await conn.fetch(
            "SELECT * FROM monetise_lots WHERE venue = 'kraken' AND status = 'OPEN' ORDER BY id ASC"
        )
    mission: Dict[str, Any] | None = None
    if row:
        mission = {
            "status": row["status"],
            "symbol": row["symbol"] or "BTC",
            "name": row["name"] or "Bitcoin",
            "btc_qty": float(row["btc_qty"]),
            "sats": int(row["sats"]),
            "entry_price_eur": float(row["entry_price_eur"]),
            "initial_eur": float(row["initial_eur"]),
            "goal_eur": float(row["goal_eur"]),
            "completed_steps": json.loads(row["completed_steps_json"] or "[]"),
            "recalc_count": int(row["recalc_count"]),
            "recalc_reason": row["recalc_reason"],
            "auto_sim_enabled": bool(row["auto_sim_enabled"]),
            "last_event_message": row["last_event_message"],
            "completed_missions_count": int(row["completed_missions_count"]),
            "total_realized_gain_eur": round(float(row["total_realized_gain_eur"]), 2),
        }
    return build_btc_guided_plan(lot_eur=lot_eur, mission=mission, slot_rows=[dict(r) for r in slot_rows])


async def confirm_btc_buy(
    pool: asyncpg.Pool,
    amount_eur: float = 1.00,
    auto: bool = False,
    symbol: str | None = None,
) -> Dict[str, Any]:
    sym = (symbol or "").upper().strip()
    if not sym or sym not in crypto_market_state["coins"]:
        plan = await get_btc_plan_snapshot(pool, amount_eur)
        sym = plan.get("symbol") or "BTC"
    coin = crypto_market_state["coins"].get(sym)
    if not coin or float(coin.get("price", 0)) <= 0:
        raise ValueError(f"Criptovaluta non disponibile: {sym}")

    price = float(coin["price"])
    name = coin["name"]
    lot = max(1.00, round(float(amount_eur), 2))
    goal = round(lot + 0.01, 2)
    fee_mult = 1.0 - (CRYPTO_FEE_PCT / 100.0)
    qty = (lot * fee_mult) / price
    prefix = "🤖 Acquisto simulato in automatico" if auto else "Acquisto registrato"
    msg = f"{prefix}: €{lot:.2f} di {name} ({sym}) a {_fmt_price(price)}. Ora monitoro 24/7 con Trailing TP ≥ €{goal:.2f}!"
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO monetise_lots (venue, category, symbol, t212_ticker, name, qty, entry_price_eur, cost_eur, peak_net_eur, status)
            VALUES ('kraken', 'crypto', $1, $2, $3, $4, $5, $6, 0.0, 'OPEN')
            """,
            sym, coin.get("pair") or "", name, qty, price, lot,
        )
        await conn.execute(
            "UPDATE monetise_btc_mission SET last_event_message = $1, updated_at = NOW() WHERE id = 1",
            msg,
        )
    return await get_btc_plan_snapshot(pool, lot)


async def confirm_btc_sell(pool: asyncpg.Pool, lot_eur: float = 1.00, auto: bool = False, symbol: str | None = None) -> Dict[str, Any]:
    async with pool.acquire() as conn:
        if symbol:
            row = await conn.fetchrow(
                "SELECT * FROM monetise_lots WHERE venue = 'kraken' AND status = 'OPEN' AND symbol = $1 ORDER BY entry_price_eur ASC LIMIT 1",
                symbol.upper(),
            )
        else:
            row = await conn.fetchrow(
                "SELECT * FROM monetise_lots WHERE venue = 'kraken' AND status = 'OPEN' ORDER BY id ASC LIMIT 1"
            )
        if not row:
            return await get_btc_plan_snapshot(pool, lot_eur)
        sym = row["symbol"]
        name = row["name"] or sym
        coin = crypto_market_state["coins"].get(sym)
        price = float((coin or {}).get("bid") or (coin or {}).get("price") or row["entry_price_eur"] or 1.0)
        fee_mult = 1.0 - (CRYPTO_FEE_PCT / 100.0)
        net_eur = round(float(row["qty"]) * price * fee_mult, 2)
        gain = round(net_eur - float(row["cost_eur"]), 2)
        prefix = "🎉 Vendita simulata in automatico!" if auto else "🎉 Missione Cripto completata!"
        msg = f"{prefix} Venduto {name} ({sym}) a {_fmt_price(price)} → €{net_eur:.2f} ({gain:+.2f}€ netti)."
        await conn.execute("UPDATE monetise_lots SET status = 'CLOSED', closed_at = NOW() WHERE id = $1", row["id"])
        crypto_market_state["slot_peaks"].pop(f"{sym}#{row['id']}", None)
        await conn.execute(
            """
            UPDATE monetise_btc_mission
            SET status = 'IDLE',
                completed_missions_count = completed_missions_count + 1,
                total_realized_gain_eur = total_realized_gain_eur + $1,
                last_event_message = $2, updated_at = NOW()
            WHERE id = 1
            """,
            gain, msg,
        )
        await conn.execute(
            """
            INSERT INTO monetise_cycle_history (section, venue, asset, start_eur, exit_eur, gain_eur, note)
            VALUES ('crypto', 'Kraken Sim', $1, $2, $3, $4, $5)
            """,
            f"{name} ({sym})", float(row["cost_eur"]), net_eur, gain, msg,
        )
    return await get_btc_plan_snapshot(pool, lot_eur)


async def set_btc_auto_sim(pool: asyncpg.Pool, enabled: bool) -> None:
    msg = (
        f"🤖 Auto-Pilot Cripto 24/7 ATTIVO: ordini LIMIT Maker (0.25% fee), Trailing TP e fino a {MAX_CRYPTO_SLOTS} lotti indipendenti."
        if enabled
        else "⏸️ Auto-Pilot Cripto in PAUSA (modalità guidata manuale)."
    )
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE monetise_btc_mission SET auto_sim_enabled = $1, last_event_message = $2, updated_at = NOW() WHERE id = 1",
            bool(enabled), msg,
        )


async def reset_btc_mission(pool: asyncpg.Pool, lot_eur: float = 1.00) -> Dict[str, Any]:
    async with pool.acquire() as conn:
        await conn.execute("UPDATE monetise_lots SET status = 'CLOSED', closed_at = NOW() WHERE venue = 'kraken' AND status = 'OPEN'")
        crypto_market_state["slot_peaks"].clear()
        await conn.execute(
            """
            UPDATE monetise_btc_mission
            SET status = 'IDLE', symbol = 'BTC', name = 'Bitcoin', btc_qty = 0.0, sats = 0,
                entry_price_eur = 0.0, completed_steps_json = '[]',
                recalc_count = 0, recalc_reason = '',
                last_event_message = 'Missione Cripto azzerata.', updated_at = NOW()
            WHERE id = 1
            """
        )
    return await get_btc_plan_snapshot(pool, lot_eur)


async def execute_kraken_order_now(pool: asyncpg.Pool, lot_eur: float = 1.00, force: bool = False) -> Dict[str, Any]:
    """Execute real Maker LIMIT (0.25% fee) orders on Kraken Pro with up to MAX_CRYPTO_SLOTS parallel slots + Trailing TP."""
    from . import engine as _eng
    if not force and not _eng.is_trading_leader:
        return {"executed": False, "reason": "standby_follower"}
    if not crypto_market_state.get("kraken_connected"):
        return {"executed": False, "reason": "Kraken Pro non connesso"}
    now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
    if not force and (now_ts - float(crypto_market_state.get("last_auto_attempt_ts", 0.0))) < 45.0:
        return {"executed": False, "reason": "cooldown"}

    plan = await get_btc_plan_snapshot(pool, lot_eur)
    if not force and not plan.get("auto_sim_enabled"):
        return {"executed": False, "reason": "auto_disabled"}

    live_slots = list(plan.get("slots") or [])
    open_by_sym = _open_orders_by_symbol()

    # PRIORITY 1: SELL any slot whose Trailing Take-Profit triggered!
    sell_slot = next((s for s in live_slots if s.get("trailing_should_sell") and not open_by_sym.get(s["symbol"])), None)
    if sell_slot:
        sym = sell_slot["symbol"]
        est_gain = round(float(sell_slot.get("current_value_eur") or 0.0) - float(sell_slot.get("start_eur") or 0.0), 2)
        sell_dec = await gemma_brain.evaluate_sell_candidate(
            pool,
            venue="kraken",
            category="crypto",
            symbol=str(sym),
            name=str(sell_slot.get("name") or sym),
            gain_eur=est_gain,
            pnl_pct=float(sell_slot.get("pnl_pct") or 0.0),
            exit_reason=str(sell_slot.get("sell_reason") or "trailing_tp"),
            hold_hours=sell_slot.get("age_hours"),
            news_score=float((get_news_signal(sym, "crypto") or {}).get("score") or 0.0),
        )
        if sell_dec.get("action") == "HOLD_SELL":
            return {"executed": False, "reason": f"🛡️ Gemma HOLD_SELL su {sym}: {sell_dec.get('reasoning', '')}"}
        coin = crypto_market_state["coins"].get(sym)
        if not coin:
            return {"executed": False, "error": f"Coppia non trovata: {sym}"}
        crypto_market_state["last_auto_attempt_ts"] = now_ts
        await poll_kraken_balances()
        held_qty = float(crypto_market_state["kraken_balances"].get(sym) or 0.0)
        if held_qty <= 0:
            return {"executed": False, "error": f"Nessun saldo {sym} trovato su Kraken Pro"}
        lot_id = sell_slot.get("lot_id")
        same_sym_lots = [s for s in live_slots if s["symbol"] == sym]
        target_qty = held_qty if len(same_sym_lots) <= 1 else min(held_qty, float(sell_slot.get("qty") or held_qty))
        lot_dec = int(coin.get("lot_decimals") or 4)
        pair_dec = int(coin.get("pair_decimals") or 3)
        factor = 10 ** min(8, lot_dec)
        sell_vol = math.floor(target_qty * factor) / factor
        ask_price = float(coin.get("ask") or coin["price"])

        # Place post-only LIMIT SELL at best ask (0.25% Maker fee), with market fallback if book moves fast
        res = await place_kraken_limit_order(
            coin["pair"], "sell", sell_vol, ask_price, lot_dec, pair_dec, fallback_market=True
        )
        if not res.get("ok"):
            return {"executed": False, "error": res.get("error", "Errore vendita Kraken")}

        exit_eur = float(sell_slot["current_value_eur"])
        start_eur = float(sell_slot["start_eur"])
        peak_eur = max(float(sell_slot.get("peak_net_eur") or 0.0), float(sell_slot.get("exact_net_eur") or exit_eur))
        drop_pct = ((peak_eur - float(sell_slot.get("exact_net_eur") or exit_eur)) / peak_eur * 100.0) if peak_eur > 0 else 0.0
        if res.get("order_type") == "market":
            # Filled immediately via market fallback
            gain = round(exit_eur - start_eur, 2)
            msg = (
                f"🎉 Vendita Trailing TP eseguita su Kraken Pro: {sell_slot['name']} ({sym}) → €{exit_eur:.2f} (+€{gain:.2f} netti) "
                f"· Picco €{peak_eur:.3f} → Inversione -{drop_pct:.2f}%!"
            )
            async with pool.acquire() as conn:
                if lot_id:
                    await conn.execute("UPDATE monetise_lots SET status = 'CLOSED', closed_at = NOW() WHERE id = $1", lot_id)
                crypto_market_state["slot_peaks"].pop(sell_slot.get("peak_key") or sym, None)
                await conn.execute(
                    """
                    UPDATE monetise_btc_mission
                    SET completed_missions_count = completed_missions_count + 1,
                        total_realized_gain_eur = total_realized_gain_eur + $1,
                        last_event_message = $2, updated_at = NOW()
                    WHERE id = 1
                    """,
                    gain, msg,
                )
                await conn.execute(
                    """
                    INSERT INTO monetise_cycle_history (section, venue, asset, start_eur, exit_eur, gain_eur, note)
                    VALUES ('crypto', 'Kraken Pro', $1, $2, $3, $4, $5)
                    """,
                    f"{sell_slot['name']} ({sym})", start_eur, exit_eur, gain, msg,
                )
            asyncio.create_task(
                gemma_brain.record_trade_lesson(
                    pool,
                    venue="kraken",
                    category="crypto",
                    symbol=str(sym),
                    name=str(sell_slot["name"]),
                    gain_eur=float(gain),
                    exit_reason=str(sell_slot.get("sell_reason") or "Trailing TP / Stop"),
                    hold_hours=sell_slot.get("age_hours"),
                    news_score=float((get_news_signal(sym, "crypto") or {}).get("score") or 0.0),
                )
            )
            await poll_kraken_balances()
            return {"executed": True, "action": "SELL", "symbol": sym, "message": msg}

        # Placed as post-only LIMIT Maker sell on the order book (will be synced by sync_kraken_slots on fill)
        crypto_market_state["pending_sells"][sym] = {
            "lot_id": lot_id,
            "start_eur": start_eur,
            "est_exit": exit_eur,
            "name": sell_slot["name"],
            "peak_eur": peak_eur,
            "drop_pct": drop_pct,
        }
        msg = f"📋 Ordine vendita LIMIT Maker (0.25% fee) inserito su Kraken Pro: {sell_vol} {sym} a {_fmt_price(ask_price)}!"
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE monetise_btc_mission SET last_event_message = $1, updated_at = NOW() WHERE id = 1",
                msg,
            )
        await poll_kraken_balances()
        return {"executed": True, "action": "SELL_LIMIT", "symbol": sym, "message": msg}

    # PRIORITY 2: BUY a new independent lot if open lots + open buy orders < MAX_CRYPTO_SLOTS (5)
    # Allows up to 2 independent lots on the same coin if price dropped >= 4.0% below Lot #1.
    open_buy_syms = {
        sym for sym, ods in open_by_sym.items() if any(o.get("type") == "buy" for o in ods)
    }
    total_occupied = len(live_slots) + len(open_buy_syms)
    if total_occupied >= MAX_CRYPTO_SLOTS:
        # Proactive Unblocker on Kraken Pro: section full with >= 2 stagnant red slots while strong green coins wait
        stagnant_reds = [s for s in live_slots if float(s.get("pnl_pct") or 0.0) <= -0.5 and not s.get("trailing_armed")]
        if not open_buy_syms and len(stagnant_reds) >= 1:
            cands_all = _score_crypto_candidates(lot_eur)
            open_syms = {s["symbol"] for s in live_slots}
            green_waiting = [c for c in cands_all if c["symbol"] not in open_syms and c.get("is_dip") and float(c.get("change_24h_pct") or 0.0) >= 1.0]
            if green_waiting:
                unb = await gemma_brain.evaluate_section_deadlock(
                    pool,
                    venue="kraken",
                    category="crypto",
                    open_slots=live_slots,
                    waiting_candidates=green_waiting[:3],
                )
                if unb.get("action") == "UNBLOCK" and unb.get("symbol"):
                    target_sl = next((s for s in live_slots if s["symbol"] == unb["symbol"] and not open_by_sym.get(s["symbol"])), None)
                    if target_sl:
                        sym = target_sl["symbol"]
                        coin = crypto_market_state["coins"].get(sym)
                        if coin:
                            crypto_market_state["last_auto_attempt_ts"] = now_ts
                            await poll_kraken_balances()
                            held_qty = float(crypto_market_state["kraken_balances"].get(sym) or 0.0)
                            if held_qty > 0:
                                same_sym_lots = [s for s in live_slots if s["symbol"] == sym]
                                target_qty = held_qty if len(same_sym_lots) <= 1 else min(held_qty, float(target_sl.get("qty") or held_qty))
                                lot_dec = int(coin.get("lot_decimals") or 4)
                                pair_dec = int(coin.get("pair_decimals") or 3)
                                factor = 10 ** min(8, lot_dec)
                                sell_vol = math.floor(target_qty * factor) / factor
                                ask_price = float(coin.get("ask") or coin["price"])
                                res = await place_kraken_limit_order(
                                    coin["pair"], "sell", sell_vol, ask_price, lot_dec, pair_dec, fallback_market=True
                                )
                                if res.get("ok"):
                                    msg = f"🔓 Sblocco Deadlock Gemma su Kraken Pro: {target_sl['name']} ({sym}) — {unb.get('reasoning', '')}"
                                    async with pool.acquire() as conn:
                                        await conn.execute(
                                            "UPDATE monetise_btc_mission SET last_event_message = $1, updated_at = NOW() WHERE id = 1",
                                            msg,
                                        )
                                    await poll_kraken_balances()
                                    return {"executed": True, "action": "UNBLOCK_SELL", "symbol": sym, "message": msg}
        return {"executed": False, "reason": f"Lotti Cripto pieni ({total_occupied}/{MAX_CRYPTO_SLOTS} attivi)"}

    candidates = _score_crypto_candidates(lot_eur)
    entries_by_sym: Dict[str, List[float]] = {}
    for s in live_slots:
        entries_by_sym.setdefault(s["symbol"], []).append(float(s["entry_price_eur"]))
    eligible_cands = [
        c for c in candidates
        if c["is_dip"]
        and c["symbol"] not in open_buy_syms
        and can_open_additional_lot(
            float(c["price"]),
            entries_by_sym.get(c["symbol"]) or [],
            min_drop_pct=load_strategy_params()["kraken"]["additional_lot_drop_pct"],
            max_lots_per_symbol=2,
        )
    ]
    if not eligible_cands:
        return {"executed": False, "reason": "Nessuna nuova cripto verificata a sconto"}

    # Consult Gemma Trading Brain before opening a real Kraken lot
    eur_cash_now = float(crypto_market_state.get("kraken_eur_cash") or 0.0)
    brain_dec = await gemma_brain.evaluate_buy_candidates(
        pool,
        venue="kraken",
        category="crypto",
        candidates=eligible_cands[:3],
        cash_eur=eur_cash_now,
        open_symbols=[s["symbol"] for s in live_slots],
    )
    if brain_dec.get("action") == "WAIT":
        return {"executed": False, "reason": f"🧠 Gemma WAIT: {brain_dec.get('reasoning', '')}"}
    chosen_sym = brain_dec.get("symbol")
    pick = next((c for c in eligible_cands[:3] if c["symbol"] == chosen_sym), eligible_cands[0])

    sym = pick["symbol"]
    coin = crypto_market_state["coins"].get(sym)
    if not coin:
        return {"executed": False, "error": f"Coppia non trovata: {sym}"}

    bid_price = float(coin.get("bid") or coin["price"])
    ordermin = float(coin.get("ordermin") or 0.0)
    lot_dec = int(coin.get("lot_decimals") or 4)
    pair_dec = int(coin.get("pair_decimals") or 3)
    kr_lot = load_strategy_params()["kraken"]["target_lot_eur"]
    eff_lot = min(MAX_KRAKEN_ORDER_EUR, max(lot_eur, kr_lot, float(coin.get("min_eur") or 1.0) * 1.03))
    vol = max(ordermin * 1.02, eff_lot / bid_price)
    factor = 10 ** min(8, lot_dec)
    vol = math.ceil(vol * factor) / factor
    est_cost = round(vol * bid_price, 2)
    if est_cost > MAX_KRAKEN_ORDER_EUR:
        return {"executed": False, "error": f"Costo €{est_cost:.2f} supera il tetto €{MAX_KRAKEN_ORDER_EUR:.2f}"}

    eur_cash = crypto_market_state.get("kraken_eur_cash")
    if eur_cash is not None and float(eur_cash) < est_cost + 0.10:
        return {"executed": False, "reason": f"Cash EUR insufficiente su Kraken (€{float(eur_cash):.2f})"}

    crypto_market_state["last_auto_attempt_ts"] = now_ts
    # Post-only LIMIT BUY at best bid -> guaranteed 0.25% Maker fee (auto-cancelled if unfilled after 4 min)
    res = await place_kraken_limit_order(
        coin["pair"], "buy", vol, bid_price, lot_dec, pair_dec, fallback_market=False
    )
    if not res.get("ok"):
        err = res.get("error", "Errore Kraken")
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE monetise_btc_mission SET last_event_message = $1, updated_at = NOW() WHERE id = 1",
                f"⚠️ Ordine LIMIT Maker non inserito ({coin['name']}): {err[:140]}",
            )
        return {"executed": False, "error": err}

    crypto_market_state["pending_buys"][sym] = {
        "price": bid_price,
        "est_cost": est_cost,
        "name": coin["name"],
        "pair": coin["pair"],
    }
    msg = f"📋 Ordine acquisto LIMIT Maker (0.25% fee) inserito su Kraken Pro: €{est_cost:.2f} di {coin['name']} ({sym}) a {_fmt_price(bid_price)}!"
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE monetise_btc_mission SET last_event_message = $1, updated_at = NOW() WHERE id = 1",
            msg,
        )
    await poll_kraken_balances()
    await sync_kraken_slots(pool)
    return {"executed": True, "action": "BUY_LIMIT", "symbol": sym, "message": msg}


async def run_btc_auto_sim_step(pool: asyncpg.Pool, lot_eur: float = 1.00) -> Dict[str, Any]:
    plan = await get_btc_plan_snapshot(pool, lot_eur)
    if not plan.get("auto_sim_enabled"):
        return {"executed": False}
    if crypto_market_state.get("kraken_connected"):
        return await execute_kraken_order_now(pool, lot_eur=lot_eur, force=False)
    if plan.get("action_type") == "BUY":
        await confirm_btc_buy(pool, lot_eur, auto=True, symbol=plan.get("symbol"))
        return {"executed": True, "action": "BUY", "symbol": plan.get("symbol")}
    if plan.get("action_type") == "SELL":
        await confirm_btc_sell(pool, lot_eur, auto=True, symbol=plan.get("symbol"))
        return {"executed": True, "action": "SELL"}
    return {"executed": False}


async def background_btc_worker(pool: asyncpg.Pool, stop_event: asyncio.Event, broadcast_fn) -> None:
    await refresh_btc_market(include_history=True)
    await poll_kraken_balances()
    await sync_kraken_slots(pool)
    await run_btc_auto_sim_step(pool, lot_eur=1.00)
    await broadcast_fn()
    tick = 0
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=20.0)
        except asyncio.TimeoutError:
            tick += 1
            await refresh_btc_market(include_history=(tick % 45 == 0))
            await poll_kraken_balances()
            await sync_kraken_slots(pool)
            await run_btc_auto_sim_step(pool, lot_eur=1.00)
            await broadcast_fn()


import time

def retry_kraken_api_call(func, max_retries=3, initial_delay=1):
    for attempt in range(max_retries):
        try:
            return func()
        except Exception as e:
            print(f"Kraken API call failed (attempt {attempt + 1}/{max_retries}): {e}")
            if attempt < max_retries - 1:
                delay = initial_delay * (2 ** attempt)
                print(f"Retrying in {delay:.2f} seconds...")
                time.sleep(delay)
            else:
                print("Max retries reached.  Giving up.")
                raise


# Example usage (replace existing calls to _kraken_private_post)
# def place_order():
#     return _kraken_private_post(...) 
#
# wrapped_place_order = lambda: retry_kraken_api_call(place_order)
