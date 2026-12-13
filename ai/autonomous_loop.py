#!/usr/bin/env python3
"""
Gemma Autonomous PR Loop for danisc4rp4 (Zero external Python dependencies).

Workflow:
1. Check GitHub for any open Gemma PR (branch `gemma/*`). If one exists -> STOP immediately.
2. Collect live read-only telemetry from Monetise API (Wise FX, Trading 212, Kraken Pro) + /metrics + repo files.
3. Ask local Google Gemma (`danisc4rp4-coder` via Ollama) to propose 1 high-impact improvement
   in `profits`, `monitoring`, or `tests`, with a detailed Italian PR description.
4. Apply edits on a fresh feature branch `gemma/<timestamp>-<slug>` with strict safety guardrails.
5. Run syntax checks + unit tests. If anything fails -> rollback & abort (never open a broken PR).
6. Commit, push feature branch, and open a detailed GitHub Pull Request via `gh pr create`.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
MODEL_NAME = os.getenv("CODER_AI_MODEL", "danisc4rp4-coder")
MONETISE_URL = os.getenv("MONETISE_URL", "https://monetise.danisc4rp4.com").rstrip("/")
PROMPT_FILE = REPO_ROOT / "ai" / "prompts" / "autonomous-improver.md"

ALLOWED_PREFIXES = (
    "services/monetise/app/",
    "services/monetise/tests/",
    "apps/monitoring/grafana-dashboard-monetise.yaml",
)
FORBIDDEN_PATTERNS = (
    "MAX_STOCK_ORDER_EUR",
    "MAX_KRAKEN_ORDER_EUR",
    "ADMIN_TOKEN",
    "KRAKEN_CREDS",
    "T212_API",
    "WISE_API",
    "sops",
    ".env",
    "kubectl apply",
)

CONTEXT_FILES = [
    "services/monetise/app/quant_core.py",
    "services/monetise/tests/test_quant_core.py",
    "apps/monitoring/grafana-dashboard-monetise.yaml",
]


def _run(cmd: List[str], cwd: pathlib.Path = REPO_ROOT, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), text=True, capture_output=True, check=check)


def _http_get_text(url: str, timeout: float = 15.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "danisc4rp4-gemma-agent/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _http_post_json(url: str, payload: Dict[str, Any], timeout: float = 240.0) -> Dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "danisc4rp4-gemma-agent/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_open_gemma_prs() -> List[Dict[str, Any]]:
    res = _run(["gh", "pr", "list", "--state", "open", "--json", "number,headRefName,title,url"])
    prs = json.loads(res.stdout or "[]")
    return [p for p in prs if str(p.get("headRefName", "")).startswith("gemma/")]


def collect_live_telemetry() -> Dict[str, Any]:
    """Read-only snapshot of Monetise live earnings, accounts, open lots, warnings, and Prometheus metrics."""
    telemetry: Dict[str, Any] = {"collected_at_utc": dt.datetime.now(dt.timezone.utc).isoformat()}
    try:
        health = json.loads(_http_get_text(f"{MONETISE_URL}/api/monetise/health"))
        telemetry["health"] = health
    except Exception as exc:
        telemetry["health_error"] = str(exc)[:160]

    try:
        state = json.loads(_http_get_text(f"{MONETISE_URL}/api/monetise/state"))
        earn = state.get("earnings") or {}
        telemetry["earnings_summary"] = {
            "real_net_gain_eur": earn.get("real_net_gain_eur"),
            "total_completed_cycles": earn.get("total_completed_cycles"),
            "sections": [
                {
                    "id": s.get("id"),
                    "label": s.get("label"),
                    "gain_eur": s.get("gain_eur"),
                    "cycles": s.get("cycles"),
                    "open_count": s.get("open_count"),
                }
                for s in (earn.get("sections") or [])
            ],
        }
        sections_live: Dict[str, Any] = {}
        for key, label in (
            ("guided_plan", "wise_fx"),
            ("stock_plan", "eu_stocks"),
            ("commodities_plan", "commodities"),
            ("etfs_plan", "etfs"),
            ("us_stocks_plan", "us_stocks"),
            ("btc_plan", "kraken_crypto"),
        ):
            p = state.get(key) or {}
            sections_live[label] = {
                "headline": p.get("headline"),
                "max_slots": p.get("max_slots"),
                "open_slots": [
                    {
                        "symbol": sl.get("symbol"),
                        "start_eur": sl.get("start_eur"),
                        "current_value_eur": sl.get("current_value_eur"),
                        "pnl_pct": sl.get("pnl_pct"),
                        "progress_pct": sl.get("progress_pct"),
                        "trailing_armed": sl.get("trailing_armed"),
                    }
                    for sl in (p.get("slots") or [])
                ],
                "cash_warning": p.get("cash_warning", ""),
                "last_order_error": p.get("last_order_error", ""),
            }
        telemetry["accounts_live"] = sections_live
    except Exception as exc:
        telemetry["state_error"] = str(exc)[:160]

    try:
        metrics_txt = _http_get_text(f"{MONETISE_URL}/metrics")
        key_lines = [
            ln for ln in metrics_txt.splitlines()
            if ln and not ln.startswith("#") and ln.startswith("monetise_")
        ]
        telemetry["prometheus_metrics_sample"] = key_lines[:35]
    except Exception as exc:
        telemetry["metrics_error"] = str(exc)[:160]

    try:
        telemetry["recent_commits"] = _run(["git", "log", "-n", "8", "--oneline"]).stdout.strip().splitlines()
    except Exception:
        telemetry["recent_commits"] = []

    try:
        pr_hist = _run(["gh", "pr", "list", "--state", "all", "--limit", "8", "--json", "number,title,state,headRefName"])
        telemetry["recent_prs"] = json.loads(pr_hist.stdout or "[]")
    except Exception:
        telemetry["recent_prs"] = []

    return telemetry


def _extract_json_block(raw: str) -> Dict[str, Any]:
    raw = raw.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, flags=re.DOTALL)
    candidate = m.group(1) if m else raw
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("Nessun oggetto JSON trovato nella risposta di Gemma.")
    return json.loads(candidate[start : end + 1])


def _pick_cycle_focus(recent_prs: List[Dict[str, Any]]) -> Dict[str, str]:
    """Rotate focus across monitoring, profits, and tests so Gemma explores diverse improvements."""
    focuses = [
        {
            "category": "monitoring",
            "instruction": (
                "FOCUS OBBLIGATORIO DI QUESTO CICLO: `monitoring`.\n"
                "Proponi un miglioramento utile e concreto in `apps/monitoring/grafana-dashboard-monetise.yaml` "
                "(oppure aggiungi una nuova metrica Prometheus pulita in `services/monetise/app/main.py` se utile). "
                "Esempi: aggiungere un pannello chiaro per i cash warning / liquidità residua, oppure migliorare descrizioni/soglie di un pannello esistente."
            ),
        },
        {
            "category": "profits",
            "instruction": (
                "FOCUS OBBLIGATORIO DI QUESTO CICLO: `profits`.\n"
                "Proponi un miglioramento concreto e sicuro alla logica quantitativa in `services/monetise/app/quant_core.py` "
                "(es. gestione edge case su `compute_entry_score`, `is_rebound_ready`, `can_open_additional_lot` o `evaluate_trailing_take_profit`) "
                "E aggiungi il relativo test con `action: 'append'` in `services/monetise/tests/test_quant_core.py`."
            ),
        },
        {
            "category": "tests",
            "instruction": (
                "FOCUS OBBLIGATORIO DI QUESTO CICLO: `tests`.\n"
                "Aggiungi un nuovo unit test in `services/monetise/tests/test_quant_core.py` usando `action: 'append'` "
                "(così non rischi errori di search/replace) per una funzione NON ancora coperta o un nuovo edge case "
                "(es. `compute_target_sell_price`, `compute_progress_pct`, `compute_rolling_drawdown_bar`, `empirical_hit_stats`, `percentile_rank`)."
            ),
        },
    ]
    merged_or_closed = len(recent_prs)
    return focuses[merged_or_closed % len(focuses)]


def ask_gemma_for_improvement(telemetry: Dict[str, Any], retry_feedback: str = "") -> Dict[str, Any]:
    system_prompt = PROMPT_FILE.read_text(encoding="utf-8")
    focus = _pick_cycle_focus(telemetry.get("recent_prs") or [])
    files_blob = []
    for rel in CONTEXT_FILES:
        fpath = REPO_ROOT / rel
        if fpath.exists():
            content = fpath.read_text(encoding="utf-8")
            files_blob.append(f"=== FILE: {rel} ===\n{content[:12000]}")

    past_titles = [str(p.get("title", "")) for p in (telemetry.get("recent_prs") or [])]
    user_msg = (
        f"{focus['instruction']}\n\n"
        f"PR GIÀ FATTE (VIETATO RIPETERE TITOLI O TEST SIMILI): {json.dumps(past_titles, ensure_ascii=False)}\n\n"
        "Telemetria live attuale di Monetise (Wise, Trading 212, Kraken Pro, Prometheus):\n"
        f"```json\n{json.dumps(telemetry, indent=2, ensure_ascii=False)}\n```\n\n"
        "File nel repository:\n\n"
        + "\n\n".join(files_blob)
        + "\n\nNota sugli edit: puoi usare `action: 'replace'` (con `search` identico al file), `action: 'append'` (per aggiungere codice in fondo al file, con `content`), oppure `action: 'create'`."
        + (f"\n\n⚠️ CORREZIONE RICHIESTA DAL TENTATIVO PRECEDENTE:\n{retry_feedback}" if retry_feedback else "")
        + "\n\nRestituisci SOLO il JSON richiesto."
    )

    resp = _http_post_json(
        f"{OLLAMA_URL}/api/chat",
        {
            "model": MODEL_NAME,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.45, "num_ctx": 16384},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_msg},
            ],
        },
    )
    content = (resp.get("message") or {}).get("content", "")
    return _extract_json_block(content)


def validate_edits(edits: List[Dict[str, Any]]) -> None:
    if not edits:
        raise ValueError("Gemma non ha proposto alcuna modifica (edits vuoto).")
    for e in edits:
        rel = str(e.get("path", "")).lstrip("/")
        if not any(rel.startswith(pref) for pref in ALLOWED_PREFIXES):
            raise ValueError(f"Path non consentito dai guardrail di sicurezza: {rel}")
        if ".." in rel:
            raise ValueError(f"Path traversal non consentito: {rel}")
        body = str(e.get("replace", "")) + "\n" + str(e.get("content", ""))
        for pat in FORBIDDEN_PATTERNS:
            if pat in body:
                raise ValueError(f"Pattern protetto rilevato nella modifica ({pat}): bloccato per sicurezza.")


def apply_edits(edits: List[Dict[str, Any]]) -> List[str]:
    touched: List[str] = []
    for e in edits:
        rel = str(e["path"]).lstrip("/")
        fpath = REPO_ROOT / rel
        action = e.get("action", "replace")
        if action == "create":
            content = str(e.get("content") or e.get("replace") or "")
            if not content.strip():
                raise ValueError(f"Contenuto vuoto per create su {rel}")
            fpath.parent.mkdir(parents=True, exist_ok=True)
            fpath.write_text(content, encoding="utf-8")
            touched.append(rel)
        elif action == "append":
            if not fpath.exists():
                raise ValueError(f"File inesistente per append: {rel}")
            addition = str(e.get("content") or e.get("replace") or "")
            if not addition.strip():
                raise ValueError(f"Contenuto vuoto per append su {rel}")
            original = fpath.read_text(encoding="utf-8")
            sep = "\n\n" if not original.endswith("\n\n") else ""
            fpath.write_text(original + sep + addition.strip() + "\n", encoding="utf-8")
            touched.append(rel)
        elif action == "replace":
            if not fpath.exists():
                raise ValueError(f"File inesistente per replace: {rel}")
            original = fpath.read_text(encoding="utf-8")
            search = str(e.get("search", ""))
            replace = str(e.get("replace", ""))
            if not search or search not in original:
                raise ValueError(f"Blocco 'search' non trovato esattamente in {rel}")
            updated = original.replace(search, replace, 1)
            fpath.write_text(updated, encoding="utf-8")
            touched.append(rel)
        else:
            raise ValueError(f"Azione non supportata: {action}")
    return sorted(set(touched))


def run_verification_suite() -> str:
    """Compile all monetise python modules and execute all unit test functions."""
    logs: List[str] = []
    app_files = sorted(str(p) for p in (REPO_ROOT / "services" / "monetise" / "app").glob("*.py"))
    res_compile = _run([sys.executable, "-m", "py_compile", *app_files], check=False)
    if res_compile.returncode != 0:
        raise RuntimeError(f"py_compile fallito:\n{res_compile.stderr}")
    logs.append(f"py_compile OK ({len(app_files)} file)")

    test_runner = (
        "import importlib, pathlib, sys; "
        "sys.path.insert(0, 'services/monetise'); "
        "total = 0\n"
        "for p in sorted(pathlib.Path('services/monetise/tests').glob('test_*.py')):\n"
        "    mod = importlib.import_module('tests.' + p.stem)\n"
        "    for name in sorted(dir(mod)):\n"
        "        if name.startswith('test_') and callable(getattr(mod, name)):\n"
        "            getattr(mod, name)()\n"
        "            total += 1\n"
        "print(f'PASS {total}/{total} unit tests')\n"
    )
    res_tests = _run([sys.executable, "-c", test_runner], check=False)
    if res_tests.returncode != 0:
        raise RuntimeError(f"Unit test falliti:\n{res_tests.stdout}\n{res_tests.stderr}")
    logs.append(res_tests.stdout.strip())
    return " · ".join(logs)


def run_single_cycle(dry_run: bool = False) -> int:
    print(f"[{dt.datetime.now().strftime('%H:%M:%S')}] 🔍 Controllo PR aperte di Gemma su GitHub...")
    open_prs = get_open_gemma_prs()
    if open_prs:
        pr = open_prs[0]
        print(f"⏸️  PR #{pr['number']} già aperta ({pr['headRefName']}): {pr['title']}")
        print(f"    URL: {pr['url']}")
        print("    In attesa del merge: non calcolo nulla.")
        return 0

    if not dry_run:
        status = _run(["git", "status", "--porcelain"]).stdout.strip()
        if status:
            print("⚠️  Working tree locale non pulito: salto questo ciclo per non toccare modifiche locali.")
            return 1
        # Sincronizza sempre main PRIMA di leggere i file locali, così Gemma vede le PR appena mergiate!
        _run(["git", "checkout", "main"])
        _run(["git", "pull", "--ff-only", "origin", "main"])

    print("📡 Raccolta telemetria live (Monetise, Wise, Trading 212, Kraken Pro, Prometheus)...")
    telemetry = collect_live_telemetry()

    print(f"🧠 Analisi con Google Gemma ({MODEL_NAME}) su {OLLAMA_URL}...")
    proposal: Optional[Dict[str, Any]] = None
    retry_feedback = ""
    past_titles_lower = [str(p.get("title", "")).lower() for p in (telemetry.get("recent_prs") or [])]

    for attempt in (1, 2):
        try:
            proposal = ask_gemma_for_improvement(telemetry, retry_feedback=retry_feedback)
        except urllib.error.URLError as exc:
            print(f"✗ Ollama/Gemma non raggiungibile su {OLLAMA_URL} (esegui prima `make ai-setup`): {exc}")
            return 1

        title = str(proposal.get("title") or "Miglioramento proposto da Gemma").strip()[:72]
        category = str(proposal.get("category") or "tests").strip().lower()
        raw_slug = str(proposal.get("branch_slug") or "improvement").lower()
        slug = re.sub(r"[^a-z0-9-]+", "-", raw_slug).strip("-")[:32] or "improvement"
        pr_desc = str(proposal.get("pr_description") or "").strip()
        edits = list(proposal.get("edits") or [])

        print(f"💡 Proposta Gemma (tentativo {attempt}) [{category}]: {title}")
        if any(title.lower() in pt for pt in past_titles_lower):
            retry_feedback = f"Il titolo '{title}' è già stato usato in una PR precedente! Proponi un miglioramento COMPLETAMENTE DIVERSO."
            print(f"↻ {retry_feedback}")
            continue
        try:
            validate_edits(edits)
        except Exception as exc:
            retry_feedback = str(exc)
            print(f"↻ Guardrail/validazione fallita, riprovo: {exc}")
            continue

        if dry_run:
            print("\n--- DRY RUN: Descrizione PR ---")
            print(pr_desc)
            print("\n--- DRY RUN: File proposti ---")
            for e in edits:
                print(f"  • {e.get('action', 'replace')} -> {e.get('path')}")
            return 0

        branch_name = f"gemma/{dt.datetime.now().strftime('%Y%m%d-%H%M')}-{slug}"
        orig_branch = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
        try:
            _run(["git", "checkout", "-b", branch_name])

            touched = apply_edits(edits)
            print(f"✏️  Modificati {len(touched)} file: {', '.join(touched)}")

            test_summary = run_verification_suite()
            print(f"✅ Verifica superata: {test_summary}")

            commit_msg = f"feat(gemma-{category}): {title}"
            _run(["git", "add", *touched])
            _run(["git", "commit", "-m", commit_msg])
            _run(["git", "push", "-u", "origin", branch_name])

            pr_body = (
                f"{pr_desc}\n\n"
                f"---\n"
                f"### 🤖 Verifica automatica pre-PR\n"
                f"- **Modello:** `{MODEL_NAME}` (Google Gemma locale)\n"
                f"- **Categoria:** `{category}`\n"
                f"- **File modificati:** {', '.join(f'`{t}`' for t in touched)}\n"
                f"- **Test & compilazione:** `{test_summary}`\n"
                f"- **Guardrail:** nessun segreto o limite di spesa modificato.\n"
            )
            pr_res = _run([
                "gh", "pr", "create",
                "--base", "main",
                "--head", branch_name,
                "--title", f"[Gemma AI · {category}] {title}",
                "--body", pr_body,
            ])
            print(f"🚀 Pull Request creata con successo: {pr_res.stdout.strip()}")
            _run(["git", "checkout", "main"])
            return 0
        except Exception as exc:
            retry_feedback = f"Errore durante applicazione/test: {exc}. Usa `action: 'append'` o un `search` copiato letteralmente dal file."
            print(f"✗ Tentativo {attempt} annullato (rollback pulito): {exc}")
            _run(["git", "reset", "--hard"], check=False)
            _run(["git", "clean", "-fd"], check=False)
            _run(["git", "checkout", orig_branch or "main"], check=False)
            _run(["git", "branch", "-D", branch_name], check=False)
    print("✗ Nessuna PR creata dopo 2 tentativi.")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Gemma Autonomous PR Loop for danisc4rp4")
    parser.add_argument("--dry-run", action="store_true", help="Analizza e stampa la proposta senza creare branch/PR")
    parser.add_argument("--watch", action="store_true", help="Rimane in ascolto e parte appena la PR aperta viene mergiata")
    parser.add_argument("--interval-min", type=int, default=30, help="Intervallo controllo in minuti in modalità --watch")
    args = parser.parse_args()

    if not args.watch:
        return run_single_cycle(dry_run=args.dry_run)

    print(f"👀 Gemma Watcher attivo (controllo ogni {args.interval_min} minuti · Ctrl+C per fermare)...")
    while True:
        try:
            run_single_cycle(dry_run=args.dry_run)
        except KeyboardInterrupt:
            print("\n👋 Gemma Watcher fermato.")
            return 0
        except Exception as exc:
            print(f"⚠️ Errore nel ciclo watcher: {exc}")
        time.sleep(max(1, args.interval_min) * 60)


if __name__ == "__main__":
    raise SystemExit(main())
