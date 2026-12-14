#!/usr/bin/env python3
"""
GitHub Follow Sync — Kubernetes CronJob for danisc4rp4.
- Follows back every GitHub user who follows you and is not yet followed.
- Unfollows users you follow who do not follow you back (excluding PROTECTED_USERS).
- Zero external dependencies (Python 3.12 stdlib only).
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Set

API_BASE = "https://api.github.com"
TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
DRY_RUN = os.getenv("DRY_RUN", "false").strip().lower() in ("1", "true", "yes")
MAX_ACTIONS = max(1, int(os.getenv("MAX_ACTIONS_PER_RUN", "30")))
PROTECTED_USERS: Set[str] = {
    u.strip().lower()
    for u in os.getenv("PROTECTED_USERS", "").split(",")
    if u.strip()
}


def _gh_request(method: str, path: str) -> tuple[int, Any]:
    req = urllib.request.Request(
        f"{API_BASE}{path}",
        method=method,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "danisc4rp4-github-follow-sync/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20.0) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:200]
        return exc.code, body


def _fetch_all_logins(endpoint: str) -> Dict[str, str]:
    """Return mapping of lowercase_login -> original_login across all pages."""
    users: Dict[str, str] = {}
    page = 1
    while True:
        status, data = _gh_request("GET", f"{endpoint}?per_page=100&page={page}")
        if status != 200 or not isinstance(data, list):
            raise RuntimeError(f"GitHub API {endpoint} failed (HTTP {status}): {data}")
        if not data:
            break
        for item in data:
            login = str(item.get("login") or "").strip()
            if login:
                users[login.lower()] = login
        if len(data) < 100:
            break
        page += 1
    return users


def sync_follows() -> int:
    if not TOKEN:
        print("⚠️  GITHUB_TOKEN non configurato nel Secret `github-follow-secret`. Esegui `make gh-follow-secret-set` sul Mac.", flush=True)
        return 0

    status, me = _gh_request("GET", "/user")
    if status != 200 or not isinstance(me, dict):
        print(f"✗ Autenticazione GitHub fallita (HTTP {status}): {me}", flush=True)
        return 1
    my_login = str(me.get("login") or "unknown")

    followers = _fetch_all_logins("/user/followers")
    following = _fetch_all_logins("/user/following")

    to_follow = sorted(k for k in followers if k not in following)
    to_unfollow = sorted(k for k in following if k not in followers and k not in PROTECTED_USERS)

    print(
        f"🐙 GitHub Follow Sync (@{my_login}) · followers={len(followers)} · following={len(following)} "
        f"· da seguire={len(to_follow)} · da rimuovere={len(to_unfollow)} · dry_run={DRY_RUN}",
        flush=True,
    )

    actions = 0
    followed_ok: List[str] = []
    unfollowed_ok: List[str] = []

    for key in to_follow:
        if actions >= MAX_ACTIONS:
            print(f"⏸️  Raggiunto limite sicurezza MAX_ACTIONS_PER_RUN={MAX_ACTIONS}: il resto al prossimo ciclo.", flush=True)
            break
        user = followers[key]
        if DRY_RUN:
            print(f"  [DRY-RUN] +FOLLOW @{user}", flush=True)
            followed_ok.append(user)
        else:
            st, body = _gh_request("PUT", f"/user/following/{user}")
            if st in (200, 204):
                print(f"  ✅ +FOLLOW @{user}", flush=True)
                followed_ok.append(user)
            else:
                print(f"  ⚠️  Errore FOLLOW @{user} (HTTP {st}): {body}", flush=True)
            time.sleep(0.5)
        actions += 1

    for key in to_unfollow:
        if actions >= MAX_ACTIONS:
            print(f"⏸️  Raggiunto limite sicurezza MAX_ACTIONS_PER_RUN={MAX_ACTIONS}: il resto al prossimo ciclo.", flush=True)
            break
        user = following[key]
        if DRY_RUN:
            print(f"  [DRY-RUN] -UNFOLLOW @{user}", flush=True)
            unfollowed_ok.append(user)
        else:
            st, body = _gh_request("DELETE", f"/user/following/{user}")
            if st in (200, 204):
                print(f"  🧹 -UNFOLLOW @{user}", flush=True)
                unfollowed_ok.append(user)
            else:
                print(f"  ⚠️  Errore UNFOLLOW @{user} (HTTP {st}): {body}", flush=True)
            time.sleep(0.5)
        actions += 1

    print(
        f"🏁 Sync completato: +{len(followed_ok)} seguiti, -{len(unfollowed_ok)} rimossi.",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(sync_follows())
