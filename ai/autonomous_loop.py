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
import secrets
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
LOKI_PUSH_URL = os.getenv("LOKI_PUSH_URL", "http://127.0.0.1:8080/loki/api/v1/push")
TEMPO_OTLP_URL = os.getenv("TEMPO_OTLP_URL", "http://127.0.0.1:8080/v1/traces")
PROMPT_FILE = REPO_ROOT / "ai" / "prompts" / "autonomous-improver.md"
BACKLOG_FILE = REPO_ROOT / "ai" / "backlog.md"

ALLOWED_PREFIXES = (
    "services/monetise/",
    "services/portfolio-api/",
    "services/portfolio-web/src/",
    "services/coder-ai/",
    "apps/base/",
    "apps/monitoring/",
    "ai/README.md",
    "ai/backlog.md",
    "ai/prompts/",
    "README.md",
)
FORBIDDEN_PATH_SUBSTRINGS = (
    ".sops.",
    "secret",
    ".env",
    "terraform/",
    ".github/",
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


def _run(cmd: List[str], cwd: pathlib.Path = REPO_ROOT, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), text=True, capture_output=True, check=check)


def _http_get_text(url: str, timeout: float = 15.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "danisc4rp4-gemma-agent/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _http_post_json(url: str, payload: Dict[str, Any], timeout: float = 240.0, headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    hdrs = {"Content-Type": "application/json", "User-Agent": "danisc4rp4-gemma-agent/1.0"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace").strip()
        return json.loads(raw) if raw else {}


def log_event(message: str, event: str = "info", level: str = "info") -> None:
    """Print to stdout AND push structured log line to Grafana Loki (fail-silent if Loki is unreachable)."""
    print(message, flush=True)
    try:
        ts_ns = str(time.time_ns())
        payload = {
            "streams": [
                {
                    "stream": {
                        "app": "gemma-agent",
                        "namespace": "danisc4rp4-apps",
                        "model": MODEL_NAME,
                        "level": level,
                        "event": event,
                    },
                    "values": [[ts_ns, message]],
                }
            ]
        }
        _http_post_json(LOKI_PUSH_URL, payload, timeout=2.5, headers={"Host": "loki.localhost"})
    except Exception:
        pass


def push_tempo_trace(cycle_name: str, start_ns: int, end_ns: int, spans: List[Dict[str, Any]], outcome: str) -> None:
    """Push an OTLP/JSON trace of the Gemma autonomous cycle directly to Grafana Tempo."""
    try:
        trace_id = secrets.token_hex(16)
        root_span_id = secrets.token_hex(8)
        otlp_spans = [
            {
                "traceId": trace_id,
                "spanId": root_span_id,
                "name": cycle_name,
                "kind": 1,
                "startTimeUnixNano": str(start_ns),
                "endTimeUnixNano": str(end_ns),
                "attributes": [
                    {"key": "ai.model", "value": {"stringValue": MODEL_NAME}},
                    {"key": "cycle.outcome", "value": {"stringValue": outcome}},
                ],
            }
        ]
        for sp in spans:
            otlp_spans.append({
                "traceId": trace_id,
                "spanId": secrets.token_hex(8),
                "parentSpanId": root_span_id,
                "name": sp["name"],
                "kind": 1,
                "startTimeUnixNano": str(sp["start_ns"]),
                "endTimeUnixNano": str(sp["end_ns"]),
                "attributes": [
                    {"key": k, "value": {"stringValue": str(v)}}
                    for k, v in (sp.get("attrs") or {}).items()
                ],
            })
        payload = {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            {"key": "service.name", "value": {"stringValue": "gemma-agent"}},
                            {"key": "service.namespace", "value": {"stringValue": "danisc4rp4-apps"}},
                        ]
                    },
                    "scopeSpans": [{"scope": {"name": "danisc4rp4.gemma"}, "spans": otlp_spans}],
                }
            ]
        }
        _http_post_json(TEMPO_OTLP_URL, payload, timeout=3.0, headers={"Host": "tempo.localhost"})
    except Exception:
        pass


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
        pr_hist = _run(["gh", "pr", "list", "--state", "all", "--limit", "30", "--json", "number,title,state,headRefName"])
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


