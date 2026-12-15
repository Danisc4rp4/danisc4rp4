import datetime as dt
import math
from typing import Any, Callable, Dict, List

from .quant_core import (
    compute_entry_score,
    compute_progress_pct,
    compute_rolling_drawdown_bar,
    empirical_hit_stats as _empirical_hit_stats,
    evaluate_trailing_take_profit,
    is_rebound_ready,
    is_sell_ready,
    load_strategy_params,
)


def _realistic_target_from_history(series: List[float], q: float, fallback: float) -> float:
    """Return a realistic historical quantile from real 90-day rates (not arbitrary math)."""
    if len(series) < 5:
        return fallback
    s = sorted(series)
    idx = (len(s) - 1) * q
    lo, hi = int(math.floor(idx)), int(math.ceil(idx))
    return s[lo] if lo == hi else (s[lo] * (hi - idx) + s[hi] * (idx - lo))


def build_guided_plan(
    lot_eur: float,
    currencies: List[str],
    live_rates: Dict[str, float],
    history: Dict[str, List[Dict[str, Any]]],
    fee_fn: Callable[[float, str], float],
    active_mission: Dict[str, Any] | None = None,
    slot_peaks: Dict[str, float] | None = None,
    wise_balances: Dict[str, float] | None = None,
) -> Dict[str, Any]:
    """Build a simple, grounded 2- or 3-step Wise conversion plan (EUR -> ... -> EUR >= lot + €0.01)
    using real 90-day ECB historical reachability, plus automatic rerouting when holding a foreign currency.
    """
    lot = max(1.00, round(float(lot_eur), 2))
    target_min_eur = round(lot + 0.01, 2)

    # Helper to build 90d series for any cross pair (u -> v)
    def _pair_series(u: str, v: str) -> List[float]:
        if u == v:
            return [1.0]
        if u == "EUR":
            return [float(x["rate"]) for x in history.get(v, [])]
        if v == "EUR":
            return [1.0 / float(x["rate"]) for x in history.get(u, []) if float(x["rate"]) > 0]
        hu = [float(x["rate"]) for x in history.get(u, [])]
        hv = [float(x["rate"]) for x in history.get(v, [])]
        n = min(len(hu), len(hv))
        return [hv[-n + i] / hu[-n + i] for i in range(n) if hu[-n + i] > 0]

    def _live_cross(u: str, v: str) -> float:
        ru = 1.0 if u == "EUR" else float(live_rates.get(u, 1.0))
        rv = 1.0 if v == "EUR" else float(live_rates.get(v, 1.0))
        return rv / ru if ru > 0 else 1.0

    # --- CASE A: USER IS ALREADY HOLDING A FOREIGN CURRENCY IN AN ACTIVE MISSION ---
    if active_mission and active_mission.get("current_currency", "EUR") != "EUR":
        curr = active_mission["current_currency"]
        amt = float(active_mission["current_amount"])
        start_eur = float(active_mission["initial_eur"])
        goal_eur = round(start_eur + 0.01, 2)
        completed_steps: List[Dict[str, Any]] = list(active_mission.get("completed_steps", []))
        recalc_count = int(active_mission.get("recalc_count", 0))
        recalc_reason = active_mission.get("recalc_reason", "")

        # 1. Check direct exit right now: curr -> EUR
        live_eur_curr = float(live_rates.get(curr, 1.0))
        gross_eur_now = amt / live_eur_curr if live_eur_curr > 0 else 0.0
        exit_fee = fee_fn(max(0.01, gross_eur_now), "wise")
        exact_net_eur_now = max(0.0, gross_eur_now - exit_fee)
        net_eur_now = round(exact_net_eur_now, 2)

        # Exact EUR/curr rate needed to cash out >= start_eur + €0.015 unrounded net
        req_gross_eur = start_eur + 0.015 + fee_fn(goal_eur, "wise")
        direct_exit_rate = round(amt / req_gross_eur, 4) if req_gross_eur > 0 else live_eur_curr
        eur_curr_hist = _pair_series("EUR", curr)
        direct_stats = _empirical_hit_stats(eur_curr_hist, direct_exit_rate, "lte")
        entry_rate = float(active_mission.get("entry_rate", live_eur_curr))
        prog = compute_progress_pct(live_eur_curr, entry_rate, direct_exit_rate, inverse=True)
        fx_pnl_pct = round(((entry_rate - live_eur_curr) / entry_rate) * 100.0, 2) if entry_rate > 0 else 0.0
        dd = compute_rolling_drawdown_bar(fx_pnl_pct, threshold_pct=0.5)
        prev_peak = float((slot_peaks or {}).get(curr) or 0.0)
        wise_p = load_strategy_params()["wise"]
        fx_updated = active_mission.get("updated_at")
        fx_hours_held = 0.0
        if isinstance(fx_updated, dt.datetime):
            now_utc = dt.datetime.now(dt.timezone.utc)
            u_utc = fx_updated if fx_updated.tzinfo else fx_updated.replace(tzinfo=dt.timezone.utc)
            fx_hours_held = max(0.0, (now_utc - u_utc).total_seconds() / 3600.0)
        tp = evaluate_trailing_take_profit(
            exact_net_eur=exact_net_eur_now,
            start_eur=start_eur,
            peak_net_eur=prev_peak,
            min_net_buffer_eur=0.015,
            trail_drop_pct=wise_p["trail_drop_pct"],
            hours_held=fx_hours_held,
            breakeven_exit_hours=wise_p["breakeven_exit_hours"],
            stop_loss_pct=wise_p["stop_loss_pct"],
            news_stop_loss_pct=wise_p["news_stop_loss_pct"],
            news_score=0.0,
        )

        # Build live FX slot cards (primary mission currency + any other open non-EUR Wise jars >= €0.50)
        fx_slots: List[Dict[str, Any]] = [{
            "symbol": curr,
            "name": f"{amt:.2f} {curr}",
            "start_eur": round(start_eur, 2),
            "goal_eur": goal_eur,
            "current_value_eur": net_eur_now,
            "pnl_pct": fx_pnl_pct,
            "target_price_eur": direct_exit_rate,
            "target_price_fmt": f"≤ {direct_exit_rate:.4f}",
            "progress_pct": 100 if tp["armed"] else prog,
            "trailing_armed": tp["armed"],
            "trailing_should_sell": tp["should_sell"],
            "parked": fx_pnl_pct <= -0.5,
            "peak_net_eur": tp["new_peak_net_eur"],
            "trailing_floor_eur": tp["trailing_floor_eur"],
        }]
        for w_ccy, w_amt in (wise_balances or {}).items():
            if w_ccy in ("EUR", curr) or w_ccy not in live_rates:
                continue
            r_w = float(live_rates.get(w_ccy) or 0.0)
            if r_w <= 0:
                continue
            g_eur = float(w_amt) / r_w
            if g_eur < 0.50:
                continue
            n_eur = round(max(0.0, g_eur - fee_fn(g_eur, "wise")), 2)
            fx_slots.append({
                "symbol": w_ccy,
                "name": f"{float(w_amt):.2f} {w_ccy}",
                "start_eur": lot,
                "goal_eur": round(lot + 0.01, 2),
                "current_value_eur": n_eur,
                "pnl_pct": round(((n_eur - lot) / lot) * 100.0, 2) if lot > 0 else 0.0,
                "target_price_eur": round(r_w * 0.985, 4),
                "target_price_fmt": f"≤ {r_w * 0.985:.4f}",
                "progress_pct": max(0, min(99, int((n_eur / (lot + 0.01)) * 100))),
                "trailing_armed": False,
                "trailing_should_sell": False,
                "peak_net_eur": 0.0,
                "trailing_floor_eur": round(lot + 0.015, 3),
            })

        # If Trailing Take-Profit triggered -> ACTION NOW!
        if tp["should_sell"]:
            step_now = {
                "step_num": len(completed_steps) + 1,
                "status": "ACTION_NOW",
                "from_currency": curr,
                "to_currency": "EUR",
                "amount_in": round(amt, 2),
                "expected_out": net_eur_now,
                "fee_eur": round(exit_fee, 2),
                "live_rate": round(live_eur_curr, 4),
                "target_rate": direct_exit_rate,
                "instruction": f"🚀 CAMBIA (Trailing TP) tutti i {amt:.2f} {curr} → EUR sull'app Wise",
                "detail": f"Picco €{tp['new_peak_net_eur']:.2f} → incassi €{net_eur_now:.2f} netti (+€{net_eur_now - start_eur:.2f} di guadagno reale!)",
                "progress_pct": 100,
                "hits_90d": direct_stats["hits_90d"],
            }
            return {
                "mode": "ACTIVE_MISSION",
                "action_status": "ACTION_NOW",
                "headline": f"🚀 CAMBIA ADESSO (TRAILING TP): {amt:.2f} {curr} → EUR",
                "subheadline": f"Obiettivo raggiunto e picco catturato! Con questo cambio chiudi a €{net_eur_now:.2f} (+€{net_eur_now - start_eur:.2f} netti).",
                "action_from": curr,
                "action_to": "EUR",
                "action_amount": round(amt, 2),
                "start_eur": start_eur,
                "goal_eur": goal_eur,
                "current_value_eur": net_eur_now,
                "recalculated": recalc_count > 0,
                "recalc_reason": recalc_reason,
                "slots": fx_slots,
                "max_slots": 5,
                "trailing_tp_enabled": True,
                "steps": completed_steps + [step_now],
            }

        # 2. Check if a direct 1-hop RELAY (curr -> next_ccy) is currently favorable & better than waiting for curr -> EUR
        best_relay = None
        for nxt in currencies:
            if nxt == curr:
                continue
            cross_live = _live_cross(curr, nxt)
            cross_hist = _pair_series(curr, nxt)
            p80_cross = _realistic_target_from_history(cross_hist, 0.80, cross_live * 1.01)

            # Simulate jumping curr -> nxt NOW
            fee_relay = fee_fn(max(0.01, gross_eur_now), "wise")
            net_eur_relay = max(0.0, gross_eur_now - fee_relay)
            nxt_amt = net_eur_relay * float(live_rates.get(nxt, 1.0))

            # What EUR/nxt rate would close >= goal_eur?
            req_gross_final = goal_eur + fee_fn(goal_eur, "wise")
            nxt_exit_rate = round(nxt_amt / req_gross_final, 4) if req_gross_final > 0 else 1.0
            nxt_hist = _pair_series("EUR", nxt)
            nxt_stats = _empirical_hit_stats(nxt_hist, nxt_exit_rate, "lte")

            # Only recommend switching right now if cross pair is currently near top 20% AND target exit is realistically reachable in 90d
            if cross_live >= p80_cross and nxt_stats["hits_90d"] > max(direct_stats["hits_90d"], 4):
                cand = {
                    "next_ccy": nxt,
                    "cross_live": round(cross_live, 4),
                    "nxt_amt": round(nxt_amt, 2),
                    "fee_relay": round(fee_relay, 2),
                    "nxt_exit_rate": nxt_exit_rate,
                    "nxt_stats": nxt_stats,
                }
                if best_relay is None or cand["nxt_stats"]["hits_90d"] > best_relay["nxt_stats"]["hits_90d"]:
                    best_relay = cand

        if best_relay is not None:
            nxt = best_relay["next_ccy"]
            relay_step = {
                "step_num": len(completed_steps) + 1,
                "status": "ACTION_NOW",
                "from_currency": curr,
                "to_currency": nxt,
                "amount_in": round(amt, 2),
                "expected_out": best_relay["nxt_amt"],
                "fee_eur": best_relay["fee_relay"],
                "live_rate": best_relay["cross_live"],
                "target_rate": best_relay["cross_live"],
                "instruction": f"Ricalcolo: cambia {amt:.2f} {curr} → {nxt} sull'app Wise",
                "detail": f"{curr}/{nxt} è ai massimi recenti: saltare in {nxt} accelera il ritorno a €{goal_eur:.2f}.",
                "progress_pct": 100,
                "hits_90d": best_relay["nxt_stats"]["hits_90d"],
            }
            final_step = {
                "step_num": len(completed_steps) + 2,
                "status": "UPCOMING",
                "from_currency": nxt,
                "to_currency": "EUR",
                "amount_in": best_relay["nxt_amt"],
                "expected_out": goal_eur,
                "fee_eur": round(fee_fn(goal_eur, "wise"), 2),
                "live_rate": round(float(live_rates.get(nxt, 1.0)), 4),
                "target_rate": best_relay["nxt_exit_rate"],
                "instruction": f"Poi cambia {nxt} → EUR quando EUR/{nxt} ≤ {best_relay['nxt_exit_rate']:.4f}",
                "detail": f"Tasso raggiunto {best_relay['nxt_stats']['hits_90d']} giorni su {best_relay['nxt_stats']['total_days']} negli ultimi 90g.",
                "progress_pct": 0,
                "hits_90d": best_relay["nxt_stats"]["hits_90d"],
            }
            return {
                "mode": "ACTIVE_MISSION",
                "action_status": "ACTION_NOW",
                "headline": f"PIANO RICALCOLATO — CAMBIA ADESSO: {amt:.2f} {curr} → {nxt}",
                "subheadline": f"{curr} è rimasto indietro verso l'Euro ma è forte su {nxt}: conviene saltare in {nxt} per raggiungere €{goal_eur:.2f} più velocemente.",
                "action_from": curr,
                "action_to": nxt,
                "action_amount": round(amt, 2),
                "start_eur": start_eur,
                "goal_eur": goal_eur,
                "current_value_eur": net_eur_now,
                "recalculated": True,
                "recalc_reason": f"Percorso ricalcolato via {nxt} (tasso di uscita toccato {best_relay['nxt_stats']['hits_90d']} volte in 90g vs {direct_stats['hits_90d']} per {curr} diretto).",
                "slots": fx_slots,
                "max_slots": 5,
                "trailing_tp_enabled": True,
                "steps": completed_steps + [relay_step, final_step],
            }

        # 3. Otherwise WAIT patiently while showing exact progress bar (or Trailing TP armed) toward EUR exit
        gap_pct = round(((live_eur_curr - direct_exit_rate) / live_eur_curr) * 100.0, 2)
        recalc_threshold_pct = dd["recalc_threshold_pct"]
        recalc_checks_done = dd["recalc_checks_done"]
        recalc_used_pct = dd["recalc_used_pct"]

        wait_step = {
            "step_num": len(completed_steps) + 1,
            "status": "WAITING",
            "from_currency": curr,
            "to_currency": "EUR",
            "amount_in": round(amt, 2),
            "expected_out": goal_eur,
            "fee_eur": round(exit_fee, 2),
            "live_rate": round(live_eur_curr, 4),
            "target_rate": direct_exit_rate,
            "instruction": (
                f"🚀 TRAILING ATTIVO su {amt:.2f} {curr}: picco €{tp['new_peak_net_eur']:.2f}, floor €{tp['trailing_floor_eur']:.2f}"
                if tp["armed"]
                else f"Aspetta e poi cambia {amt:.2f} {curr} → EUR"
            ),
            "detail": (
                f"Profitto già blindato! Lascio correre finché {curr} si rafforza; avviso di cambiare se arretra dello 0.50% dal picco."
                if tp["armed"]
                else (
                    f"Attuale: 1 EUR = {live_eur_curr:.4f} {curr} · Serve ≤ {direct_exit_rate:.4f} "
                    f"(manca {gap_pct:+.2f}% · toccato {direct_stats['hits_90d']} giorni negli ultimi 90g)"
                )
            ),
            "progress_pct": 100 if tp["armed"] else prog,
            "pnl_pct": fx_pnl_pct,
            "hits_90d": direct_stats["hits_90d"],
        }

        recalc_note = ""
        if recalc_checks_done >= 1:
            recalc_note = (
                f"Ricalcolo #{recalc_checks_done} confermato ({fx_pnl_pct:.2f}%): tenere {curr} resta la scelta migliore "
                f"al momento (target toccato {direct_stats['hits_90d']} giorni in 90g). Barra resettata sul prossimo -0.5%."
            )

        # If Wise has free slots (< 5), also suggest the best next currency to open manually on Wise!
        extra_steps: List[Dict[str, Any]] = []
        held_fx = {s["symbol"] for s in fx_slots}
        if len(fx_slots) < 5:
            best_extra = None
            for cand_c in currencies:
                if cand_c in held_fx:
                    continue
                live_c = float(live_rates.get(cand_c, 0.0))
                hist_c = _pair_series("EUR", cand_c)
                if live_c <= 0 or len(hist_c) < 10:
                    continue
                f1 = fee_fn(lot, "wise")
                amt_c = round(max(0.01, lot - f1) * live_c, 2 if cand_c != "JPY" else 0)
                req_g = target_min_eur + fee_fn(target_min_eur, "wise")
                ex_r = round(amt_c / req_g, 4) if req_g > 0 else live_c
                st_c = _empirical_hit_stats(hist_c, ex_r, "lte")
                cheap_c = int(round((sum(1 for v in hist_c if v <= live_c) / len(hist_c)) * 100))
                prev_c = hist_c[-2] if len(hist_c) >= 2 else live_c
                dchg = ((prev_c - live_c) / prev_c * 100.0) if prev_c > 0 else 0.0
                sc = compute_entry_score(st_c["hits_90d"], 100 - cheap_c, day_change_pct=dchg)
                rdy = cheap_c >= 55 and st_c["hits_90d"] >= 5 and is_rebound_ready(dchg, min_green_pct=0.05, max_chase_pct=2.50)
                cand_ex = {"ccy": cand_c, "live": live_c, "amt": amt_c, "exit": ex_r, "stats": st_c, "cheap": cheap_c, "dchg": dchg, "ready": rdy, "score": sc}
                if best_extra is None or (cand_ex["ready"], cand_ex["stats"]["hits_90d"] >= 5, cand_ex["score"]) > (best_extra["ready"], best_extra["stats"]["hits_90d"] >= 5, best_extra["score"]):
                    best_extra = cand_ex
            if best_extra is not None:
                ready_ex = best_extra["ready"]
                extra_steps.append({
                    "step_num": len(completed_steps) + 2,
                    "status": "ACTION_NOW" if ready_ex else "UPCOMING",
                    "from_currency": "EUR",
                    "to_currency": best_extra["ccy"],
                    "amount_in": lot,
                    "expected_out": best_extra["amt"],
                    "instruction": (
                        f"Slot #{len(fx_slots)+1}/3 consigliato su Wise: cambia €{lot:.2f} EUR → {best_extra['ccy']}"
                        if ready_ex
                        else f"Slot #{len(fx_slots)+1}/3 (opzionale): tieni d'occhio {best_extra['ccy']} su Wise"
                    ),
                    "detail": (
                        f"Tasso live {best_extra['live']:.4f} (convenienza {best_extra['cheap']}% vs 90g) · "
                        f"Target uscita ≤ {best_extra['exit']:.4f} toccato {best_extra['stats']['hits_90d']}/{best_extra['stats']['total_days']}g."
                    ),
                    "progress_pct": best_extra["cheap"],
                    "hits_90d": best_extra["stats"]["hits_90d"],
                })

        return {
            "mode": "ACTIVE_MISSION",
            "action_status": "WAIT",
            "headline": (
                f"🚀 TRAILING TP ATTIVO — {amt:.2f} {curr} (€{net_eur_now:.2f})"
                if tp["armed"]
                else f"ASPETTA — Tieni i tuoi {amt:.2f} {curr} ({len(fx_slots)}/5 slot)"
            ),
            "subheadline": (
                f"Valore netto adesso: €{net_eur_now:.2f} (obiettivo ≥ €{goal_eur:.2f}, Trailing TP attivo). "
                f"Wise è in sola lettura: puoi aprire fino a 3 valute in parallelo dall'app Wise e le rileverò in automatico."
            ),
            "action_from": curr,
            "action_to": "EUR",
            "action_amount": round(amt, 2),
            "start_eur": start_eur,
            "goal_eur": goal_eur,
            "current_value_eur": net_eur_now,
            "recalculated": bool(recalc_note) or recalc_count > 0,
            "recalc_reason": recalc_note or recalc_reason,
            "slots": fx_slots,
            "max_slots": 5,
            "trailing_tp_enabled": True,
            "steps": completed_steps + [wait_step] + extra_steps,
        }

    # --- CASE B: NO ACTIVE FOREIGN CURRENCY POSITION -> RECOMMEND THE BEST REALISTIC STARTING PLAN FROM EUR ---
    best_plan = None
    for ccy in currencies:
        live = float(live_rates.get(ccy, 1.0))
        hist_vals = _pair_series("EUR", ccy)
        if len(hist_vals) < 10:
            continue

        # Entry fee on €1.00 -> ccy
        fee1 = fee_fn(lot, "wise")
        net_in_eur = max(0.01, lot - fee1)
        amt_ccy = round(net_in_eur * live, 2 if ccy != "JPY" else 0)

        # Direct 2-step exit target for >= €1.01
        req_gross = target_min_eur + fee_fn(target_min_eur, "wise")
        exit_rate_2step = round(amt_ccy / req_gross, 4) if req_gross > 0 else live
        stats_2step = _empirical_hit_stats(hist_vals, exit_rate_2step, "lte")

        # How cheap is `ccy` today compared to its real 90-day range? (higher = cheaper today = better entry!)
        cheaper_days = sum(1 for v in hist_vals if v <= live)
        cheapness_pct = int(round((cheaper_days / len(hist_vals)) * 100))
        prev_rate = hist_vals[-2] if len(hist_vals) >= 2 else live
        # Positive day_chg means `ccy` is rebounding (strengthening vs EUR) today
        day_chg_pct = ((prev_rate - live) / prev_rate * 100.0) if prev_rate > 0 else 0.0

        # Shared Dip + Rebound Momentum score from quant_core.py
        score = compute_entry_score(
            stats_2step["hits_90d"],
            100 - cheapness_pct,
            day_change_pct=day_chg_pct,
        )

        cand = {
            "ccy": ccy,
            "live": live,
            "fee1": fee1,
            "amt_ccy": amt_ccy,
            "exit_rate": exit_rate_2step,
            "stats": stats_2step,
            "cheapness_pct": cheapness_pct,
            "day_chg_pct": day_chg_pct,
            "score": score,
        }
        if best_plan is None or cand["score"] > best_plan["score"]:
            best_plan = cand

    if best_plan is None:
        return {
            "mode": "IDLE",
            "action_status": "WAIT",
            "headline": "ASPETTA — Caricamento dati storici BCE in corso...",
            "subheadline": "Riprova tra qualche secondo.",
            "start_eur": lot,
            "goal_eur": target_min_eur,
            "current_value_eur": lot,
            "recalculated": False,
            "recalc_reason": "",
            "steps": [],
        }

    ccy = best_plan["ccy"]
    stats = best_plan["stats"]
    # Require realistic reachability + active green rebound (no falling knives!)
    action_ready = (
        best_plan["cheapness_pct"] >= 55
        and stats["hits_90d"] >= 5
        and is_rebound_ready(best_plan["day_chg_pct"], min_green_pct=0.05, max_chase_pct=2.50)
    )

    step1 = {
        "step_num": 1,
        "status": "ACTION_NOW" if action_ready else "WAITING",
        "from_currency": "EUR",
        "to_currency": ccy,
        "amount_in": lot,
        "expected_out": best_plan["amt_ccy"],
        "fee_eur": round(best_plan["fee1"], 2),
        "live_rate": round(best_plan["live"], 4),
        "target_rate": round(best_plan["live"], 4),
        "instruction": f"Cambia €{lot:.2f} EUR → {ccy} sull'app Wise",
        "detail": (
            f"Ricevi circa {best_plan['amt_ccy']} {ccy} (fee Wise €{best_plan['fee1']:.2f}). "
            f"Oggi {ccy} è più conveniente del {best_plan['cheapness_pct']}% degli ultimi 90 giorni."
        ),
        "progress_pct": best_plan["cheapness_pct"],
        "hits_90d": stats["hits_90d"],
    }

    est_txt = f"~{stats['est_days']} giorni stimati" if stats.get("est_days") else "tempistica incerta"
    step2 = {
        "step_num": 2,
        "status": "UPCOMING",
        "from_currency": ccy,
        "to_currency": "EUR",
        "amount_in": best_plan["amt_ccy"],
        "expected_out": target_min_eur,
        "fee_eur": round(fee_fn(target_min_eur, "wise"), 2),
        "live_rate": round(best_plan["live"], 4),
        "target_rate": best_plan["exit_rate"],
        "instruction": f"Quando EUR/{ccy} scende a ≤ {best_plan['exit_rate']:.4f}, cambia {ccy} → EUR",
        "detail": (
            f"Incassi ≥ €{target_min_eur:.2f} netti (+€0.01 minimo). "
            f"Tasso realmente toccato {stats['hits_90d']} giorni su {stats['total_days']} negli ultimi 90g ({est_txt})."
        ),
        "progress_pct": 0,
        "hits_90d": stats["hits_90d"],
    }

    if action_ready:
        headline = f"CAMBIA ADESSO: €{lot:.2f} EUR → {ccy} sull'app Wise"
        subheadline = (
            f"Piano in 2 tappe realistiche basato sugli ultimi 90 giorni: compri ~{best_plan['amt_ccy']} {ccy} oggi "
            f"e torni in EUR a ≥ €{target_min_eur:.2f} (tasso di uscita già toccato {stats['hits_90d']} volte in 90 giorni). "
            f"Appena fai il cambio su Wise, questa pagina lo rileverà in automatico!"
        )
    else:
        headline = "ASPETTA — Nessun cambio abbastanza conveniente adesso"
        subheadline = (
            f"La miglior candidata attuale è {ccy} (convenienza {best_plan['cheapness_pct']}° percentile, "
            f"target €{target_min_eur:.2f} toccato {stats['hits_90d']} giorni su {stats['total_days']}), "
            f"ma conviene attendere un calo più netto prima di pagare la commissione Wise."
        )

    return {
        "mode": "READY_TO_START",
        "action_status": "ACTION_NOW" if action_ready else "WAIT",
        "headline": headline,
        "subheadline": subheadline,
        "action_from": "EUR",
        "action_to": ccy,
        "action_amount": lot,
        "start_eur": lot,
        "goal_eur": target_min_eur,
        "current_value_eur": lot,
        "recalculated": False,
        "recalc_reason": "",
        "steps": [step1, step2],
    }
