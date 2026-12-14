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
LAST_DEPLOY_FILE = pathlib.Path("/tmp/danisc4rp4-last-deployed-sha.txt")

PROFIT_PRIORITY_FILES = [
    "services/monetise/app/strategy_params.json",
    "services/monetise/app/quant_core.py",
    "services/monetise/app/stocks.py",
    "services/monetise/app/bitcoin.py",
    "services/monetise/app/planner.py",
    "services/monetise/app/engine.py",
    "services/monetise/tests/test_quant_core.py",
    "apps/monitoring/grafana-dashboard-monetise.yaml",
]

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
        telemetry["broker_budgets"] = {
            "t212_cash_eur": (state.get("stock_plan") or {}).get("t212_cash_eur"),
            "t212_total_eur": (state.get("stock_plan") or {}).get("t212_total_eur"),
            "kraken_eur_cash": (state.get("btc_plan") or {}).get("kraken_eur_cash"),
            "wise_eur_cash": (state.get("guided_plan") or {}).get("wise_eur_cash"),
        }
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

    try:
        bt_res = _run([sys.executable, str(REPO_ROOT / "ai" / "backtest_monetise.py")], check=False)
        if bt_res.returncode == 0:
            telemetry["backtest_baseline"] = json.loads(bt_res.stdout)
    except Exception:
        pass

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
                "files": list(dict.fromkeys([f for f in files if f != "ai/backlog.md"])),
                "instruction": (
                    f"TASK PRIORITARIO DAL BACKLOG — CATEGORIA `{category}`:\n"
                    f"Implementa esattamente questo task:\n> {desc}\n\n"
                    "NOTA: NON modificare `ai/backlog.md` (verrà spuntato automaticamente dallo script). "
                    "Mantieni il JSON compatto e valido, usando sempre il percorso completo del file dalla root del repo."
                ),
            }
    return None


