import asyncio
import datetime as dt
import json
from typing import Any, Dict, List

import asyncpg
import httpx

# Realistic Kraken Pro taker fee (0.40% per leg, zero fixed €0.99 fee)
BTC_FEE_PCT = 0.40

btc_market_state: Dict[str, Any] = {
    "price": 0.0,
    "ask": 0.0,
    "bid": 0.0,
    "open_24h": 0.0,
    "high_24h": 0.0,
    "low_24h": 0.0,
    "change_24h_pct": 0.0,
    "high_90d": 0.0,
    "low_90d": 0.0,
    "sma20": 0.0,
    "percentile_90d": 50,
    "history_closes": [],
    "history_highs": [],
    "updated_at": None,
    "source": "Kraken Public Live (BTC/EUR · 24/7)",
}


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


async def init_btc_tables(conn: asyncpg.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS monetise_btc_mission (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            status TEXT NOT NULL DEFAULT 'IDLE',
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


async def refresh_btc_market(include_history: bool = True) -> None:
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r_tick = await client.get("https://api.kraken.com/0/public/Ticker?pair=XBTEUR")
            if r_tick.status_code == 200:
                res = (r_tick.json().get("result") or {})
                pair_data = res.get("XXBTZEUR") or (next(iter(res.values())) if res else None)
                if pair_data:
                    price = float(pair_data["c"][0])
                    ask = float(pair_data["a"][0])
                    bid = float(pair_data["b"][0])
                    open_24h = float(pair_data["o"])
                    high_24h = float(pair_data["h"][1])
                    low_24h = float(pair_data["l"][1])
                    chg = ((price - open_24h) / open_24h * 100.0) if open_24h > 0 else 0.0
                    btc_market_state.update({
                        "price": round(price, 2),
                        "ask": round(ask, 2),
                        "bid": round(bid, 2),
                        "open_24h": round(open_24h, 2),
                        "high_24h": round(high_24h, 2),
                        "low_24h": round(low_24h, 2),
                        "change_24h_pct": round(chg, 2),
                        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                    })

            if include_history or not btc_market_state["history_closes"]:
                r_ohlc = await client.get("https://api.kraken.com/0/public/OHLC?pair=XBTEUR&interval=1440")
                if r_ohlc.status_code == 200:
                    res = (r_ohlc.json().get("result") or {})
                    candles = res.get("XXBTZEUR") or []
                    last90 = candles[-90:]
                    closes = [round(float(c[4]), 2) for c in last90 if len(c) >= 5]
                    highs = [round(float(c[2]), 2) for c in last90 if len(c) >= 5]
                    if closes:
                        price_now = btc_market_state["price"] or closes[-1]
                        btc_market_state["history_closes"] = closes
                        btc_market_state["history_highs"] = highs
                        btc_market_state["high_90d"] = round(max(highs + [price_now]), 2)
                        btc_market_state["low_90d"] = round(min(closes + [price_now]), 2)
                        btc_market_state["sma20"] = round(sum(closes[-20:]) / len(closes[-20:]), 2)
                        btc_market_state["percentile_90d"] = _percentile_rank(closes, price_now)
            elif btc_market_state["history_closes"] and btc_market_state["price"] > 0:
                btc_market_state["percentile_90d"] = _percentile_rank(
                    btc_market_state["history_closes"], btc_market_state["price"]
                )
    except Exception:
        pass


def build_btc_guided_plan(
    lot_eur: float,
    mission: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    lot = max(1.00, round(float(lot_eur), 2))
    goal_eur = round(lot + 0.01, 2)
    fee_mult = 1.0 - (BTC_FEE_PCT / 100.0)

    price = float(btc_market_state.get("price") or 0.0)
    highs = list(btc_market_state.get("history_highs") or [])
    closes = list(btc_market_state.get("history_closes") or [])
    pct_rank = int(btc_market_state.get("percentile_90d") or 50)
    sma20 = float(btc_market_state.get("sma20") or price)
    auto_sim = bool((mission or {}).get("auto_sim_enabled", False))

    base_meta = {
        "price_eur": price,
        "change_24h_pct": btc_market_state.get("change_24h_pct", 0.0),
        "high_24h": btc_market_state.get("high_24h", 0.0),
        "low_24h": btc_market_state.get("low_24h", 0.0),
        "high_90d": btc_market_state.get("high_90d", 0.0),
        "low_90d": btc_market_state.get("low_90d", 0.0),
        "sma20": sma20,
        "percentile_90d": pct_rank,
        "fee_pct_per_leg": BTC_FEE_PCT,
        "auto_sim_enabled": auto_sim,
        "updated_at": btc_market_state.get("updated_at"),
        "source": btc_market_state.get("source"),
        "last_event_message": (mission or {}).get("last_event_message", ""),
        "completed_missions_count": (mission or {}).get("completed_missions_count", 0),
        "total_realized_gain_eur": (mission or {}).get("total_realized_gain_eur", 0.0),
    }

    if price <= 0:
        return {
            **base_meta,
            "mode": "READY_TO_START",
            "action_status": "WAIT",
            "action_type": "WAIT",
            "headline": "Caricamento prezzo live Bitcoin (BTC/EUR)...",
            "subheadline": "Sto scaricando il prezzo 24/7 e gli ultimi 90 giorni di storico da Kraken.",
            "start_eur": lot,
            "goal_eur": goal_eur,
            "current_value_eur": lot,
            "sats": 0,
            "target_price_eur": 0.0,
            "recalculated": False,
            "recalc_reason": "",
            "steps": [],
        }

    # --- CASE A: HOLDING BITCOIN ---
    if mission and mission.get("status") == "HOLDING" and float(mission.get("btc_qty") or 0) > 0:
        btc_qty = float(mission["btc_qty"])
        sats = int(mission.get("sats") or round(btc_qty * 100_000_000))
        entry_price = float(mission.get("entry_price_eur") or price)
        start_eur = float(mission.get("initial_eur") or lot)
        m_goal_eur = round(start_eur + 0.01, 2)
        completed_steps = list(mission.get("completed_steps") or [])

        gross_now = btc_qty * price
        net_now = round(gross_now * fee_mult, 2)
        pnl_pct = ((price - entry_price) / entry_price * 100.0) if entry_price > 0 else 0.0

        # Exact BTC/EUR sell price to cash out >= m_goal_eur net after exit fee
        req_gross = (m_goal_eur + 0.001) / fee_mult
        target_sell_price = round(req_gross / btc_qty, 2)
        stats = _empirical_hit_stats(highs or closes, target_sell_price)

        # 1. Target reached -> SELL NOW!
        if net_now >= m_goal_eur:
            step_sell = {
                "step_num": len(completed_steps) + 1,
                "status": "ACTION_NOW",
                "action": "SELL",
                "instruction": f"VENDI tutti i {sats:,} satoshi ({btc_qty:.8f} BTC) → EUR",
                "detail": f"Incassi €{net_now:.2f} netti dopo fee (+€{net_now - start_eur:.2f} di guadagno reale!).",
                "progress_pct": 100,
                "hits_90d": stats["hits_90d"],
            }
            return {
                **base_meta,
                "mode": "ACTIVE_MISSION",
                "action_status": "ACTION_NOW",
                "action_type": "SELL",
                "headline": f"VENDI ADESSO: {sats:,} sats → €{net_now:.2f}",
                "subheadline": f"Obiettivo raggiunto! Vendendo ora a €{price:,.2f} chiudi il ciclo a €{net_now:.2f} (+€{net_now - start_eur:.2f} netti).",
                "start_eur": start_eur,
                "goal_eur": m_goal_eur,
                "current_value_eur": net_now,
                "sats": sats,
                "target_price_eur": target_sell_price,
                "recalculated": False,
                "recalc_reason": "",
                "steps": completed_steps + [step_sell],
            }

        # 2. Holding & waiting (with transparent recalc alert if BTC dropped > 5%)
        span = max(1.0, target_sell_price - entry_price)
        progress = int(max(0, min(99, round(((price - entry_price) / span) * 100))))
        missing_pct = max(0.0, ((target_sell_price - price) / price) * 100.0)
        recalculated = pnl_pct <= -5.0
        recalc_reason = (
            f"Bitcoin è sceso del {pnl_pct:.1f}% rispetto all'ingresso. "
            f"Serve un rimbalzo del +{missing_pct:.1f}% fino a €{target_sell_price:,.0f} (livello toccato {stats['hits_90d']} giorni su {stats['total_days']} negli ultimi 90g): "
            f"non vendere in perdita, attendi il recupero."
            if recalculated
            else ""
        )
        est_txt = f" (~{stats['est_days']}g stimati)" if stats.get("est_days") else ""
        step_wait = {
            "step_num": len(completed_steps) + 1,
            "status": "WAITING",
            "action": "SELL",
            "instruction": f"Quando Bitcoin sale a ≥ €{target_sell_price:,.2f}, vendi tutto in EUR",
            "detail": f"Prezzo attuale €{price:,.2f} (manca +{missing_pct:.2f}%). Toccato {stats['hits_90d']} giorni su {stats['total_days']} negli ultimi 90g{est_txt}.",
            "progress_pct": progress,
            "hits_90d": stats["hits_90d"],
        }
        return {
            **base_meta,
            "mode": "ACTIVE_MISSION",
            "action_status": "RECALCULATED" if recalculated else "WAIT",
            "action_type": "WAIT",
            "headline": f"ASPETTA: tieni {sats:,} sats fino a €{target_sell_price:,.2f}",
            "subheadline": f"Valore netto attuale €{net_now:.2f} ({pnl_pct:+.2f}%). Manca +{missing_pct:.2f}% per incassare ≥ €{m_goal_eur:.2f} netti.",
            "start_eur": start_eur,
            "goal_eur": m_goal_eur,
            "current_value_eur": net_now,
            "sats": sats,
            "target_price_eur": target_sell_price,
            "recalculated": recalculated,
            "recalc_reason": recalc_reason,
            "steps": completed_steps + [step_wait],
        }

    # --- CASE B: IDLE (READY TO BUY €1.00 OF BITCOIN) ---
    net_buy_eur = lot * fee_mult
    btc_qty = net_buy_eur / price
    sats = int(round(btc_qty * 100_000_000))
    req_gross = (goal_eur + 0.001) / fee_mult
    target_sell_price = round(req_gross / btc_qty, 2)
    req_move_pct = ((target_sell_price - price) / price) * 100.0
    stats = _empirical_hit_stats(highs or closes, target_sell_price)

    below_sma_pct = ((price - sma20) / sma20 * 100.0) if sma20 > 0 else 0.0
    is_good_entry = (pct_rank <= 55 or below_sma_pct <= -1.0) and stats["hits_90d"] >= 8

    if is_good_entry:
        est_txt = f" (~{stats['est_days']}g stimati)" if stats.get("est_days") else ""
        step1 = {
            "step_num": 1,
            "status": "ACTION_NOW",
            "action": "BUY",
            "instruction": f"Compra €{lot:.2f} di Bitcoin (BTC/EUR) → {sats:,} satoshi",
            "detail": f"Prezzo live €{price:,.2f} (fee Kraken Pro ~{BTC_FEE_PCT:.2f}%). Oggi BTC è più conveniente del {100 - pct_rank}% degli ultimi 90 giorni.",
            "progress_pct": max(15, 100 - pct_rank),
            "hits_90d": stats["hits_90d"],
        }
        step2 = {
            "step_num": 2,
            "status": "UPCOMING",
            "action": "SELL",
            "instruction": f"Quando Bitcoin sale a ≥ €{target_sell_price:,.2f} (+{req_move_pct:.2f}%), vendi tutto",
            "detail": f"Incassi ≥ €{goal_eur:.2f} netti (+€0.01 minimo dopo fee). Prezzo già toccato {stats['hits_90d']} giorni su {stats['total_days']} negli ultimi 90g{est_txt}.",
            "progress_pct": 0,
            "hits_90d": stats["hits_90d"],
        }
        return {
            **base_meta,
            "mode": "READY_TO_START",
            "action_status": "ACTION_NOW",
            "action_type": "BUY",
            "headline": f"COMPRA ADESSO: €{lot:.2f} di Bitcoin ({sats:,} sats)",
            "subheadline": (
                f"Prezzo live €{price:,.2f}. Serve un +{req_move_pct:.2f}% (a €{target_sell_price:,.2f}) per passare da €{lot:.2f} a ≥ €{goal_eur:.2f} netti "
                f"(livello già toccato {stats['hits_90d']} volte negli ultimi 90 giorni)."
            ),
            "start_eur": lot,
            "goal_eur": goal_eur,
            "current_value_eur": lot,
            "sats": sats,
            "target_price_eur": target_sell_price,
            "recalculated": False,
            "recalc_reason": "",
            "steps": [step1, step2],
        }

    # Not on a dip right now -> WAIT honestly
    dip_target = round(min(sma20 * 0.99, btc_market_state["low_90d"] + (btc_market_state["high_90d"] - btc_market_state["low_90d"]) * 0.50), 2)
    step_watch = {
        "step_num": 1,
        "status": "WAITING",
        "action": "BUY",
        "instruction": f"Aspetta un piccolo ritracciamento di Bitcoin sotto €{dip_target:,.2f}",
        "detail": f"Adesso BTC è al percentile {pct_rank}% degli ultimi 90 giorni (vicino ai massimi). Meglio comprare su un piccolo calo.",
        "progress_pct": max(5, 100 - pct_rank),
        "hits_90d": stats["hits_90d"],
    }
    return {
        **base_meta,
        "mode": "READY_TO_START",
        "action_status": "WAIT",
        "action_type": "WAIT",
        "headline": "ASPETTA: Bitcoin è vicino ai massimi recenti",
        "subheadline": f"Prezzo live €{price:,.2f} (percentile {pct_rank}% a 90g). Appena scende in zona sconto, questa pagina ti darà il segnale di acquisto.",
        "start_eur": lot,
        "goal_eur": goal_eur,
        "current_value_eur": lot,
        "sats": sats,
        "target_price_eur": target_sell_price,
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


async def confirm_btc_buy(pool: asyncpg.Pool, amount_eur: float = 1.00, auto: bool = False) -> Dict[str, Any]:
    price = float(btc_market_state.get("price") or 0.0)
    if price <= 0:
        raise ValueError("Prezzo Bitcoin non ancora disponibile")
    lot = max(1.00, round(float(amount_eur), 2))
    goal = round(lot + 0.01, 2)
    fee_mult = 1.0 - (BTC_FEE_PCT / 100.0)
    btc_qty = (lot * fee_mult) / price
    sats = int(round(btc_qty * 100_000_000))
    prefix = "🤖 Acquisto simulato in automatico" if auto else "Acquisto registrato"
    step1 = {
        "step_num": 1,
        "status": "DONE",
        "action": "BUY",
        "instruction": f"{'🤖 ' if auto else ''}Comprato €{lot:.2f} di Bitcoin ({sats:,} satoshi)",
        "detail": f"Ingresso a €{price:,.2f} (fee ~{BTC_FEE_PCT:.2f}% inclusa).",
        "progress_pct": 100,
    }
    msg = f"{prefix}: €{lot:.2f} di Bitcoin ({sats:,} sats) a €{price:,.2f}. Ora monitoro 24/7 il target ≥ €{goal:.2f}!"
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE monetise_btc_mission
            SET status = 'HOLDING', btc_qty = $1, sats = $2, entry_price_eur = $3,
                initial_eur = $4, goal_eur = $5, started_at = NOW(),
                completed_steps_json = $6, recalc_count = 0, recalc_reason = '',
                last_event_message = $7, updated_at = NOW()
            WHERE id = 1
            """,
            btc_qty, sats, price, lot, goal, json.dumps([step1]), msg,
        )
    return await get_btc_plan_snapshot(pool, lot)


async def confirm_btc_sell(pool: asyncpg.Pool, lot_eur: float = 1.00, auto: bool = False) -> Dict[str, Any]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM monetise_btc_mission WHERE id = 1")
        if not row or row["status"] != "HOLDING":
            return await get_btc_plan_snapshot(pool, lot_eur)
        price = float(btc_market_state.get("price") or row["entry_price_eur"] or 1.0)
        fee_mult = 1.0 - (BTC_FEE_PCT / 100.0)
        net_eur = round(float(row["btc_qty"]) * price * fee_mult, 2)
        gain = round(net_eur - float(row["initial_eur"]), 2)
        prefix = "🎉 Vendita simulata in automatico!" if auto else "🎉 Missione Bitcoin completata!"
        msg = f"{prefix} Venduti {int(row['sats']):,} sats a €{price:,.2f} → €{net_eur:.2f} ({gain:+.2f}€ netti)."
        await conn.execute(
            """
            UPDATE monetise_btc_mission
            SET status = 'IDLE', btc_qty = 0.0, sats = 0, entry_price_eur = 0.0,
                completed_steps_json = '[]', recalc_count = 0, recalc_reason = '',
                completed_missions_count = completed_missions_count + 1,
                total_realized_gain_eur = total_realized_gain_eur + $1,
                last_event_message = $2, updated_at = NOW()
            WHERE id = 1
            """,
            gain, msg,
        )
    return await get_btc_plan_snapshot(pool, lot_eur)


async def set_btc_auto_sim(pool: asyncpg.Pool, enabled: bool) -> None:
    msg = (
        "🤖 Auto-Simulazione Bitcoin 24/7 ATTIVA: compro e vendo €1 → €1.01 sui prezzi reali Kraken."
        if enabled
        else "⏸️ Auto-Simulazione Bitcoin in PAUSA (modalità guidata manuale)."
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
            SET status = 'IDLE', btc_qty = 0.0, sats = 0, entry_price_eur = 0.0,
                completed_steps_json = '[]', recalc_count = 0, recalc_reason = '',
                last_event_message = 'Missione Bitcoin azzerata.', updated_at = NOW()
            WHERE id = 1
            """
        )
    return await get_btc_plan_snapshot(pool, lot_eur)


async def run_btc_auto_sim_step(pool: asyncpg.Pool, lot_eur: float = 1.00) -> Dict[str, Any]:
    plan = await get_btc_plan_snapshot(pool, lot_eur)
    if not plan.get("auto_sim_enabled"):
        return {"executed": False}
    if plan.get("action_type") == "BUY":
        await confirm_btc_buy(pool, lot_eur, auto=True)
        return {"executed": True, "action": "BUY"}
    if plan.get("action_type") == "SELL":
        await confirm_btc_sell(pool, lot_eur, auto=True)
        return {"executed": True, "action": "SELL"}
    return {"executed": False}


async def background_btc_worker(pool: asyncpg.Pool, stop_event: asyncio.Event, broadcast_fn) -> None:
    await refresh_btc_market(include_history=True)
    await run_btc_auto_sim_step(pool, lot_eur=1.00)
    await broadcast_fn()
    tick = 0
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=20.0)
        except asyncio.TimeoutError:
            tick += 1
            await refresh_btc_market(include_history=(tick % 15 == 0))
            await run_btc_auto_sim_step(pool, lot_eur=1.00)
            await broadcast_fn()
