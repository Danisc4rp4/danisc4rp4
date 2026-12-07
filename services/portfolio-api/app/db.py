import asyncio
import json
import logging
import os
from typing import Any, Dict, Set

import asyncpg

logger = logging.getLogger("portfolio-api.db")

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://portfolio:portfolio@postgres.danisc4rp4-apps.svc.cluster.local:5432/portfolio",
)

pool: asyncpg.Pool | None = None
sse_subscribers: Set[asyncio.Queue] = set()

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    full_name TEXT NOT NULL,
    headline TEXT NOT NULL,
    tagline TEXT NOT NULL DEFAULT '',
    bio TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    github_url TEXT NOT NULL DEFAULT '',
    linkedin_url TEXT NOT NULL DEFAULT '',
    website_url TEXT NOT NULL DEFAULT '',
    available_for_hire BOOLEAN NOT NULL DEFAULT TRUE,
    avatar_initials TEXT NOT NULL DEFAULT 'DS',
    years_experience TEXT NOT NULL DEFAULT '5+'
);

CREATE TABLE IF NOT EXISTS experiences (
    id SERIAL PRIMARY KEY,
    role TEXT NOT NULL,
    company TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    period TEXT NOT NULL,
    is_current BOOLEAN NOT NULL DEFAULT FALSE,
    summary TEXT NOT NULL DEFAULT '',
    highlights JSONB NOT NULL DEFAULT '[]'::jsonb,
    technologies JSONB NOT NULL DEFAULT '[]'::jsonb,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS projects (
    id SERIAL PRIMARY KEY,
    title TEXT NOT NULL,
    subtitle TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    architecture_notes TEXT NOT NULL DEFAULT '',
    repo_url TEXT NOT NULL DEFAULT '',
    live_url TEXT NOT NULL DEFAULT '',
    technologies JSONB NOT NULL DEFAULT '[]'::jsonb,
    featured BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS skill_groups (
    id SERIAL PRIMARY KEY,
    category TEXT NOT NULL,
    icon TEXT NOT NULL DEFAULT 'terminal',
    skills JSONB NOT NULL DEFAULT '[]'::jsonb,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS educations (
    id SERIAL PRIMARY KEY,
    degree TEXT NOT NULL,
    institution TEXT NOT NULL,
    period TEXT NOT NULL DEFAULT '',
    details TEXT NOT NULL DEFAULT '',
    badge TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE OR REPLACE FUNCTION notify_cv_change() RETURNS trigger AS $$
DECLARE
    rec RECORD;
    act TEXT;
    row_json JSON;
    payload JSON;
BEGIN
    IF (TG_OP = 'DELETE') THEN
        rec := OLD;
        act := 'delete';
    ELSE
        rec := NEW;
        act := 'upsert';
    END IF;

    row_json := row_to_json(rec);

    IF octet_length(row_json::text) < 7000 THEN
        payload := json_build_object(
            'section', TG_TABLE_NAME,
            'action', act,
            'id', rec.id,
            'data', row_json,
            'ts', (extract(epoch from clock_timestamp()) * 1000)::bigint
        );
    ELSE
        payload := json_build_object(
            'section', TG_TABLE_NAME,
            'action', act,
            'id', rec.id,
            'refetch', true,
            'ts', (extract(epoch from clock_timestamp()) * 1000)::bigint
        );
    END IF;

    PERFORM pg_notify('cv_changes', payload::text);
    RETURN rec;
END;
$$ LANGUAGE plpgsql;

DO $$
DECLARE
    tbl TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY['profile', 'experiences', 'projects', 'skill_groups', 'educations']
    LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS trg_%I_notify ON %I;', tbl, tbl);
        EXECUTE format(
            'CREATE TRIGGER trg_%I_notify AFTER INSERT OR UPDATE OR DELETE ON %I '
            'FOR EACH ROW EXECUTE FUNCTION notify_cv_change();',
            tbl, tbl
        );
    END LOOP;
END;
$$;
"""


async def _init_connection(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec(
        "jsonb",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )


async def init_db() -> asyncpg.Pool:
    global pool
    for attempt in range(1, 31):
        try:
            pool = await asyncpg.create_pool(
                DATABASE_URL,
                min_size=2,
                max_size=10,
                init=_init_connection,
            )
            break
        except Exception as exc:
            logger.warning("Waiting for PostgreSQL (attempt %d/30): %s", attempt, exc)
            await asyncio.sleep(2)
    else:
        raise RuntimeError("Could not connect to PostgreSQL after 30 attempts")

    async with pool.acquire() as conn:
        await conn.execute(SCHEMA_SQL)
        await seed_initial_data(conn)

    return pool


async def close_db() -> None:
    global pool
    if pool is not None:
        await pool.close()
        pool = None


async def seed_initial_data(conn: asyncpg.Connection) -> None:
    exists = await conn.fetchval("SELECT COUNT(*) FROM profile WHERE id = 1")
    if exists:
        return

    logger.info("Seeding initial portfolio data for Daniela Scarpa...")

    await conn.execute(
        """
        INSERT INTO profile (
            id, full_name, headline, tagline, bio, location, email,
            github_url, linkedin_url, website_url, available_for_hire,
            avatar_initials, years_experience
        ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
        """,
        1,
        "Daniela Scarpa",
        "Site Reliability & Cloud Platform Engineer",
        "Designing resilient Kubernetes platforms, GitOps pipelines, and zero-trust infrastructure as code.",
        (
            "Platform & SRE Engineer passionate about declarative infrastructure, Linux internals, "
            "and high-reliability distributed systems. This live portfolio runs on a multi-node K3s "
            "cluster orchestrated with Flux CD, provisioned via OpenTofu/Terraform, and exposed "
            "through Cloudflare Zero Trust Tunnels — with granular real-time PostgreSQL LISTEN/NOTIFY "
            "streaming straight to Redux UI frames."
        ),
        "Europe (Remote / Hybrid)",
        "daniscarpa8593@gmail.com",
        "https://github.com/Danisc4rp4",
        "https://www.linkedin.com",
        "https://danisc4rp4.dpdns.org",
        True,
        "DS",
        "5+",
    )

    experiences = [
        (
            "Senior Platform / Site Reliability Engineer",
            "Cloud Native Infrastructure",
            "Remote • Europe",
            "2023 — Present",
            True,
            "Architecting multi-cluster Kubernetes environments, GitOps continuous delivery, and automated zero-trust networking.",
            [
                "Designed declarative GitOps workflows with Flux CD and Kustomize, cutting deployment drift to zero across environments.",
                "Automated cloud & edge networking with Terraform/OpenTofu and Cloudflare Zero Trust tunnels with end-to-end TLS.",
                "Built Python & FastAPI observability/automation services with sub-second event-driven telemetry.",
            ],
            ["Kubernetes", "K3s", "Flux CD", "Terraform", "Python", "FastAPI", "Cloudflare"],
            1,
        ),
        (
            "DevOps & Linux Systems Engineer",
            "Distributed Systems & Container Platforms",
            "Europe",
            "2020 — 2023",
            False,
            "Managed hardened Linux systems, container build pipelines, and high-availability microservices.",
            [
                "Engineered custom container images and multi-arch (ARM64/AMD64) CI/CD pipelines with Docker Buildx and GitHub Actions.",
                "Automated LUKS2-encrypted Btrfs Linux workstation & server provisioning scripts with idempotent Bash tooling.",
                "Maintained PostgreSQL clusters, ingress controllers (Traefik / NGINX), and Prometheus monitoring stacks.",
            ],
            ["Linux", "Docker", "PostgreSQL", "Traefik", "Bash", "GitHub Actions", "HCL"],
            2,
        ),
    ]

    for exp in experiences:
        await conn.execute(
            """
            INSERT INTO experiences (
                role, company, location, period, is_current,
                summary, highlights, technologies, sort_order
            ) VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb,$8::jsonb,$9)
            """,
            *exp,
        )

    projects = [
        (
            "danisc4rp4 — Zero-Trust Local K3s Edge Platform",
            "Self-hosted Apple Silicon K3s Cluster + Terraform + Flux CD + Real-Time SSR/SSE",
            (
                "Full-stack cloud-native platform running locally on an ARM64 multi-node K3s cluster, "
                "exposed globally via Cloudflare Zero Trust Tunnels without opening a single router port."
            ),
            "Direct L7 Traefik Ingress routing • Next.js SSR + Redux granular frame patching • FastAPI + PostgreSQL LISTEN/NOTIFY SSE",
            "https://github.com/Danisc4rp4/danisc4rp4",
            "https://danisc4rp4.dpdns.org",
            ["K3s", "OpenTofu", "Flux CD", "Cloudflare Tunnel", "FastAPI", "Next.js", "Redux", "PostgreSQL"],
            True,
            1,
        ),
        (
            "arch-linux — Hardened LUKS2 + Btrfs Provisioning Suite",
            "Idempotent Arch Linux installation guide & automated workstation bootstrap",
            (
                "Complete encrypted Arch Linux installation workflow featuring LUKS2, Btrfs subvolumes "
                "with zstd compression, systemd-boot, Zsh/Powerlevel10k, and isolated Python uv environments."
            ),
            "LUKS2 + Btrfs (@, @home, @log, @pkg, @swap) • systemd-networkd/iwd • visudo drop-ins",
            "https://github.com/Danisc4rp4/arch-linux",
            "",
            ["Arch Linux", "Bash", "LUKS2", "Btrfs", "systemd", "Python uv", "Zsh"],
            True,
            2,
        ),
        (
            "daniscarpa-flux & Custom Container Images",
            "GitOps Kubernetes synchronization & minimal production Dockerfiles",
            (
                "Declarative Kubernetes cluster state management using Flux CD, Helm Operator, Jsonnet, "
                "and hardened multi-stage container definitions."
            ),
            "GitOps pull-based reconciliation • Custom Dockerfiles • HCL infrastructure modules",
            "https://github.com/Danisc4rp4/daniscarpa-flux",
            "",
            ["Flux CD", "Helm", "Docker", "Jsonnet", "HCL", "Kubernetes"],
            True,
            3,
        ),
    ]

    for proj in projects:
        await conn.execute(
            """
            INSERT INTO projects (
                title, subtitle, description, architecture_notes,
                repo_url, live_url, technologies, featured, sort_order
            ) VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb,$8,$9)
            """,
            *proj,
        )

    skill_groups = [
        (
            "Kubernetes & Cloud Native",
            "layers",
            [
                {"name": "Kubernetes / K3s / k3d", "level": 95},
                {"name": "Flux CD & Kustomize (GitOps)", "level": 92},
                {"name": "Helm & Container Orchestration", "level": 90},
                {"name": "Traefik / Ingress / Service Mesh", "level": 88},
            ],
            1,
        ),
        (
            "Infrastructure as Code & Edge",
            "cloud",
            [
                {"name": "Terraform / OpenTofu (HCL)", "level": 93},
                {"name": "Cloudflare Zero Trust & DNS", "level": 90},
                {"name": "Docker & Multi-Arch Buildx", "level": 94},
                {"name": "GitHub Actions CI/CD", "level": 90},
            ],
            2,
        ),
        (
            "Backend, Data & Automation",
            "code",
            [
                {"name": "Python (FastAPI / AsyncIO / uv)", "level": 92},
                {"name": "PostgreSQL (Async / LISTEN-NOTIFY)", "level": 86},
                {"name": "React / Next.js SSR / Redux Toolkit", "level": 84},
                {"name": "REST APIs & Server-Sent Events", "level": 90},
            ],
            3,
        ),
        (
            "Linux Internals & Security",
            "shield",
            [
                {"name": "Arch / Debian / Alpine Linux", "level": 95},
                {"name": "Bash & POSIX Shell Scripting", "level": 93},
                {"name": "Btrfs, LUKS2 & systemd", "level": 90},
                {"name": "SSH, TLS & Zero-Trust Access", "level": 91},
            ],
            4,
        ),
    ]

    for sg in skill_groups:
        await conn.execute(
            """
            INSERT INTO skill_groups (category, icon, skills, sort_order)
            VALUES ($1, $2, $3::jsonb, $4)
            """,
            *sg,
        )

    educations = [
        (
            "Cloud Native, SRE & Linux Systems Engineering",
            "Continuous Engineering & Open-Source Practice",
            "Ongoing",
            "Deep focus on Kubernetes architecture, GitOps delivery with Flux CD, declarative IaC, and distributed systems reliability.",
            "Platform & SRE",
            1,
        ),
    ]

    for edu in educations:
        await conn.execute(
            """
            INSERT INTO educations (degree, institution, period, details, badge, sort_order)
            VALUES ($1, $2, $3, $4, $5, $6)
            """,
            *edu,
        )


TABLE_MAP = {
    "profile": "profile",
    "experiences": "experiences",
    "projects": "projects",
    "skill_groups": "skill_groups",
    "educations": "educations",
}


async def _resolve_large_notification(event: Dict[str, Any]) -> Dict[str, Any]:
    if not event.get("refetch") or event.get("action") == "delete" or pool is None:
        return event
    table = TABLE_MAP.get(event.get("section", ""))
    if not table:
        return event
    async with pool.acquire() as conn:
        row = await conn.fetchrow(f"SELECT * FROM {table} WHERE id = $1", event["id"])
        if row:
            event["data"] = dict(row)
            event.pop("refetch", None)
    return event


async def listen_for_db_changes(stop_event: asyncio.Event) -> None:
    """Dedicated PostgreSQL LISTEN loop that fans out granular row changes to all SSE clients."""
    while not stop_event.is_set():
        conn: asyncpg.Connection | None = None
        try:
            conn = await asyncpg.connect(DATABASE_URL)
            await _init_connection(conn)

            def _on_notify(
                _connection: asyncpg.Connection,
                _pid: int,
                _channel: str,
                payload: str,
            ) -> None:
                asyncio.create_task(_broadcast_raw_payload(payload))

            await conn.add_listener("cv_changes", _on_notify)
            logger.info("Subscribed to PostgreSQL LISTEN channel 'cv_changes'")

            while not stop_event.is_set():
                await asyncio.sleep(5)
                await conn.execute("SELECT 1")
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("PG listener disconnected (%s), reconnecting in 2s...", exc)
            await asyncio.sleep(2)
        finally:
            if conn is not None and not conn.is_closed():
                try:
                    await conn.close()
                except Exception:
                    pass


async def _broadcast_raw_payload(payload: str) -> None:
    if not sse_subscribers:
        return
    try:
        event = json.loads(payload)
        event = await _resolve_large_notification(event)
        serialized = json.dumps(event)
    except Exception as exc:
        logger.error("Failed to process PG notification: %s", exc)
        return

    for queue in list(sse_subscribers):
        try:
            queue.put_nowait(serialized)
        except asyncio.QueueFull:
            pass
