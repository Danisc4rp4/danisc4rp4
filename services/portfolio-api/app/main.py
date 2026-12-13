import asyncio
import hmac
import json
import logging
import os
import socket
import time
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

from . import db
from .schemas import (
    CVPayload,
    Education,
    EducationIn,
    Experience,
    ExperienceIn,
    Profile,
    ProfileUpdate,
    Project,
    ProjectIn,
    SkillGroup,
    SkillGroupIn,
    VisitBeacon,
)
from .visitors import extract_visitor_context

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("portfolio-api")

POD_NAME = os.getenv("HOSTNAME", socket.gethostname())
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "").strip()

HTTP_REQUESTS_TOTAL = Counter(
    "portfolio_http_requests_total",
    "Total HTTP requests handled by portfolio-api",
    ["method", "route", "status"],
)
HTTP_REQUEST_DURATION = Histogram(
    "portfolio_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "route"],
    buckets=(0.002, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)
SSE_ACTIVE_CLIENTS = Gauge(
    "portfolio_sse_active_clients",
    "Number of currently connected SSE live-sync browser streams",
    ["pod"],
)
VISITORS_BY_LOCATION = Counter(
    "portfolio_page_visits_total",
    "Total human page visits grouped by Cloudflare GeoIP country, city, and Edge PoP",
    ["country", "city", "edge_colo", "device"],
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await db.init_db()
    stop_event = asyncio.Event()
    listener_task = asyncio.create_task(db.listen_for_db_changes(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        listener_task.cancel()
        await db.close_db()


app = FastAPI(
    title="danisc4rp4 Portfolio Microservice",
    version="1.0.0",
    docs_url="/api/portfolio/docs",
    openapi_url="/api/portfolio/openapi.json",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def prometheus_middleware(request: Request, call_next):
    path = request.url.path
    if path in ("/metrics", "/api/portfolio/events"):
        return await call_next(request)
    start = time.perf_counter()
    response = await call_next(request)
    elapsed = time.perf_counter() - start
    route_obj = request.scope.get("route")
    route_label = getattr(route_obj, "path", path)
    HTTP_REQUESTS_TOTAL.labels(
        method=request.method,
        route=route_label,
        status=str(response.status_code),
    ).inc()
    HTTP_REQUEST_DURATION.labels(method=request.method, route=route_label).observe(
        elapsed
    )
    return response


@app.get("/metrics", include_in_schema=False)
async def metrics():
    SSE_ACTIVE_CLIENTS.labels(pod=POD_NAME).set(len(db.sse_subscribers))
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


def verify_admin(authorization: str | None = Header(default=None)) -> None:
    if not ADMIN_TOKEN:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ADMIN_TOKEN secret is not configured",
        )
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Bearer token",
        )
    provided = authorization.removeprefix("Bearer ").strip()
    if not hmac.compare_digest(provided, ADMIN_TOKEN):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid admin token",
        )


def _pool():
    if db.pool is None:
        raise HTTPException(status_code=503, detail="Database pool not ready")
    return db.pool


@app.get("/api/portfolio/health")
async def health():
    pool = _pool()
    async with pool.acquire() as conn:
        await conn.fetchval("SELECT 1")
    return {
        "status": "ok",
        "service": "portfolio-api",
        "pod": POD_NAME,
        "sse_clients": len(db.sse_subscribers),
    }


@app.post("/api/portfolio/auth/verify", dependencies=[Depends(verify_admin)])
async def verify_auth():
    return {"authenticated": True, "pod": POD_NAME}


@app.get("/api/portfolio/cv", response_model=CVPayload)
async def get_full_cv():
    pool = _pool()
    async with pool.acquire() as conn:
        profile_row = await conn.fetchrow("SELECT * FROM profile WHERE id = 1")
        exp_rows = await conn.fetch(
            "SELECT * FROM experiences ORDER BY sort_order ASC, id DESC"
        )
        proj_rows = await conn.fetch(
            "SELECT * FROM projects ORDER BY sort_order ASC, id ASC"
        )
        skill_rows = await conn.fetch(
            "SELECT * FROM skill_groups ORDER BY sort_order ASC, id ASC"
        )
        edu_rows = await conn.fetch(
            "SELECT * FROM educations ORDER BY sort_order ASC, id DESC"
        )

    return CVPayload(
        profile=Profile(**dict(profile_row)),
        experiences=[Experience(**dict(r)) for r in exp_rows],
        projects=[Project(**dict(r)) for r in proj_rows],
        skill_groups=[SkillGroup(**dict(r)) for r in skill_rows],
        educations=[Education(**dict(r)) for r in edu_rows],
        served_by_pod=POD_NAME,
    )


@app.post("/api/portfolio/visit", status_code=status.HTTP_202_ACCEPTED)
async def track_visit(body: VisitBeacon, request: Request):
    ctx = extract_visitor_context(request, page_path=body.path, referrer=body.referrer)
    if ctx:
        VISITORS_BY_LOCATION.labels(
            country=ctx["country"],
            city=ctx["city"],
            edge_colo=ctx["edge_colo"],
            device=ctx["device_type"],
        ).inc()
        await db.upsert_visitor_session(ctx, stream_delta=0, increment_hit=True)
    return {"tracked": bool(ctx)}


@app.get("/api/portfolio/events")
async def stream_cv_events(request: Request):
    queue: asyncio.Queue[str] = asyncio.Queue(maxsize=128)
    db.sse_subscribers.add(queue)
    SSE_ACTIVE_CLIENTS.labels(pod=POD_NAME).set(len(db.sse_subscribers))

    visitor_ctx = extract_visitor_context(request, page_path="/")
    visitor_id = visitor_ctx["visitor_id"] if visitor_ctx else ""
    if visitor_ctx:
        await db.upsert_visitor_session(visitor_ctx, stream_delta=1, increment_hit=False)

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            hello = json.dumps({"pod": POD_NAME, "status": "connected"})
            yield f"event: connected\ndata: {hello}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"event: cv_patch\ndata: {payload}\n\n"
                except asyncio.TimeoutError:
                    if visitor_id:
                        await db.heartbeat_visitor_session(visitor_id)
                    yield f": keepalive {POD_NAME}\n\n"
        finally:
            db.sse_subscribers.discard(queue)
            SSE_ACTIVE_CLIENTS.labels(pod=POD_NAME).set(len(db.sse_subscribers))
            if visitor_id:
                await db.close_visitor_stream(visitor_id)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# --- Profile ---


@app.put(
    "/api/portfolio/profile",
    response_model=Profile,
    dependencies=[Depends(verify_admin)],
)
async def update_profile(body: ProfileUpdate):
    pool = _pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE profile SET
                full_name = $1,
                headline = $2,
                tagline = $3,
                bio = $4,
                location = $5,
                email = $6,
                github_url = $7,
                linkedin_url = $8,
                website_url = $9,
                available_for_hire = $10,
                avatar_initials = $11,
                years_experience = $12
            WHERE id = 1
            RETURNING *
            """,
            body.full_name,
            body.headline,
            body.tagline,
            body.bio,
            body.location,
            body.email,
            body.github_url,
            body.linkedin_url,
            body.website_url,
            body.available_for_hire,
            body.avatar_initials,
            body.years_experience,
        )
    return Profile(**dict(row))


# --- Experiences ---


@app.post(
    "/api/portfolio/experiences",
    response_model=Experience,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_admin)],
)
async def create_experience(body: ExperienceIn):
    pool = _pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO experiences (
                role, company, location, period, is_current,
                summary, highlights, technologies, sort_order
            ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
            RETURNING *
            """,
            body.role,
            body.company,
            body.location,
            body.period,
            body.is_current,
            body.summary,
            body.highlights,
            body.technologies,
            body.sort_order,
        )
    return Experience(**dict(row))


@app.put(
    "/api/portfolio/experiences/{item_id}",
    response_model=Experience,
    dependencies=[Depends(verify_admin)],
)
async def update_experience(item_id: int, body: ExperienceIn):
    pool = _pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE experiences SET
                role = $1,
                company = $2,
                location = $3,
                period = $4,
                is_current = $5,
                summary = $6,
                highlights = $7,
                technologies = $8,
                sort_order = $9
            WHERE id = $10
            RETURNING *
            """,
            body.role,
            body.company,
            body.location,
            body.period,
            body.is_current,
            body.summary,
            body.highlights,
            body.technologies,
            body.sort_order,
            item_id,
        )
    if not row:
        raise HTTPException(status_code=404, detail="Experience not found")
    return Experience(**dict(row))


@app.delete(
    "/api/portfolio/experiences/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(verify_admin)],
)
async def delete_experience(item_id: int):
    pool = _pool()
    async with pool.acquire() as conn:
        res = await conn.execute("DELETE FROM experiences WHERE id = $1", item_id)
    if res == "DELETE 0":
        raise HTTPException(status_code=404, detail="Experience not found")


# --- Projects ---


@app.post(
    "/api/portfolio/projects",
    response_model=Project,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_admin)],
)
async def create_project(body: ProjectIn):
    pool = _pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO projects (
                title, subtitle, description, architecture_notes,
                repo_url, live_url, technologies, featured, sort_order
            ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
            RETURNING *
            """,
            body.title,
            body.subtitle,
            body.description,
            body.architecture_notes,
            body.repo_url,
            body.live_url,
            body.technologies,
            body.featured,
            body.sort_order,
        )
    return Project(**dict(row))


