import asyncio
import hmac
import json
import os
import pathlib
import socket
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, Gauge, generate_latest
from pydantic import BaseModel, Field

from . import engine, notifier

POD_NAME = os.getenv("HOSTNAME", socket.gethostname())
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "").strip()
UI_HTML_PATH = pathlib.Path(__file__).parent / "static" / "index.html"

EQUITY_GAUGE = Gauge(
    "monetise_portfolio_equity_eur",
    "Current total EUR value of the Monetise Wise-synced portfolio",
)
PNL_GAUGE = Gauge(
    "monetise_net_pnl_eur",
    "Current net profit/loss in EUR after conversion fees",
)
FEES_GAUGE = Gauge(
    "monetise_fees_paid_total_eur",
    "Total conversion fees paid in EUR",
)
TRADES_GAUGE = Gauge(
    "monetise_trades_total",
    "Total FX conversions executed",
)
FX_RATE_GAUGE = Gauge(
    "monetise_fx_rate",
    "Live EUR mid-market exchange rate",
    ["currency"],
)


class ConfigUpdate(BaseModel):
    auto_pilot: bool = True
    fee_profile: str = Field(default="wise", pattern="^(broker|wise)$")
    trade_amount_eur: float = Field(default=0.50, ge=0.50, le=100000.0)
    z_entry_threshold: float = Field(default=1.25, ge=0.4, le=4.0)
    min_net_profit_pct: float = Field(default=0.45, ge=0.05, le=10.0)


class SwapRequest(BaseModel):
    from_currency: str
    to_currency: str
    amount_in: float = Field(..., gt=0)


class AlertTestRequest(BaseModel):
    use_template: bool = False


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await engine.init_db()
    stop_event = asyncio.Event()
    worker = asyncio.create_task(engine.background_fx_worker(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        worker.cancel()
        await engine.close_db()


app = FastAPI(
    title="Monetise FX Micro-Lot Quant Lab",
    version="1.1.0",
    docs_url="/api/monetise/docs",
    openapi_url="/api/monetise/openapi.json",
    lifespan=lifespan,
)


def verify_admin(authorization: str | None = Header(default=None)) -> None:
    if not ADMIN_TOKEN:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="ADMIN_TOKEN not configured")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing Bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    if not hmac.compare_digest(token, ADMIN_TOKEN):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid ADMIN_TOKEN")


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
@app.get("/admin", response_class=HTMLResponse, include_in_schema=False)
async def serve_terminal():
    return HTMLResponse(UI_HTML_PATH.read_text(encoding="utf-8"))


@app.get("/api/monetise/health")
async def health():
    return {
        "status": "ok",
        "service": "monetise",
        "pod": POD_NAME,
        "wise_connected": engine.market_state["wise_connected"],
        "rates_updated_at": engine.market_state["updated_at"],
    }


@app.get("/metrics", include_in_schema=False)
async def metrics():
    if engine.pool is not None:
        snap = await engine.get_portfolio_snapshot()
        EQUITY_GAUGE.set(snap["summary"]["total_equity_eur"])
        PNL_GAUGE.set(snap["summary"]["net_pnl_eur"])
        FEES_GAUGE.set(snap["summary"]["total_fees_paid_eur"])
        TRADES_GAUGE.set(snap["summary"]["trades_count"])
        for ccy, rate in engine.market_state["rates"].items():
            FX_RATE_GAUGE.labels(currency=ccy).set(rate)
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/api/monetise/auth/verify", dependencies=[Depends(verify_admin)])
async def verify_auth():
    return {"authenticated": True, "pod": POD_NAME}


@app.get("/api/monetise/wise/account", dependencies=[Depends(verify_admin)])
async def get_private_wise_account():
    return await engine.fetch_private_wise_account()


@app.post("/api/monetise/wise/sync", dependencies=[Depends(verify_admin)])
async def sync_from_real_wise():
    assert engine.pool is not None
    async with engine.pool.acquire() as conn:
        await engine.sync_wallet_from_wise_or_default(conn)
    await engine.record_equity_snapshot()
    await engine.broadcast_snapshot()
    return await engine.get_portfolio_snapshot()


@app.get("/api/monetise/alerts/status", dependencies=[Depends(verify_admin)])
async def get_alerts_status():
    return notifier.get_status()


@app.post("/api/monetise/alerts/test", dependencies=[Depends(verify_admin)])
async def send_test_whatsapp(body: AlertTestRequest):
    snap = await engine.get_portfolio_snapshot()
    top_chain = (snap.get("multihop", {}).get("top_multihop_relays") or [None])[0]
    chain_line = (
        f"\nTop cycle: {top_chain['path_label']} ({top_chain['net_pnl_pct']:+.2f}%)"
        if top_chain
        else ""
    )
    msg = (
        f"💱 MONETISE FX LAB — Test Alert\n"
        f"Cluster K3s online ✓\n"
        f"Lotto attivo: €{snap['config']['trade_amount_eur']:.2f}"
        f"{chain_line}\n"
        f"https://monetise.danisc4rp4.com"
    )
    return await notifier.send_whatsapp_message(msg, use_template=body.use_template)


@app.get("/api/monetise/state")
async def get_state():
    return await engine.get_portfolio_snapshot()


@app.get("/api/monetise/backtest")
async def get_backtest(
    z_threshold: float = 1.15,
    min_net_profit_pct: float = 0.35,
):
    return await engine.run_comparative_backtest(
        z_threshold=z_threshold,
        min_net_profit_pct=min_net_profit_pct,
    )


@app.get("/api/monetise/events")
async def stream_events(request: Request):
    q: asyncio.Queue[str] = asyncio.Queue(maxsize=32)
    engine.sse_clients.add(q)

    async def gen() -> AsyncGenerator[str, None]:
        try:
            init_snap = json.dumps(await engine.get_portfolio_snapshot())
            yield f"event: snapshot\ndata: {init_snap}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    data = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"event: snapshot\ndata: {data}\n\n"
                except asyncio.TimeoutError:
                    yield f": keepalive {POD_NAME}\n\n"
        finally:
            engine.sse_clients.discard(q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.put("/api/monetise/config", dependencies=[Depends(verify_admin)])
async def update_config(body: ConfigUpdate):
    assert engine.pool is not None
    async with engine.pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE monetise_config SET
                auto_pilot = $1,
                fee_profile = $2,
                trade_amount_eur = $3,
                z_entry_threshold = $4,
                min_net_profit_pct = $5,
                updated_at = NOW()
            WHERE id = 1
            """,
            body.auto_pilot,
            body.fee_profile,
            body.trade_amount_eur,
            body.z_entry_threshold,
            body.min_net_profit_pct,
        )
    await engine.evaluate_autopilot_cycle()
    await engine.broadcast_snapshot()
    return await engine.get_portfolio_snapshot()


@app.post("/api/monetise/swap", dependencies=[Depends(verify_admin)])
async def post_swap(body: SwapRequest):
    try:
        await engine.execute_swap(
            from_ccy=body.from_currency,
            to_ccy=body.to_currency,
            amount_in=body.amount_in,
            mode="MANUAL",
            reason=f"Micro-lot conversion ({body.from_currency} → {body.to_currency})",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return await engine.get_portfolio_snapshot()
