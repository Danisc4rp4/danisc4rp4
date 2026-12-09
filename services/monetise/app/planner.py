import datetime as dt
import math
from typing import Any, Callable, Dict, List


def _empirical_hit_stats(series: List[float], target: float, direction: str) -> Dict[str, Any]:
    """Count how many days in the last 90-day real ECB history actually reached `target`."""
    if not series:
        return {"hits_90d": 0, "hit_rate_pct": 0, "est_days": None}
    if direction == "gte":
        hits = sum(1 for v in series if v >= target)
    else:
        hits = sum(1 for v in series if v <= target)
    total = len(series)
    rate_pct = int(round((hits / total) * 100)) if total > 0 else 0
    est_days = max(2, int(round(total / max(1, hits)))) if hits > 0 else None
    return {
        "hits_90d": hits,
        "total_days": total,
        "hit_rate_pct": rate_pct,
        "est_days": est_days,
    }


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
        net_eur_now = round(max(0.0, gross_eur_now - exit_fee), 2)

        # Exact EUR/curr rate needed to cash out >= goal_eur
        req_gross_eur = goal_eur + fee_fn(goal_eur, "wise")
        direct_exit_rate = round(amt / req_gross_eur, 4) if req_gross_eur > 0 else live_eur_curr
        eur_curr_hist = _pair_series("EUR", curr)
        direct_stats = _empirical_hit_stats(eur_curr_hist, direct_exit_rate, "lte")

        # If we can close right now with >= +€0.01 net -> ACTION NOW!
        if net_eur_now >= goal_eur:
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
                "instruction": f"Cambia tutti i {amt:.2f} {curr} → EUR sull'app Wise",
                "detail": f"Incassi €{net_eur_now:.2f} netti (+€{net_eur_now - start_eur:.2f} di guadagno reale!)",
                "progress_pct": 100,
                "hits_90d": direct_stats["hits_90d"],
            }
            return {
                "mode": "ACTIVE_MISSION",
                "action_status": "ACTION_NOW",
                "headline": f"CAMBIA ADESSO: {amt:.2f} {curr} → EUR",
                "subheadline": f"Obiettivo raggiunto! Con questo cambio chiudi il programma a €{net_eur_now:.2f} (+€{net_eur_now - start_eur:.2f} netti).",
                "action_from": curr,
                "action_to": "EUR",
                "action_amount": round(amt, 2),
                "start_eur": start_eur,
                "goal_eur": goal_eur,
                "current_value_eur": net_eur_now,
                "recalculated": recalc_count > 0,
                "recalc_reason": recalc_reason,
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
                "steps": completed_steps + [relay_step, final_step],
            }

        # 3. Otherwise WAIT patiently while showing exact progress bar toward EUR exit
        # Progress from entry_rate down toward direct_exit_rate
        entry_rate = float(active_mission.get("entry_rate", live_eur_curr))
        total_span = max(0.0001, entry_rate - direct_exit_rate)
        moved = entry_rate - live_eur_curr
        prog = int(max(0, min(99, round((moved / total_span) * 100))))
        gap_pct = round(((live_eur_curr - direct_exit_rate) / live_eur_curr) * 100.0, 2)
        fx_pnl_pct = round(((entry_rate - live_eur_curr) / entry_rate) * 100.0, 2) if entry_rate > 0 else 0.0
        recalc_threshold_pct = 1.2
        drawdown = max(0.0, -fx_pnl_pct)
        recalc_checks_done = int(drawdown // recalc_threshold_pct)
        rem_drawdown = drawdown - (recalc_checks_done * recalc_threshold_pct)
        recalc_used_pct = int(max(0, min(99, round((rem_drawdown / recalc_threshold_pct) * 100))))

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
            "instruction": f"Aspetta e poi cambia {amt:.2f} {curr} → EUR",
            "detail": (
                f"Attuale: 1 EUR = {live_eur_curr:.4f} {curr} · Serve ≤ {direct_exit_rate:.4f} "
                f"(manca {gap_pct:+.2f}% · toccato {direct_stats['hits_90d']} giorni negli ultimi 90g)"
            ),
            "progress_pct": prog,
            "pnl_pct": fx_pnl_pct,
            "recalc_threshold_pct": recalc_threshold_pct,
            "recalc_used_pct": recalc_used_pct,
            "hits_90d": direct_stats["hits_90d"],
        }

        recalc_note = ""
        if recalc_checks_done >= 1:
            recalc_note = (
                f"Ricalcolo #{recalc_checks_done} confermato ({fx_pnl_pct:.2f}%): tenere {curr} resta la scelta migliore "
                f"al momento (target toccato {direct_stats['hits_90d']} giorni in 90g). Barra resettata sul prossimo -1.2%."
            )

        return {
            "mode": "ACTIVE_MISSION",
            "action_status": "WAIT",
            "headline": f"ASPETTA — Tieni i tuoi {amt:.2f} {curr}",
            "subheadline": (
                f"Valore netto adesso: €{net_eur_now:.2f} (obiettivo ≥ €{goal_eur:.2f}). "
                f"Ti avviso qui appena EUR/{curr} scende a {direct_exit_rate:.4f} o appena conviene ricalcolare verso un'altra valuta."
            ),
            "action_from": curr,
            "action_to": "EUR",
            "action_amount": round(amt, 2),
            "start_eur": start_eur,
            "goal_eur": goal_eur,
            "current_value_eur": net_eur_now,
            "recalculated": bool(recalc_note) or recalc_count > 0,
            "recalc_reason": recalc_note or recalc_reason,
            "steps": completed_steps + [wait_step],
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

        # How cheap is `ccy` today compared to its real 90-day range? (percentile 0..100, higher = cheaper today = better entry!)
        cheaper_days = sum(1 for v in hist_vals if v <= live)
        cheapness_pct = int(round((cheaper_days / len(hist_vals)) * 100))

        # Score combines: (1) how cheap the currency is TODAY vs 90d history + (2) how often the >=€1.01 exit rate was actually hit in the last 90 days!
        score = cheapness_pct * 0.6 + stats_2step["hit_rate_pct"] * 1.4

        cand = {
            "ccy": ccy,
            "live": live,
            "fee1": fee1,
            "amt_ccy": amt_ccy,
            "exit_rate": exit_rate_2step,
            "stats": stats_2step,
            "cheapness_pct": cheapness_pct,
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
    # Require realistic reachability: currency is in the cheaper half today (>=65th percentile) AND exit target was actually reached in the last 90 days!
    action_ready = best_plan["cheapness_pct"] >= 65 and stats["hits_90d"] >= 5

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