@app.put(
    "/api/portfolio/projects/{item_id}",
    response_model=Project,
    dependencies=[Depends(verify_admin)],
)
async def update_project(item_id: int, body: ProjectIn):
    pool = _pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE projects SET
                title = $1,
                subtitle = $2,
                description = $3,
                architecture_notes = $4,
                repo_url = $5,
                live_url = $6,
                technologies = $7,
                featured = $8,
                sort_order = $9
            WHERE id = $10
            RETURNING *
            """,
            body.title,
            body.subtitle,
            body.description,
            body.architecture_notes,
            body.repo_url,
            body.live_url,
            body.technologies,
            body.featured,
            body.sort_order,
            item_id,
        )
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    return Project(**dict(row))


@app.delete(
    "/api/portfolio/projects/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(verify_admin)],
)
async def delete_project(item_id: int):
    pool = _pool()
    async with pool.acquire() as conn:
        res = await conn.execute("DELETE FROM projects WHERE id = $1", item_id)
    if res == "DELETE 0":
        raise HTTPException(status_code=404, detail="Project not found")


# --- Skill Groups ---


@app.post(
    "/api/portfolio/skill-groups",
    response_model=SkillGroup,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_admin)],
)
async def create_skill_group(body: SkillGroupIn):
    pool = _pool()
    skills_payload = [s.model_dump() for s in body.skills]
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO skill_groups (category, icon, skills, sort_order)
            VALUES ($1, $2, $3, $4)
            RETURNING *
            """,
            body.category,
            body.icon,
            skills_payload,
            body.sort_order,
        )
    return SkillGroup(**dict(row))