def _get_next_backlog_task() -> Optional[Dict[str, Any]]:
    """Read the first unchecked `- [ ]` task from ai/backlog.md if available."""
    if not BACKLOG_FILE.exists():
        return None
    for line in BACKLOG_FILE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("- [ ] "):
            task_text = stripped[6:].strip()
            cat_m = re.match(r"`?\[([a-z0-9-]+)\]`?\s*(.*)", task_text)
            category = cat_m.group(1) if cat_m else "monetise-engine"
            desc = cat_m.group(2) if cat_m else task_text
            # Infer relevant files mentioned in the task text
            mentioned = re.findall(r"`([A-Za-z0-9_./-]+\.[A-Za-z0-9]+)`", task_text)
            files = ["ai/backlog.md"] + [f for f in mentioned if (REPO_ROOT / f).exists()]
            if len(files) == 1:
                files.extend(["services/monetise/app/quant_core.py", "services/monetise/tests/test_quant_core.py"])
            return {
                "category": category,
                "raw_line": stripped,
                "files": list(dict.fromkeys(files)),
                "instruction": (
                    f"TASK PRIORITARIO DAL BACKLOG (`ai/backlog.md`) — CATEGORIA `{category}`:\n"
                    f"Implementa esattamente questo task:\n> {desc}\n\n"
                    f"IMPORTANTE: includi negli `edits` anche la spunta in `ai/backlog.md` sostituendo:\n"
                    f"  search: `{stripped}`\n"
                    f"  replace: `{stripped.replace('- [ ] ', '- [x] ', 1)}`"
                ),
            }
    return None


def _pick_cycle_focus(recent_prs: List[Dict[str, Any]], offset: int = 0) -> Dict[str, Any]:
    """Use next open task from ai/backlog.md first; otherwise rotate across 6 system areas using real PR number."""
    if offset == 0:
        backlog_task = _get_next_backlog_task()
        if backlog_task:
            return backlog_task

    focuses = [
        {
            "category": "profits",
            "files": [
                "services/monetise/app/quant_core.py",
                "services/monetise/tests/test_quant_core.py",
            ],
            "instruction": (
                "FOCUS OBBLIGATORIO DI QUESTO CICLO: `profits`.\n"
                "Migliora la logica quantitativa condivisa in `services/monetise/app/quant_core.py` "
                "(es. edge case su `compute_entry_score`, `is_rebound_ready`, `can_open_additional_lot` o `evaluate_trailing_take_profit`) "
                "e aggiungi il relativo test con `action: 'append'` in `services/monetise/tests/test_quant_core.py`."
            ),
        },
        {
            "category": "monitoring",
            "files": [
                "apps/monitoring/grafana-dashboard-monetise.yaml",
                "apps/monitoring/grafana-dashboard-ai-logs.yaml",
            ],
            "instruction": (
                "FOCUS OBBLIGATORIO DI QUESTO CICLO: `monitoring`.\n"
                "Migliora una dashboard Grafana in `apps/monitoring/grafana-dashboard-monetise.yaml` o `apps/monitoring/grafana-dashboard-ai-logs.yaml` "
                "(es. soglie più chiare, descrizioni, o un nuovo pannello utile su metriche/log esistenti)."
            ),
        },
        {
            "category": "monetise-engine",
            "files": [
                "services/monetise/app/main.py",
                "services/monetise/app/bitcoin.py",
            ],
            "instruction": (
                "FOCUS OBBLIGATORIO DI QUESTO CICLO: `monetise-engine`.\n"
                "Migliora resilienza, osservabilità (/metrics, /health, logging) o pulizia del codice in `services/monetise/app/main.py` o `services/monetise/app/bitcoin.py`."
            ),
        },
        {
            "category": "tests",
            "files": [
                "services/monetise/app/quant_core.py",
                "services/monetise/tests/test_quant_core.py",
            ],
            "instruction": (
                "FOCUS OBBLIGATORIO DI QUESTO CICLO: `tests`.\n"
                "Aggiungi un nuovo unit test in `services/monetise/tests/test_quant_core.py` usando `action: 'append'` "
                "per una funzione NON ancora coperta (evita `empirical_hit_stats`, già testata più volte)."
            ),
        },
        {
            "category": "devops-ai",
            "files": [
                "services/coder-ai/app/main.py",
                "services/coder-ai/app/static/index.html",
                "ai/README.md",
            ],
            "instruction": (
                "FOCUS OBBLIGATORIO DI QUESTO CICLO: `devops-ai`.\n"
                "Migliora `services/coder-ai/app/main.py`, la UI `services/coder-ai/app/static/index.html` oppure `ai/README.md`."
            ),
        },
        {
            "category": "portfolio",
            "files": [
                "services/portfolio-api/app/main.py",
                "README.md",
            ],
            "instruction": (
                "FOCUS OBBLIGATORIO DI QUESTO CICLO: `portfolio`.\n"
                "Migliora `services/portfolio-api/app/main.py` (es. header cache, gestione errori, health/metrics) oppure aggiorna `README.md` "
                "(RICORDA: mai inserire nomi di aziende, città o date personali del CV!)."
            ),
        },
    ]
    last_pr_num = max((int(p.get("number") or 0) for p in recent_prs), default=0)
    return focuses[(last_pr_num + offset) % len(focuses)]