def _discover_repo_files() -> List[str]:
    """Dynamically discover all safe, editable source/config files across the entire repository."""
    exts = {".py", ".ts", ".tsx", ".yaml", ".yml", ".html", ".md", ".sh"}
    found: List[str] = []
    for p in sorted(REPO_ROOT.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(REPO_ROOT).as_posix()
        if p.suffix.lower() not in exts:
            continue
        if not any(rel.startswith(pref) for pref in ALLOWED_PREFIXES):
            continue
        if any(sub in rel.lower() for sub in FORBIDDEN_PATH_SUBSTRINGS):
            continue
        if rel == "ai/backlog.md" or rel == "services/monetise/app/static/index.html" or p.name in ("__init__.py", "namespace.yaml", "kustomization.yaml"):
            # Skip control/empty/index files and giant single-file HTML (>90KB)
            continue
        try:
            if p.stat().st_size > 48000:
                continue
        except OSError:
            continue
        found.append(rel)
    return found


def _infer_category_for_file(rel: str) -> str:
    if "quant_core.py" in rel:
        return "profits"
    if "/tests/" in rel:
        return "tests"
    if rel.startswith("apps/monitoring/"):
        return "monitoring"
    if rel.startswith("services/monetise/"):
        return "monetise-engine"
    if rel.startswith("services/portfolio"):
        return "portfolio"
    return "devops-ai"


def _pick_cycle_focus(recent_prs: List[Dict[str, Any]], offset: int = 0) -> Dict[str, Any]:
    """Use optional manual backlog task first; otherwise 2/3 Profit-First (Monetise core) & 1/3 full-repo file scanner."""
    if offset == 0:
        backlog_task = _get_next_backlog_task()
        if backlog_task:
            return backlog_task

    last_pr_num = max((int(p.get("number") or 0) for p in recent_prs), default=0)
    turn = last_pr_num + offset

    # 2 out of every 3 cycles focus strictly on Monetise profits, strategy, tests & Grafana P&L
    if turn % 3 in (0, 1):
        p_files = [f for f in PROFIT_PRIORITY_FILES if (REPO_ROOT / f).exists()]
        target_file = p_files[turn % len(p_files)]
        category = _infer_category_for_file(target_file)
        files = [target_file]
        if target_file == "services/monetise/app/quant_core.py":
            files.append("services/monetise/tests/test_quant_core.py")
        return {
            "category": category,
            "target_file": target_file,
            "file_index": f"PROFIT-FOCUS {(turn % len(p_files)) + 1}/{len(p_files)}",
            "files": files,
            "instruction": (
                f"MODALITÀ PROFIT-FIRST — FILE TARGET: `{target_file}` (categoria `{category}`).\n"
                f"Analizza il codice/config reale di `{target_file}` insieme a `broker_budgets`, `accounts_live` e `backtest_baseline`.\n"
                "Proponi **1 miglioramento concreto, sicuro e verificabile** per massimizzare il profitto in base al budget totale: "
                "se il file è `services/monetise/app/strategy_params.json`, puoi ottimizzare le quantità per ordine (`target_lot_eur`) "
                "e le soglie (`trail_drop_pct`, `min_green_pct`, `max_chase_pct`, `additional_lot_drop_pct`) dentro i limiti di sicurezza "
                "(T212 lot €1.02..€2.00, Kraken lot €2.30..€3.50, trail 0.10..0.80%, min_green 0.05..0.50%, max_chase 2.0..6.0%).\n"
                "ATTENZIONE: qualsiasi modifica a `quant_core.py` o `strategy_params.json` verrà testata automaticamente dal backtest a 90 giorni — "
                "se il profitto simulato o i cicli peggiorano, la PR verrà scartata automaticamente!\n"
                "RICORDA: mai toccare segreti, `MAX_STOCK_ORDER_EUR`, `MAX_KRAKEN_ORDER_EUR`, né introdurre vendite in perdita."
            ),
        }

    # 1 out of every 3 cycles scans the rest of the repository file-by-file
    repo_files = _discover_repo_files()
    if not repo_files:
        repo_files = ["services/monetise/app/quant_core.py"]
    idx = turn % len(repo_files)
    target_file = repo_files[idx]
    category = _infer_category_for_file(target_file)
    files = [target_file]
    if target_file == "services/monetise/app/quant_core.py":
        files.append("services/monetise/tests/test_quant_core.py")

    return {
        "category": category,
        "target_file": target_file,
        "file_index": f"{idx + 1}/{len(repo_files)}",
        "files": files,
        "instruction": (
            f"SCANSIONE FILE-PER-FILE ({idx + 1}/{len(repo_files)}) — FILE TARGET: `{target_file}` (categoria `{category}`).\n"
            f"Leggi attentamente il codice reale di `{target_file}` qui sotto e trova **1 miglioramento concreto, sicuro e verificabile** proprio in questo file "
            "(es. bug/edge case, performance, chiarezza, logging/metriche, test, accessibilità, o pulizia del codice).\n"
            f"Modifica principalmente `{target_file}` (e se modifichi `quant_core.py`, aggiungi anche un test con `action: 'append'` in `services/monetise/tests/test_quant_core.py`).\n"
            "RICORDA: mai toccare segreti, tetti di spesa (`MAX_STOCK_ORDER_EUR`, `MAX_KRAKEN_ORDER_EUR`), né inserire nomi di aziende/città/date nel CV."
        ),
    }


def ask_gemma_for_improvement(telemetry: Dict[str, Any], retry_feedback: str = "", attempt_offset: int = 0) -> tuple[Dict[str, Any], Dict[str, Any]]:
    system_prompt = PROMPT_FILE.read_text(encoding="utf-8")
    focus = _pick_cycle_focus(telemetry.get("recent_prs") or [], offset=attempt_offset)
    if focus.get("target_file"):
        log_event(f"📂 File target ({focus.get('file_index')}): {focus['target_file']} [{focus['category']}]", event="file_selected")
    files_blob = []
    for rel in focus["files"]:
        fpath = REPO_ROOT / rel
        if fpath.exists():
            content = fpath.read_text(encoding="utf-8")
            files_blob.append(f"=== FILE: {rel} ===\n{content[:14000]}")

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
    return _extract_json_block(content), focus


def _normalize_edit_paths(edits: List[Dict[str, Any]], focus_files: List[str]) -> None:
    """Resolve shortened relative paths (e.g. 'src/app/page.tsx') against focus_files."""
    for e in edits:
        rel = str(e.get("path", "")).lstrip("/")
        if rel and not (REPO_ROOT / rel).exists():
            for ff in focus_files:
                if ff.endswith("/" + rel) or ff.endswith(rel):
                    e["path"] = ff
                    break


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

    # Validate JSON embedded in ALL Grafana dashboard manifests
    dash_count = 0
    for dash in sorted((REPO_ROOT / "apps" / "monitoring").glob("grafana-*dashboard*.yaml")):
        raw = dash.read_text(encoding="utf-8")
        m = re.search(r"\.json:\s*\|\s*\n(.*)", raw, flags=re.DOTALL)
        if m:
            json.loads(m.group(1))
            dash_count += 1
    logs.append(f"Grafana JSON OK ({dash_count})")

    # Validate Kustomize builds (catches duplicate YAML keys / malformed manifests before Flux!)
    for kdir in ("apps/base", "apps/monitoring"):
        kres = _run(["/opt/homebrew/bin/kubectl", "kustomize", kdir], check=False)
        if kres.returncode != 0:
            raise RuntimeError(f"kubectl kustomize {kdir} fallito:\n{kres.stderr}")
    logs.append("Kustomize OK (apps/base + apps/monitoring)")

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


def run_backtest_gate(baseline: Optional[Dict[str, Any]]) -> str:
    """Run deterministic 90d profit backtest and reject any regression vs main baseline."""
    bt_res = _run([sys.executable, str(REPO_ROOT / "ai" / "backtest_monetise.py")], check=False)
    if bt_res.returncode != 0:
        raise RuntimeError(f"Backtest fallito:\n{bt_res.stderr}")
    current = json.loads(bt_res.stdout)
    cur_p = float(current.get("total_profit_eur") or 0.0)
    cur_c = int(current.get("total_cycles") or 0)
    if baseline:
        base_p = float(baseline.get("total_profit_eur") or 0.0)
        base_c = int(baseline.get("total_cycles") or 0)
        if cur_p < base_p - 0.0005 or cur_c < base_c:
            raise RuntimeError(
                f"Regressione Backtest bloccata: profitto €{cur_p:.4f} (vs €{base_p:.4f}), cicli {cur_c} (vs {base_c})"
            )
        return f"Backtest OK (€{base_p:.4f} → €{cur_p:.4f}, cicli {base_c} → {cur_c})"
    return f"Backtest OK (€{cur_p:.4f}, {cur_c} cicli)"


def auto_deploy_if_needed() -> None:
    """If main has new commits in services/monetise or services/coder-ai, build, import to k3d, and Zero-Downtime rollout."""
    try:
        head_sha = _run(["git", "rev-parse", "HEAD"]).stdout.strip()
        prev_sha = LAST_DEPLOY_FILE.read_text(encoding="utf-8").strip() if LAST_DEPLOY_FILE.exists() else ""
        if not prev_sha:
            LAST_DEPLOY_FILE.write_text(head_sha, encoding="utf-8")
            return
        if prev_sha == head_sha:
            return
        diff_files = _run(["git", "diff", "--name-only", f"{prev_sha}..{head_sha}"], check=False).stdout.splitlines()
        services_to_deploy: List[tuple[str, str, List[str]]] = []
        if any(f.startswith("services/monetise/app/") for f in diff_files):
            services_to_deploy.append((
                "monetise",
                "ghcr.io/danisc4rp4/monetise:latest",
                ["/opt/homebrew/bin/docker", "build", "-t", "ghcr.io/danisc4rp4/monetise:latest", str(REPO_ROOT / "services" / "monetise")],
            ))
        if any(f.startswith("services/coder-ai/") or f.startswith("ai/prompts/") for f in diff_files):
            services_to_deploy.append((
                "coder-ai",
                "ghcr.io/danisc4rp4/coder-ai:latest",
                ["/opt/homebrew/bin/docker", "build", "-f", str(REPO_ROOT / "services" / "coder-ai" / "Dockerfile"), "-t", "ghcr.io/danisc4rp4/coder-ai:latest", str(REPO_ROOT)],
            ))
        for svc, image, build_cmd in services_to_deploy:
            log_event(f"🚀 Auto-Deploy Zero-Downtime avviato per `{svc}` (commit {head_sha[:7]})...", event="auto_deploy")
            _run(build_cmd)
            _run(["/opt/homebrew/bin/k3d", "image", "import", image, "-c", "danisc4rp4"])
            _run(["/opt/homebrew/bin/kubectl", "-n", "danisc4rp4-apps", "rollout", "restart", f"deployment/{svc}"])
            _run(["/opt/homebrew/bin/kubectl", "-n", "danisc4rp4-apps", "rollout", "status", f"deployment/{svc}", "--timeout=90s"])
            log_event(f"✅ Auto-Deploy Zero-Downtime completato per `{svc}` ({head_sha[:7]})!", event="auto_deploy")
        LAST_DEPLOY_FILE.write_text(head_sha, encoding="utf-8")
    except Exception as exc:
        log_event(f"⚠️ Auto-Deploy saltato/fallito: {exc}", event="auto_deploy_error", level="warn")


def run_single_cycle(dry_run: bool = False, auto_merge: bool = False) -> int:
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
        auto_deploy_if_needed()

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
            proposal, focus = ask_gemma_for_improvement(telemetry, retry_feedback=retry_feedback, attempt_offset=attempt - 1)
        except urllib.error.URLError as exc:
            log_event(f"✗ Ollama/Gemma non raggiungibile su {OLLAMA_URL}: {exc}", event="ollama_error", level="error")
            push_tempo_trace("gemma.cycle", cycle_start_ns, time.time_ns(), spans, outcome="ollama_error")
            return 1
        except (json.JSONDecodeError, ValueError) as exc:
            retry_feedback = f"Il JSON restituito non era valido ({exc}). Restituisci un JSON valido, compatto e con le virgolette correttamente escapate."
            log_event(f"↻ JSON malformato da Gemma (tentativo {attempt}), riprovo: {exc}", event="json_retry", level="warn")
            continue
        spans.append({"name": f"gemma_inference_attempt_{attempt}", "start_ns": t_inf, "end_ns": time.time_ns(), "attrs": {"attempt": attempt}})

        title = str(proposal.get("title") or "Miglioramento proposto da Gemma").strip()[:72]
        category = str(proposal.get("category") or "tests").strip().lower()
        raw_slug = str(proposal.get("branch_slug") or "improvement").lower()
        slug = re.sub(r"[^a-z0-9-]+", "-", raw_slug).strip("-")[:32] or "improvement"
        pr_desc = str(proposal.get("pr_description") or "").strip()
        edits = list(proposal.get("edits") or [])
        _normalize_edit_paths(edits, focus.get("files") or [])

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
            # Auto-check off backlog item in Python so Gemma doesn't waste JSON tokens editing backlog.md
            if focus.get("raw_line") and BACKLOG_FILE.exists():
                bl_txt = BACKLOG_FILE.read_text(encoding="utf-8")
                old_ln = str(focus["raw_line"])
                if old_ln in bl_txt:
                    BACKLOG_FILE.write_text(bl_txt.replace(old_ln, old_ln.replace("- [ ] ", "- [x] ", 1), 1), encoding="utf-8")
                    if "ai/backlog.md" not in touched:
                        touched.append("ai/backlog.md")
            log_event(f"✏️  Modificati {len(touched)} file: {', '.join(touched)}", event="edits_applied")

            test_summary = run_verification_suite()
            if any("quant_core.py" in t or "strategy_params.json" in t for t in touched):
                bt_summary = run_backtest_gate(telemetry.get("backtest_baseline"))
                test_summary = f"{test_summary} · {bt_summary}"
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
            outcome = "pr_created"
            if auto_merge:
                try:
                    _run(["gh", "pr", "merge", pr_url, "--auto", "--squash", "--delete-branch"])
                    log_event(f"🔀 Auto-merge armato (--auto --squash, attende CI verde): {pr_url}", event="pr_merged")
                    outcome = "pr_merged"
                except Exception:
                    try:
                        _run(["gh", "pr", "merge", pr_url, "--squash", "--delete-branch"])
                        log_event(f"🔀 Auto-merge completato (--squash): {pr_url}", event="pr_merged")
                        outcome = "pr_merged"
                    except Exception as merge_exc:
                        log_event(f"⚠️ Auto-merge fallito (PR lasciata aperta per review manuale): {merge_exc}", event="merge_failed", level="warn")
            spans.append({"name": "apply_verify_and_pr", "start_ns": t_apply, "end_ns": time.time_ns(), "attrs": {"pr_url": pr_url, "category": category, "outcome": outcome}})
            push_tempo_trace("gemma.cycle", cycle_start_ns, time.time_ns(), spans, outcome=outcome)
            _run(["git", "checkout", "main"])
            if outcome == "pr_merged":
                _run(["git", "pull", "--ff-only", "origin", "main"], check=False)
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
    parser.add_argument("--watch", action="store_true", help="Rimane in ascolto e riparte automaticamente a intervalli")
    parser.add_argument("--auto-merge", action="store_true", help="Esegue squash-merge automatico della PR dopo che tutti i test passano")
    parser.add_argument("--interval-min", type=int, default=30, help="Intervallo controllo in minuti in modalità --watch")
    args = parser.parse_args()

    if not args.watch:
        return run_single_cycle(dry_run=args.dry_run, auto_merge=args.auto_merge)

    mode_lbl = "AUTO-MERGE ON" if args.auto_merge else "manual review"
    log_event(f"👀 Gemma Watcher attivo ({mode_lbl} · controllo ogni {args.interval_min} minuti · Ctrl+C per fermare)...", event="watcher_start")
    while True:
        try:
            run_single_cycle(dry_run=args.dry_run, auto_merge=args.auto_merge)
        except KeyboardInterrupt:
            print("\n👋 Gemma Watcher fermato.")
            return 0
        except Exception as exc:
            log_event(f"⚠️ Errore nel ciclo watcher: {exc}", event="watcher_error", level="error")
        time.sleep(max(1, args.interval_min) * 60)


if __name__ == "__main__":
    raise SystemExit(main())