@app.put(
    "/api/portfolio/skill-groups/{item_id}",
    response_model=SkillGroup,
    dependencies=[Depends(verify_admin)],
)
async def update_skill_group(item_id: int, body: SkillGroupIn):
    pool = _pool()
    skills_payload = [s.model_dump() for s in body.skills]
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE skill_groups SET
                category = $1,
                icon = $2,
                skills = $3,
                sort_order = $4
            WHERE id = $5
            RETURNING *
            """,
            body.category,
            body.icon,
            skills_payload,
            body.sort_order,
            item_id,
        )
    if not row:
        raise HTTPException(status_code=404, detail="Skill group not found")
    return SkillGroup(**dict(row))


@app.delete(
    "/api/portfolio/skill-groups/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(verify_admin)],
)
async def delete_skill_group(item_id: int):
    pool = _pool()
    async with pool.acquire() as conn:
        res = await conn.execute("DELETE FROM skill_groups WHERE id = $1", item_id)
    if res == "DELETE 0":
        raise HTTPException(status_code=404, detail="Skill group not found")


# --- Educations ---


@app.post(
    "/api/portfolio/educations",
    response_model=Education,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_admin)],
)
async def create_education(body: EducationIn):
    pool = _pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO educations (degree, institution, period, details, badge, sort_order)
            VALUES ($1, $2, $3, $4, $5, $6)
            RETURNING *
            """,
            body.degree,
            body.institution,
            body.period,
            body.details,
            body.badge,
            body.sort_order,
        )
    return Education(**dict(row))


@app.put(
    "/api/portfolio/educations/{item_id}",
    response_model=Education,
    dependencies=[Depends(verify_admin)],
)
async def update_education(item_id: int, body: EducationIn):
    pool = _pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE educations SET
                degree = $1,
                institution = $2,
                period = $3,
                details = $4,
                badge = $5,
                sort_order = $6
            WHERE id = $7
            RETURNING *
            """,
            body.degree,
            body.institution,
            body.period,
            body.details,
            body.badge,
            body.sort_order,
            item_id,
        )
    if not row:
        raise HTTPException(status_code=404, detail="Education not found")
    return Education(**dict(row))


@app.delete(
    "/api/portfolio/educations/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(verify_admin)],
)
async def delete_education(item_id: int):
    pool = _pool()
    async with pool.acquire() as conn:
        res = await conn.execute("DELETE FROM educations WHERE id = $1", item_id)
    if res == "DELETE 0":
        raise HTTPException(status_code=404, detail="Education not found")


@app.get("/api/portfolio/health")
async def health():
    pool = _pool()
    async with pool.acquire() as conn:
        await conn.fetchval("SELECT 1")
    return {
        "status": "ok",
        "service": "portfolio-api",
        "pod": POD_NAME,
        "sse_clients": len(db.sse_subscribers),
    }
