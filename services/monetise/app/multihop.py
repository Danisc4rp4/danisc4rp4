import math
from typing import Any, Callable, Dict, List


def _percentile(sorted_vals: List[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = (len(sorted_vals) - 1) * q
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] * (hi - idx) + sorted_vals[hi] * (idx - lo)


def analyze_lot_efficiency(
    fee_fn: Callable[[float, str], float],
    fee_key: str,
) -> List[Dict[str, Any]]:
    """Compare effective fee drag across micro-lot sizes (€0.50, €1.00, €2.35 Wise sweet-spot, €4.00)."""
    presets = [
        (0.50, "€0.50 Ultra-Micro"),
        (1.00, "€1.00 Unit Lot"),
        (2.35, "€2.35 Wise 1¢ Optimal"),
        (4.00, "€4.00 Standard Micro"),
    ]
    rows = []
    for lot, label in presets:
        f1 = fee_fn(lot, fee_key)
        one_way_pct = (f1 / lot) * 100.0
        two_hop_pct = ((f1 * 2) / lot) * 100.0
        three_hop_pct = ((f1 * 3) / lot) * 100.0
        rows.append(
            {
                "lot_eur": lot,
                "label": label,
                "fee_per_hop_eur": round(f1, 4),
                "one_hop_fee_pct": round(one_way_pct, 3),
                "two_hop_roundtrip_pct": round(two_hop_pct, 2),
                "three_hop_cycle_pct": round(three_hop_pct, 2),
                "cent_rounding_penalty": fee_key == "wise" and one_way_pct > 0.55,
            }
        )
    return rows


def build_currency_stats(
    currencies: List[str],
    live_rates: Dict[str, float],
    history: Dict[str, List[Dict[str, Any]]],
) -> Dict[str, Dict[str, float]]:
    """Compute 20-day mean, std, Z-score, and 85th-percentile cheapness for each EUR/CCY pair."""
    stats: Dict[str, Dict[str, float]] = {
        "EUR": {
            "live": 1.0,
            "mean": 1.0,
            "std": 0.0,
            "z": 0.0,
            "p85_cheap": 1.0,
            "p15_strong": 1.0,
            "underval_pct": 0.0,
        }
    }
    for ccy in currencies:
        live = float(live_rates.get(ccy, 1.0))
        hist_vals = [float(x["rate"]) for x in history.get(ccy, [])[-25:]]
        series = hist_vals + [live]
        if len(series) >= 5:
            mean = sum(series) / len(series)
            var = sum((x - mean) ** 2 for x in series) / len(series)
            std = math.sqrt(var) if var > 0 else mean * 0.005
            s_sorted = sorted(series)
            p85 = _percentile(s_sorted, 0.85)
            p15 = _percentile(s_sorted, 0.15)
        else:
            mean = live
            std = live * 0.005
            p85 = live * 1.008
            p15 = live * 0.992

        z = (live - mean) / std if std > 0 else 0.0
        underval_pct = ((live - mean) / mean) * 100.0 if mean > 0 else 0.0
        stats[ccy] = {
            "live": live,
            "mean": mean,
            "std": std,
            "z": z,
            "p85_cheap": max(mean * 1.003, p85),
            "p15_strong": min(mean * 0.997, p15),
            "underval_pct": underval_pct,
        }
    return stats


def compute_cross_z_score(
    from_ccy: str,
    to_ccy: str,
    live_rates: Dict[str, float],
    history: Dict[str, List[Dict[str, Any]]],
) -> Dict[str, float]:
    """Compute live cross rate R(from -> to) and its 20-day Cross Z-Score."""
    r_from = 1.0 if from_ccy == "EUR" else float(live_rates.get(from_ccy, 1.0))
    r_to = 1.0 if to_ccy == "EUR" else float(live_rates.get(to_ccy, 1.0))
    live_cross = r_to / r_from if r_from > 0 else 1.0

    h_from = [1.0] * 25 if from_ccy == "EUR" else [float(x["rate"]) for x in history.get(from_ccy, [])[-25:]]
    h_to = [1.0] * 25 if to_ccy == "EUR" else [float(x["rate"]) for x in history.get(to_ccy, [])[-25:]]
    n = min(len(h_from), len(h_to))
    cross_series = [h_to[-n + i] / h_from[-n + i] for i in range(n) if h_from[-n + i] > 0] + [live_cross]

    if len(cross_series) >= 5:
        mean = sum(cross_series) / len(cross_series)
        var = sum((x - mean) ** 2 for x in cross_series) / len(cross_series)
        std = math.sqrt(var) if var > 0 else mean * 0.004
    else:
        mean = live_cross
        std = live_cross * 0.004

    z = (live_cross - mean) / std if std > 0 else 0.0
    dev_pct = ((live_cross - mean) / mean) * 100.0 if mean > 0 else 0.0
    return {
        "live_cross": live_cross,
        "mean_cross": mean,
        "z_cross": z,
        "dev_pct": dev_pct,
    }


def scan_multihop_cycles(
    currencies: List[str],
    live_rates: Dict[str, float],
    history: Dict[str, List[Dict[str, Any]]],
    lot_eur: float,
    fee_key: str,
    fee_fn: Callable[[float, str], float],
) -> Dict[str, Any]:
    """Evaluate 2-hop (EUR->A->EUR), 3-hop (EUR->A->B->EUR), and 4-hop (EUR->A->B->C->EUR) cycles.

    Computes BOTH:
      1. Instantaneous Bellman-Ford product (t=0 simultaneous execution)
      2. Temporal Relay DP expected cycle return (entering A at live rate, relaying A->B
         when A reverts to mean & B hits its 20d 85th-percentile dip, closing -> EUR at mean/p15)
    """
    lot = max(0.50, round(float(lot_eur), 2))
    cstats = build_currency_stats(currencies, live_rates, history)

    def _sim_instant_cycle(path: List[str]) -> Dict[str, Any]:
        eur_equiv = lot
        total_fees = 0.0
        for i in range(len(path) - 1):
            fee = fee_fn(eur_equiv, fee_key)
            total_fees += fee
            eur_equiv = max(0.0, eur_equiv - fee)
            # Instantaneous cross rate on single mid-market matrix cancels out to 1.0 in EUR terms
        net_pnl = eur_equiv - lot
        return {
            "final_eur": round(eur_equiv, 4),
            "net_pnl_eur": round(net_pnl, 4),
            "net_pnl_pct": round((net_pnl / lot) * 100.0, 3),
            "fees_eur": round(total_fees, 4),
        }

    def _sim_temporal_relay(path: List[str]) -> Dict[str, Any]:
        # path = ['EUR', c1, ..., ck, 'EUR']
        hops = len(path) - 1
        c1 = path[1]
        # Hop 1 executes NOW at live EUR -> c1 rate
        fee1 = fee_fn(lot, fee_key)
        net_eur_1 = max(0.0, lot - fee1)
        amt_curr = net_eur_1 * cstats[c1]["live"]
        total_fees = fee1
        steps_detail = [
            {
                "hop": 1,
                "pair": f"EUR → {c1}",
                "trigger": f"NOW @ {cstats[c1]['live']:.4f}",
                "fee_eur": round(fee1, 4),
            }
        ]

        curr_ccy = c1
        # Intermediate cross-currency relay hops (ci -> cj without returning to EUR!)
        for idx in range(1, hops - 1):
            next_ccy = path[idx + 1]
            # Relay triggers when curr_ccy appreciates back to its 20d p15/mean while next_ccy dips to its 20d p85
            target_eur_curr = (cstats[curr_ccy]["mean"] + cstats[curr_ccy]["p15_strong"]) / 2.0
            target_eur_next = cstats[next_ccy]["p85_cheap"]
            target_cross_rate = target_eur_next / target_eur_curr

            gross_eur_at_relay = amt_curr / target_eur_curr
            fee_h = fee_fn(gross_eur_at_relay, fee_key)
            total_fees += fee_h
            net_eur_at_relay = max(0.0, gross_eur_at_relay - fee_h)
            amt_curr = net_eur_at_relay * target_eur_next
            steps_detail.append(
                {
                    "hop": idx + 1,
                    "pair": f"{curr_ccy} → {next_ccy}",
                    "trigger": f"{curr_ccy}/{next_ccy} ≥ {target_cross_rate:.4f}",
                    "fee_eur": round(fee_h, 4),
                }
            )
            curr_ccy = next_ccy

        # Final hop: curr_ccy -> EUR when curr_ccy reverts to its 20d strong/mean band
        target_exit_eur_rate = (cstats[curr_ccy]["mean"] + cstats[curr_ccy]["p15_strong"]) / 2.0
        gross_eur_final = amt_curr / target_exit_eur_rate
        fee_last = fee_fn(gross_eur_final, fee_key)
        total_fees += fee_last
        final_eur = max(0.0, gross_eur_final - fee_last)
        steps_detail.append(
            {
                "hop": hops,
                "pair": f"{curr_ccy} → EUR",
                "trigger": f"EUR/{curr_ccy} ≤ {target_exit_eur_rate:.4f}",
                "fee_eur": round(fee_last, 4),
            }
        )

        # Fee saved vs naive round-trips back through EUR at every step: (2*(hops-1) - hops) = (hops - 2) legs saved!
        naive_legs = 2 * (hops - 1)
        legs_saved = max(0, naive_legs - hops)
        net_pnl = final_eur - lot
        net_pct = (net_pnl / lot) * 100.0
        unit_1eur_out = 1.0 + (net_pct / 100.0)

        return {
            "path": path,
            "path_label": " → ".join(path),
            "hops": hops,
            "entry_z_score": round(cstats[c1]["z"], 2),
            "lot_in_eur": lot,
            "expected_out_eur": round(final_eur, 4),
            "net_pnl_eur": round(net_pnl, 4),
            "net_pnl_pct": round(net_pct, 2),
            "unit_1eur_projected": round(unit_1eur_out, 4),
            "total_fees_eur": round(total_fees, 4),
            "fee_legs_saved": legs_saved,
            "profitable": round(net_pnl, 2) >= 0.01,
            "ready_now": cstats[c1]["z"] >= 0.9 and round(net_pnl, 2) >= 0.01,
            "steps": steps_detail,
        }

    candidates: List[Dict[str, Any]] = []
    # 2-hop cycles
    for a in currencies:
        candidates.append(_sim_temporal_relay(["EUR", a, "EUR"]))
    # 3-hop cycles (EUR -> A -> B -> EUR)
    for a in currencies:
        for b in currencies:
            if b == a:
                continue
            candidates.append(_sim_temporal_relay(["EUR", a, b, "EUR"]))
    # 4-hop cycles (EUR -> A -> B -> C -> EUR) — evaluate top 4 entry currencies to keep scan <2ms
    top_entries = sorted(currencies, key=lambda c: cstats[c]["z"], reverse=True)[:4]
    for a in top_entries:
        for b in currencies:
            if b == a:
                continue
            for c in top_entries:
                if c in (a, b):
                    continue
                candidates.append(_sim_temporal_relay(["EUR", a, b, c, "EUR"]))

    candidates.sort(key=lambda x: (x["ready_now"], x["net_pnl_eur"]), reverse=True)

    best_2hop = next((c for c in candidates if c["hops"] == 2), None)
    top_multihop = [c for c in candidates if c["hops"] >= 3][:6]
    instant_3hop_check = _sim_instant_cycle(["EUR", "USD", "GBP", "EUR"])

    return {
        "lot_eur": lot,
        "fee_profile": fee_key,
        "total_cycles_evaluated": len(candidates),
        "instant_triangular_check": instant_3hop_check,
        "best_2hop": best_2hop,
        "top_multihop_relays": top_multihop,
        "lot_efficiency": analyze_lot_efficiency(fee_fn, fee_key),
    }
