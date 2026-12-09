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

# Real Kraken Pro market taker fee (0.80% per leg on spot EUR pairs, zero fixed €0.99 fee)
CRYPTO_FEE_PCT = 0.80
MAX_KRAKEN_ORDER_EUR = 3.50  # Strict hard safety cap per real Kraken order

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
    "kraken_eur_cash": None,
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
    return {"ok": True, "result": res.get("result") or {}}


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
    if sym == "XDG":
        return "DOGE"
    if sym == "XZEC":
        return "ZEC"
    if sym == "XETC":
        return "ETC"
    return sym


def _empirical_hit_stats(series: List[float], target: float) -> Dict[str, Any]:
    if not series:
        return {"hits_90d": 0, "total_days": 0, "hit_rate_pct": 0, "est_days": None}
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


def _percentile_rank(series: List[float], value: float) -> int:
    if not series:
        return 50
    below = sum(1 for x in series if x <= value)
    return int(round((below / len(series)) * 100))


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

        # Good verified entry: has 90d history, tight spread (<0.30%), liquid (>€50k/24h), under safety cap, dip vs 90d or SMA20, target hit >= 10d
        within_cap = (eff_lot <= MAX_KRAKEN_ORDER_EUR) if kraken_live else True
        is_dip = (
            has_hist
            and within_cap
            and c["vol_eur_24h"] >= 50000
            and c["spread_pct"] <= 0.30
            and (pct_rank <= 45 or below_sma_pct <= -1.2)
            and stats["hits_90d"] >= 10
        )
        score = (stats["hits_90d"] * 2.0 + (100 - pct_rank) * 0.9 - c["spread_pct"] * 20.0) if has_hist else 0.0
        out.append({
            "symbol": c["symbol"],
            "name": c["name"],
            "pair": c["pair"],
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


def build_btc_guided_plan(
    lot_eur: float,
    mission: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    lot = max(1.00, round(float(lot_eur), 2))
    goal_eur = round(lot + 0.01, 2)
    fee_mult = 1.0 - (CRYPTO_FEE_PCT / 100.0)
    auto_sim = bool((mission or {}).get("auto_sim_enabled", False))

    candidates = _score_crypto_candidates(lot)
    btc_coin = crypto_market_state["coins"].get("BTC")

    base_meta = {
        "price_eur": btc_coin["price"] if btc_coin else 0.0,
        "change_24h_pct": btc_coin["change_24h_pct"] if btc_coin else 0.0,
        "total_listed_eur": crypto_market_state.get("total_listed_eur", 0),
        "verified_liquid_count": crypto_market_state.get("verified_liquid_count", 0),
        "fee_pct_per_leg": CRYPTO_FEE_PCT,
        "kraken_connected": bool(crypto_market_state.get("kraken_connected")),
        "last_order_error": crypto_market_state.get("last_order_error", ""),
        "auto_sim_enabled": auto_sim,
        "updated_at": crypto_market_state.get("updated_at"),
        "source": crypto_market_state.get("source"),
        "last_event_message": (mission or {}).get("last_event_message", ""),
        "completed_missions_count": (mission or {}).get("completed_missions_count", 0),
        "total_realized_gain_eur": (mission or {}).get("total_realized_gain_eur", 0.0),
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

    # --- CASE A: HOLDING A VERIFIED CRYPTO ---
    if mission and mission.get("status") == "HOLDING" and float(mission.get("btc_qty") or 0) > 0:
        sym = mission.get("symbol") or "BTC"
        name = mission.get("name") or FRIENDLY_NAMES.get(sym, sym)
        qty = float(mission["btc_qty"])
        entry_price = float(mission.get("entry_price_eur") or 1.0)
        start_eur = float(mission.get("initial_eur") or lot)
        m_goal_eur = round(start_eur + 0.01, 2)
        completed_steps = list(mission.get("completed_steps") or [])

        coin = crypto_market_state["coins"].get(sym)
        price = float(coin["price"]) if coin else entry_price
        # Market sell on Kraken executes at the real BID price (never last/ask)
        sell_price = float(coin.get("bid") or price) if coin else price
        highs = list((coin or {}).get("history_highs") or [])
        closes = list((coin or {}).get("history_closes") or [])

        gross_now = qty * sell_price
        exact_net_now = gross_now * fee_mult
        net_now = round(exact_net_now, 2)
        pnl_pct = ((sell_price - entry_price) / entry_price * 100.0) if entry_price > 0 else 0.0

        # Require unrounded +€0.015 buffer above real cost (including buy fee) to guarantee >= +€0.01 REAL cash
        req_gross = (start_eur + 0.015) / fee_mult
        target_sell_price = req_gross / qty
        stats = _empirical_hit_stats(highs or closes, target_sell_price)

        # 1. Target reached -> SELL ONLY when unrounded real net >= start_eur + 0.015 (never round-up break-even!)
        if exact_net_now >= start_eur + 0.015:
            step_sell = {
                "step_num": len(completed_steps) + 1,
                "status": "ACTION_NOW",
                "action": "SELL",
                "symbol": sym,
                "name": name,
                "instruction": f"VENDI tutti i {qty:.6f} {sym} ({name}) → EUR",
                "detail": f"Incassi €{net_now:.2f} netti dopo fee (+€{net_now - start_eur:.2f} di guadagno reale!).",
                "progress_pct": 100,
                "hits_90d": stats["hits_90d"],
            }
            return {
                **base_meta,
                "price_eur": price,
                "mode": "ACTIVE_MISSION",
                "action_status": "ACTION_NOW",
                "action_type": "SELL",
                "symbol": sym,
                "name": name,
                "headline": f"VENDI ADESSO: {name} ({sym}) → €{net_now:.2f}",
                "subheadline": f"Obiettivo raggiunto! Vendendo ora a {_fmt_price(price)} chiudi il ciclo a €{net_now:.2f} (+€{net_now - start_eur:.2f} netti).",
                "start_eur": start_eur,
                "goal_eur": m_goal_eur,
                "current_value_eur": net_now,
                "target_price_eur": target_sell_price,
                "recalculated": False,
                "recalc_reason": "",
                "steps": completed_steps + [step_sell],
            }

        # 2. Check automatic reroute if dropped > 5% and another verified dip coin is much better
        best_alt = None
        if pnl_pct <= -5.0 and net_now >= 0.50:
            for cand in candidates:
                if cand["symbol"] == sym or not cand["is_dip"]:
                    continue
                alt_qty = (net_now * fee_mult) / cand["price"]
                alt_target = ((m_goal_eur + 0.001) / fee_mult) / alt_qty
                alt_coin = crypto_market_state["coins"].get(cand["symbol"]) or {}
                alt_stats = _empirical_hit_stats(alt_coin.get("history_highs") or alt_coin.get("history_closes") or [], alt_target)
                if alt_stats["hits_90d"] > max(stats["hits_90d"] + 8, 15):
                    best_alt = {**cand, "alt_qty": alt_qty, "alt_target": alt_target, "alt_stats": alt_stats}
                    break

        if best_alt is not None:
            recalc_reason = (
                f"{name} ({sym}) è scesa del {pnl_pct:.1f}% rispetto all'ingresso. "
                f"Spostare su {best_alt['name']} ({best_alt['symbol']}) offre un target già toccato "
                f"{best_alt['alt_stats']['hits_90d']} giorni su {best_alt['alt_stats']['total_days']} negli ultimi 90g."
            )
            step_sw = {
                "step_num": len(completed_steps) + 1,
                "status": "ACTION_NOW",
                "action": "SWITCH",
                "symbol": best_alt["symbol"],
                "name": best_alt["name"],
                "instruction": f"Converti {name} ({sym}) in {best_alt['name']} ({best_alt['symbol']})",
                "detail": f"Ricalcolo automatico: {best_alt['name']} è ai minimi recenti (percentile {best_alt['percentile_90d']}%).",
                "progress_pct": 100,
                "hits_90d": best_alt["alt_stats"]["hits_90d"],
            }
            step_fin = {
                "step_num": len(completed_steps) + 2,
                "status": "UPCOMING",
                "action": "SELL",
                "symbol": best_alt["symbol"],
                "name": best_alt["name"],
                "instruction": f"Quando {best_alt['name']} sale a ≥ {_fmt_price(best_alt['alt_target'])}, vendi tutto in EUR",
                "detail": f"Incassi ≥ €{m_goal_eur:.2f} netti (toccato {best_alt['alt_stats']['hits_90d']} volte in 90g).",
                "progress_pct": 0,
                "hits_90d": best_alt["alt_stats"]["hits_90d"],
            }
            return {
                **base_meta,
                "price_eur": best_alt["price"],
                "mode": "ACTIVE_MISSION",
                "action_status": "RECALCULATED",
                "action_type": "SWITCH",
                "symbol": best_alt["symbol"],
                "name": best_alt["name"],
                "headline": f"PIANO RICALCOLATO: sposta da {sym} a {best_alt['name']} ({best_alt['symbol']})",
                "subheadline": recalc_reason,
                "start_eur": start_eur,
                "goal_eur": m_goal_eur,
                "current_value_eur": net_now,
                "target_price_eur": best_alt["alt_target"],
                "recalculated": True,
                "recalc_reason": recalc_reason,
                "steps": completed_steps + [step_sw, step_fin],
            }

        # 3. Otherwise HOLD & WAIT
        span = max(1e-9, target_sell_price - entry_price)
        progress = int(max(0, min(99, round(((price - entry_price) / span) * 100))))
        recalc_threshold_pct = 5.0
        drawdown = max(0.0, -pnl_pct)
        recalc_checks_done = int(drawdown // recalc_threshold_pct)
        rem_drawdown = drawdown - (recalc_checks_done * recalc_threshold_pct)
        recalc_used_pct = int(max(0, min(99, round((rem_drawdown / recalc_threshold_pct) * 100))))
        missing_pct = max(0.0, ((target_sell_price - price) / price) * 100.0)
        est_txt = f" (~{stats['est_days']}g stimati)" if stats.get("est_days") else ""
        step_wait = {
            "step_num": len(completed_steps) + 1,
            "status": "WAITING",
            "action": "SELL",
            "symbol": sym,
            "name": name,
            "instruction": f"Quando {name} ({sym}) sale a ≥ {_fmt_price(target_sell_price)}, vendi tutto in EUR",
            "detail": f"Prezzo attuale {_fmt_price(price)} (manca +{missing_pct:.2f}%). Toccato {stats['hits_90d']} giorni su {stats['total_days']} negli ultimi 90g{est_txt}.",
            "progress_pct": progress,
            "pnl_pct": round(pnl_pct, 2),
            "recalc_threshold_pct": recalc_threshold_pct,
            "recalc_used_pct": recalc_used_pct,
            "hits_90d": stats["hits_90d"],
        }
        hold_recalc_note = (
            f"Ricalcolo #{recalc_checks_done} confermato ({pnl_pct:.2f}%): tenere {name} ({sym}) resta la scelta migliore "
            f"(target {_fmt_price(target_sell_price)} toccato {stats['hits_90d']} giorni su {stats['total_days']} negli ultimi 90g). "
            f"Barra resettata sul prossimo -5.0%."
            if recalc_checks_done >= 1
            else ""
        )
        return {
            **base_meta,
            "price_eur": price,
            "mode": "ACTIVE_MISSION",
            "action_status": "WAIT",
            "action_type": "WAIT",
            "symbol": sym,
            "name": name,
            "headline": f"ASPETTA: tieni {name} ({sym}) fino a {_fmt_price(target_sell_price)}",
            "subheadline": f"Valore netto attuale €{net_now:.2f} ({pnl_pct:+.2f}%). Manca +{missing_pct:.2f}% per incassare ≥ €{m_goal_eur:.2f} netti.",
            "start_eur": start_eur,
            "goal_eur": m_goal_eur,
            "current_value_eur": net_now,
            "target_price_eur": target_sell_price,
            "recalculated": bool(hold_recalc_note),
            "recalc_reason": hold_recalc_note,
            "steps": completed_steps + [step_wait],
        }

    # --- CASE B: IDLE (PICK THE #1 BEST VERIFIED CRYPTO RIGHT NOW) ---
    best = candidates[0]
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
            "instruction": f"Compra €{eff_lot:.2f} di {best['name']} ({best['symbol']}/EUR)",
            "detail": f"Prezzo live {best['price_fmt']} (minimo Kraken €{best['min_eur']:.2f}, fee {CRYPTO_FEE_PCT:.2f}%, spread {best['spread_pct']:.2f}%). Più conveniente del {100 - best['percentile_90d']}% degli ultimi 90g.",
            "progress_pct": max(15, 100 - best["percentile_90d"]),
            "hits_90d": best["hits_90d"],
        }
        step2 = {
            "step_num": 2,
            "status": "UPCOMING",
            "action": "SELL",
            "symbol": best["symbol"],
            "name": best["name"],
            "instruction": f"Quando {best['name']} sale a ≥ {best['target_price_fmt']} (+{best['req_move_pct']:.2f}%), vendi tutto",
            "detail": f"Incassi ≥ €{eff_goal:.2f} netti (+€0.01 minimo dopo fee). Prezzo già toccato {best['hits_90d']} giorni su {best['total_days']} negli ultimi 90g{est_txt}.",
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
            "headline": f"COMPRA ADESSO: €{eff_lot:.2f} di {best['name']} ({best['symbol']})",
            "subheadline": (
                f"Migliore tra {crypto_market_state['verified_liquid_count']} cripto verificate in EUR su Kraken. "
                f"Serve un +{best['req_move_pct']:.2f}% (a {best['target_price_fmt']}) per chiudere a ≥ €{eff_goal:.2f} netti "
                f"(già toccato {best['hits_90d']} volte in 90g)."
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
        "detail": f"Le principali criptovalute verificate sono tutte vicine ai massimi a 90 giorni. Appena una scende in zona sconto scatterà il segnale.",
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
        "subheadline": f"Monitoraggio 24/7 attivo su {crypto_market_state['verified_liquid_count']} criptovalute verificate in EUR.",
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
    return build_btc_guided_plan(lot_eur=lot_eur, mission=mission)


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
    sats = int(round(qty * 100_000_000)) if sym == "BTC" else 0
    prefix = "🤖 Acquisto simulato in automatico" if auto else "Acquisto registrato"
    step1 = {
        "step_num": 1,
        "status": "DONE",
        "action": "BUY",
        "symbol": sym,
        "name": name,
        "instruction": f"{'🤖 ' if auto else ''}Comprato €{lot:.2f} di {name} ({sym})",
        "detail": f"Ingresso a {_fmt_price(price)} ({qty:.6f} {sym}, fee ~{CRYPTO_FEE_PCT:.2f}% inclusa).",
        "progress_pct": 100,
    }
    msg = f"{prefix}: €{lot:.2f} di {name} ({sym}) a {_fmt_price(price)}. Ora monitoro 24/7 il target ≥ €{goal:.2f}!"
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE monetise_btc_mission
            SET status = 'HOLDING', symbol = $1, name = $2, btc_qty = $3, sats = $4,
                entry_price_eur = $5, initial_eur = $6, goal_eur = $7, started_at = NOW(),
                completed_steps_json = $8, recalc_count = 0, recalc_reason = '',
                last_event_message = $9, updated_at = NOW()
            WHERE id = 1
            """,
            sym, name, qty, sats, price, lot, goal, json.dumps([step1]), msg,
        )
    return await get_btc_plan_snapshot(pool, lot)


async def confirm_btc_sell(pool: asyncpg.Pool, lot_eur: float = 1.00, auto: bool = False) -> Dict[str, Any]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM monetise_btc_mission WHERE id = 1")
        if not row or row["status"] != "HOLDING":
            return await get_btc_plan_snapshot(pool, lot_eur)
        sym = row["symbol"] or "BTC"
        name = row["name"] or sym
        coin = crypto_market_state["coins"].get(sym)
        price = float(coin["price"]) if coin else float(row["entry_price_eur"] or 1.0)
        fee_mult = 1.0 - (CRYPTO_FEE_PCT / 100.0)
        net_eur = round(float(row["btc_qty"]) * price * fee_mult, 2)
        gain = round(net_eur - float(row["initial_eur"]), 2)
        prefix = "🎉 Vendita simulata in automatico!" if auto else "🎉 Missione Cripto completata!"
        msg = f"{prefix} Venduto {name} ({sym}) a {_fmt_price(price)} → €{net_eur:.2f} ({gain:+.2f}€ netti)."
        await conn.execute(
            """
            UPDATE monetise_btc_mission
            SET status = 'IDLE', symbol = 'BTC', name = 'Bitcoin', btc_qty = 0.0, sats = 0,
                entry_price_eur = 0.0, completed_steps_json = '[]',
                recalc_count = 0, recalc_reason = '',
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
            f"{name} ({sym})", float(row["initial_eur"]), net_eur, gain, msg,
        )
    return await get_btc_plan_snapshot(pool, lot_eur)


async def set_btc_auto_sim(pool: asyncpg.Pool, enabled: bool) -> None:
    msg = (
        "🤖 Auto-Simulazione Cripto 24/7 ATTIVA: scelgo la migliore cripto verificata e chiudo €1 → €1.01 in automatico."
        if enabled
        else "⏸️ Auto-Simulazione Cripto in PAUSA (modalità guidata manuale)."
    )
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE monetise_btc_mission SET auto_sim_enabled = $1, last_event_message = $2, updated_at = NOW() WHERE id = 1",
            bool(enabled), msg,
        )


async def reset_btc_mission(pool: asyncpg.Pool, lot_eur: float = 1.00) -> Dict[str, Any]:
    async with pool.acquire() as conn:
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
    """Execute a real market order on Kraken Pro (hard-capped at MAX_KRAKEN_ORDER_EUR for safety)."""
    if not crypto_market_state.get("kraken_connected"):
        return {"executed": False, "reason": "Kraken Pro non connesso"}
    now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
    if not force and (now_ts - float(crypto_market_state.get("last_auto_attempt_ts", 0.0))) < 60.0:
        return {"executed": False, "reason": "cooldown"}

    plan = await get_btc_plan_snapshot(pool, lot_eur)
    if not force and not plan.get("auto_sim_enabled"):
        return {"executed": False, "reason": "auto_disabled"}

    action_type = plan.get("action_type")
    if action_type not in ("BUY", "SELL", "SWITCH"):
        return {"executed": False, "reason": "no_action"}

    crypto_market_state["last_auto_attempt_ts"] = now_ts

    if action_type == "BUY":
        # HARD SAFETY GUARD: never buy if ANY real crypto holding worth > €1.00 already exists on Kraken!
        for held_sym, held_amt in (crypto_market_state.get("kraken_balances") or {}).items():
            held_p = float((crypto_market_state["coins"].get(held_sym) or {}).get("price") or 0.0)
            if held_amt * held_p >= 1.00:
                return {"executed": False, "reason": f"Posizione {held_sym} già aperta su Kraken — doppio acquisto bloccato"}
        sym = plan.get("symbol", "")
        coin = crypto_market_state["coins"].get(sym)
        if not coin:
            return {"executed": False, "error": f"Coppia non trovata: {sym}"}
        price = float(coin["price"])
        ordermin = float(coin.get("ordermin") or 0.0)
        lot_dec = int(coin.get("lot_decimals") or 4)
        eff_lot = min(MAX_KRAKEN_ORDER_EUR, max(lot_eur, float(coin.get("min_eur") or 1.0) * 1.03))
        vol = max(ordermin * 1.02, eff_lot / price)
        # Round up to lot_decimals
        factor = 10 ** min(8, lot_dec)
        vol = math.ceil(vol * factor) / factor
        est_cost = round(vol * price, 2)
        if est_cost > MAX_KRAKEN_ORDER_EUR:
            return {"executed": False, "error": f"Costo €{est_cost:.2f} supera il tetto di sicurezza €{MAX_KRAKEN_ORDER_EUR:.2f}"}

        res = await place_kraken_market_order(coin["pair"], "buy", vol, lot_dec)
        if not res.get("ok"):
            err = res.get("error", "Errore Kraken")
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE monetise_btc_mission SET last_event_message = $1, updated_at = NOW() WHERE id = 1",
                    f"⚠️ Ordine Kraken non eseguito ({coin['name']}): {err[:140]}",
                )
            return {"executed": False, "error": err}

        await poll_kraken_balances()
        actual_qty = float(crypto_market_state["kraken_balances"].get(sym) or vol)
        # Include the real Kraken buy fee so goal_eur guarantees >= +€0.01 REAL net gain after BOTH fees
        actual_eur = round(est_cost * (1.0 + CRYPTO_FEE_PCT / 100.0), 2)
        goal_eur = round(actual_eur + 0.01, 2)
        sats = int(round(actual_qty * 100_000_000)) if sym == "BTC" else 0
        step1 = {
            "step_num": 1,
            "status": "DONE",
            "action": "BUY",
            "symbol": sym,
            "name": coin["name"],
            "instruction": f"🤖 Comprato su Kraken Pro €{actual_eur:.2f} di {coin['name']} ({sym})",
            "detail": f"Ordine market reale eseguito: {actual_qty:.6f} {sym} a {_fmt_price(price)}.",
            "progress_pct": 100,
        }
        msg = f"🤖 Acquisto reale eseguito su Kraken Pro: €{actual_eur:.2f} di {coin['name']} ({actual_qty:.6f} {sym})! Target vendita ≥ €{goal_eur:.2f}."
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE monetise_btc_mission
                SET status = 'HOLDING', symbol = $1, name = $2, btc_qty = $3, sats = $4,
                    entry_price_eur = $5, initial_eur = $6, goal_eur = $7, started_at = NOW(),
                    completed_steps_json = $8, recalc_count = 0, recalc_reason = '',
                    last_event_message = $9, updated_at = NOW()
                WHERE id = 1
                """,
                sym, coin["name"], actual_qty, sats, price, actual_eur, goal_eur, json.dumps([step1]), msg,
            )
        return {"executed": True, "action": "BUY", "symbol": sym, "message": msg}

    if action_type == "SELL":
        sym = plan.get("symbol", "")
        coin = crypto_market_state["coins"].get(sym)
        if not coin:
            return {"executed": False, "error": f"Coppia non trovata: {sym}"}
        await poll_kraken_balances()
        held_qty = float(crypto_market_state["kraken_balances"].get(sym) or 0.0)
        if held_qty <= 0:
            return {"executed": False, "error": f"Nessun saldo {sym} trovato su Kraken Pro"}
        lot_dec = int(coin.get("lot_decimals") or 4)
        factor = 10 ** min(8, lot_dec)
        sell_vol = math.floor(held_qty * factor) / factor
        res = await place_kraken_market_order(coin["pair"], "sell", sell_vol, lot_dec)
        if not res.get("ok"):
            return {"executed": False, "error": res.get("error", "Errore vendita Kraken")}

        exit_eur = float(plan.get("current_value_eur") or plan.get("goal_eur") or 1.01)
        gain = round(exit_eur - float(plan.get("start_eur") or 1.00), 2)
        msg = f"🎉 Vendita reale eseguita su Kraken Pro: {coin['name']} ({sym}) → €{exit_eur:.2f} ({gain:+.2f}€ netti)!"
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE monetise_btc_mission
                SET status = 'IDLE', symbol = 'BTC', name = 'Bitcoin', btc_qty = 0.0, sats = 0,
                    entry_price_eur = 0.0, completed_steps_json = '[]',
                    recalc_count = 0, recalc_reason = '',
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
                VALUES ('crypto', 'Kraken Pro', $1, $2, $3, $4, $5)
                """,
                f"{coin['name']} ({sym})", float(plan.get("start_eur") or 1.0), exit_eur, gain, msg,
            )
        await poll_kraken_balances()
        return {"executed": True, "action": "SELL", "symbol": sym, "message": msg}

    return {"executed": False, "reason": "unhandled"}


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
        await confirm_btc_sell(pool, lot_eur, auto=True)
        return {"executed": True, "action": "SELL"}
    if plan.get("action_type") == "SWITCH":
        await confirm_btc_buy(pool, plan.get("current_value_eur") or lot_eur, auto=True, symbol=plan.get("symbol"))
        return {"executed": True, "action": "SWITCH", "symbol": plan.get("symbol")}
    return {"executed": False}


async def background_btc_worker(pool: asyncpg.Pool, stop_event: asyncio.Event, broadcast_fn) -> None:
    await refresh_btc_market(include_history=True)
    await poll_kraken_balances()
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
            await run_btc_auto_sim_step(pool, lot_eur=1.00)
            await broadcast_fn()