def ask_gemma_for_improvement(telemetry: Dict[str, Any], retry_feedback: str = "", attempt_offset: int = 0) -> Dict[str, Any]:
    system_prompt = PROMPT_FILE.read_text(encoding="utf-8")
    focus = _pick_cycle_focus(telemetry.get("recent_prs") or [], offset=attempt_offset)
    files_blob = []
    for rel in focus["files"]:
        fpath = REPO_ROOT / rel
        if fpath.exists():
            content = fpath.read_text(encoding="utf-8")
            files_blob.append(f"=== FILE: {rel} ===\n{content[:11000]}")

    past_titles = [str(p.get("title", "")) for p in (telemetry.get("recent_prs") or [])[:25]]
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
        if ".." in rel or any(sub in rel.lower() for sub in FORBIDDEN_PATH_SUBSTRINGS):
            raise ValueError(f"Path protetto bloccato per sicurezza: {rel}")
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
    """Compile all Python services, validate Grafana dashboard JSONs, and execute all unit tests."""
    logs: List[str] = []
    py_files: List[str] = []
    for svc in ("monetise", "coder-ai", "portfolio-api"):
        app_dir = REPO_ROOT / "services" / svc / "app"
        if app_dir.exists():
            py_files.extend(sorted(str(p) for p in app_dir.glob("*.py")))
    res_compile = _run([sys.executable, "-m", "py_compile", *py_files], check=False)
    if res_compile.returncode != 0:
        raise RuntimeError(f"py_compile fallito:\n{res_compile.stderr}")
    logs.append(f"py_compile OK ({len(py_files)} file)")

    # Validate JSON embedded in Grafana dashboard manifests
    dash_count = 0
    for dash in sorted((REPO_ROOT / "apps" / "monitoring").glob("grafana-dashboard*.yaml")):
        raw = dash.read_text(encoding="utf-8")
        m = re.search(r"\.json:\s*\|\s*\n(.*)", raw, flags=re.DOTALL)
        if m:
            json.loads(m.group(1))
            dash_count += 1
    logs.append(f"Grafana JSON OK ({dash_count})")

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
    cycle_start_ns = time.time_ns()
    spans: List[Dict[str, Any]] = []

    t0 = time.time_ns()
    log_event(f"[{dt.datetime.now().strftime('%H:%M:%S')}] 🔍 Controllo PR aperte di Gemma su GitHub...", event="check_pr")
    open_prs = get_open_gemma_prs()
    spans.append({"name": "check_open_pr", "start_ns": t0, "end_ns": time.time_ns(), "attrs": {"open_count": len(open_prs)}})
    if open_prs:
        pr = open_prs[0]
        log_event(f"⏸️  PR #{pr['number']} già aperta ({pr['headRefName']}): {pr['title']} — {pr['url']} (in attesa del merge)", event="pr_open_skip")
        push_tempo_trace("gemma.cycle", cycle_start_ns, time.time_ns(), spans, outcome="skipped_pr_open")
        return 0

    if not dry_run:
        status = _run(["git", "status", "--porcelain"]).stdout.strip()
        if status:
            log_event("⚠️  Working tree locale non pulito: salto questo ciclo per non toccare modifiche locali.", event="dirty_tree", level="warn")
            push_tempo_trace("gemma.cycle", cycle_start_ns, time.time_ns(), spans, outcome="skipped_dirty_tree")
            return 1
        # Sincronizza sempre main PRIMA di leggere i file locali, così Gemma vede le PR appena mergiate!
        _run(["git", "checkout", "main"])
        _run(["git", "pull", "--ff-only", "origin", "main"])

    t_tel = time.time_ns()
    log_event("📡 Raccolta telemetria live (Monetise, Wise, Trading 212, Kraken Pro, Prometheus)...", event="collect_telemetry")
    telemetry = collect_live_telemetry()
    spans.append({"name": "collect_telemetry", "start_ns": t_tel, "end_ns": time.time_ns(), "attrs": {"recent_prs": len(telemetry.get("recent_prs") or [])}})

    log_event(f"🧠 Analisi con Google Gemma ({MODEL_NAME}) su {OLLAMA_URL}...", event="gemma_thinking")
    proposal: Optional[Dict[str, Any]] = None
    retry_feedback = ""
    past_titles_lower = [str(p.get("title", "")).lower() for p in (telemetry.get("recent_prs") or [])]

    for attempt in (1, 2):
        t_inf = time.time_ns()
        try:
            proposal = ask_gemma_for_improvement(telemetry, retry_feedback=retry_feedback, attempt_offset=attempt - 1)
        except urllib.error.URLError as exc:
            log_event(f"✗ Ollama/Gemma non raggiungibile su {OLLAMA_URL}: {exc}", event="ollama_error", level="error")
            push_tempo_trace("gemma.cycle", cycle_start_ns, time.time_ns(), spans, outcome="ollama_error")
            return 1
        spans.append({"name": f"gemma_inference_attempt_{attempt}", "start_ns": t_inf, "end_ns": time.time_ns(), "attrs": {"attempt": attempt}})

        title = str(proposal.get("title") or "Miglioramento proposto da Gemma").strip()[:72]
        category = str(proposal.get("category") or "tests").strip().lower()
        raw_slug = str(proposal.get("branch_slug") or "improvement").lower()
        slug = re.sub(r"[^a-z0-9-]+", "-", raw_slug).strip("-")[:32] or "improvement"
        pr_desc = str(proposal.get("pr_description") or "").strip()
        edits = list(proposal.get("edits") or [])

        log_event(f"💡 Proposta Gemma (tentativo {attempt}) [{category}]: {title}", event="proposal")
        if any(title.lower() in pt for pt in past_titles_lower):
            retry_feedback = f"Il titolo '{title}' è già stato usato in una PR precedente! Proponi un miglioramento COMPLETAMENTE DIVERSO."
            log_event(f"↻ {retry_feedback}", event="duplicate_retry", level="warn")
            continue
        try:
            validate_edits(edits)
        except Exception as exc:
            retry_feedback = str(exc)
            log_event(f"↻ Guardrail/validazione fallita, riprovo: {exc}", event="guardrail_retry", level="warn")
            continue

        if dry_run:
            print("\n--- DRY RUN: Descrizione PR ---")
            print(pr_desc)
            print("\n--- DRY RUN: File proposti ---")
            for e in edits:
                print(f"  • {e.get('action', 'replace')} -> {e.get('path')}")
            push_tempo_trace("gemma.cycle", cycle_start_ns, time.time_ns(), spans, outcome="dry_run_ok")
            return 0

        branch_name = f"gemma/{dt.datetime.now().strftime('%Y%m%d-%H%M')}-{slug}"
        orig_branch = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
        t_apply = time.time_ns()
        try:
            _run(["git", "checkout", "-b", branch_name])

            touched = apply_edits(edits)
            log_event(f"✏️  Modificati {len(touched)} file: {', '.join(touched)}", event="edits_applied")

            test_summary = run_verification_suite()
            log_event(f"✅ Verifica superata: {test_summary}", event="tests_passed")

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
            pr_url = pr_res.stdout.strip()
            log_event(f"🚀 Pull Request creata con successo: {pr_url}", event="pr_created")
            spans.append({"name": "apply_verify_and_pr", "start_ns": t_apply, "end_ns": time.time_ns(), "attrs": {"pr_url": pr_url, "category": category}})
            push_tempo_trace("gemma.cycle", cycle_start_ns, time.time_ns(), spans, outcome="pr_created")
            _run(["git", "checkout", "main"])
            return 0
        except Exception as exc:
            retry_feedback = f"Errore durante applicazione/test: {exc}. Usa `action: 'append'` o un `search` copiato letteralmente dal file."
            log_event(f"✗ Tentativo {attempt} annullato (rollback pulito): {exc}", event="rollback", level="warn")
            _run(["git", "reset", "--hard"], check=False)
            _run(["git", "clean", "-fd"], check=False)
            _run(["git", "checkout", orig_branch or "main"], check=False)
            _run(["git", "branch", "-D", branch_name], check=False)
    log_event("✗ Nessuna PR creata dopo 2 tentativi.", event="cycle_failed", level="error")
    push_tempo_trace("gemma.cycle", cycle_start_ns, time.time_ns(), spans, outcome="failed")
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
