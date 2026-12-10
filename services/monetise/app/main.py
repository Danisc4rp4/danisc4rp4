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

from . import bitcoin, engine, stocks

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
SECTION_GAIN_GAUGE = Gauge(
    "monetise_section_realized_gain_eur",
    "Total realized net EUR gain per Monetise section (fx, stocks, crypto)",
    ["section"],
)
SECTION_CYCLES_GAUGE = Gauge(
    "monetise_section_cycles_total",
    "Total completed cycles per Monetise section (fx, stocks, crypto)",
    ["section"],
)


class ConfigUpdate(BaseModel):
    auto_pilot: bool = True
    fee_profile: str = Field(default="wise", pattern="^(broker|wise)$")
    trade_amount_eur: float = Field(default=1.00, ge=0.50, le=100000.0)
    z_entry_threshold: float = Field(default=1.25, ge=0.4, le=4.0)
    min_net_profit_pct: float = Field(default=1.00, ge=0.05, le=10.0)


class SwapRequest(BaseModel):
    from_currency: str
    to_currency: str
    amount_in: float = Field(..., gt=0)


class StockBuyRequest(BaseModel):
    symbol: str
    amount_eur: float = Field(default=1.00, ge=0.50, le=100000.0)


class StockAutoToggleRequest(BaseModel):
    enabled: bool


class BtcBuyRequest(BaseModel):
    symbol: str | None = None
    amount_eur: float = Field(default=1.00, ge=0.50, le=100000.0)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await engine.init_db()
    assert engine.pool is not None
    stop_event = asyncio.Event()
    worker = asyncio.create_task(engine.background_fx_worker(stop_event))
    stock_worker = asyncio.create_task(
        stocks.background_stock_worker(engine.pool, stop_event, engine.broadcast_snapshot)
    )
    btc_worker = asyncio.create_task(
        bitcoin.background_btc_worker(engine.pool, stop_event, engine.broadcast_snapshot)
    )
    try:
        yield
    finally:
        stop_event.set()
        worker.cancel()
        stock_worker.cancel()
        btc_worker.cancel()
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


COUNTRY_TO_LANG = {
    "IT": "it", "SM": "it", "VA": "it",
    "ES": "es", "MX": "es", "AR": "es", "CO": "es", "CL": "es", "PE": "es",
    "FR": "fr", "BE": "fr", "LU": "fr", "MC": "fr",
    "DE": "de", "AT": "de", "CH": "de",
    "PL": "pl",
    "NO": "no",
}


def detect_lang_from_request(request: Request) -> tuple[str, str]:
    country = (request.headers.get("cf-ipcountry") or "").strip().upper()
    if country in COUNTRY_TO_LANG:
        return country, COUNTRY_TO_LANG[country]
    # Fallback to Accept-Language if local dev without Cloudflare header
    al = (request.headers.get("accept-language") or "").lower()
    for code in ("it", "es", "fr", "de", "pl", "no", "en"):
        if al.startswith(code):
            return country or "XX", code
    return country or "XX", "en"


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
@app.get("/admin", response_class=HTMLResponse, include_in_schema=False)
async def serve_terminal(request: Request):
    country, lang = detect_lang_from_request(request)
    html = UI_HTML_PATH.read_text(encoding="utf-8")
    html = html.replace(
        '<html lang="it">',
        f'<html lang="{lang}" data-ip-lang="{lang}" data-ip-country="{country}">',
        1,
    )
    return HTMLResponse(html)


@app.get("/api/monetise/locale")
async def get_locale(request: Request):
    country, lang = detect_lang_from_request(request)
    return {"country": country, "lang": lang}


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
        for sec in (snap.get("earnings") or {}).get("sections", []):
            SECTION_GAIN_GAUGE.labels(section=sec["key"]).set(sec["realized_gain_eur"])
            SECTION_CYCLES_GAUGE.labels(section=sec["key"]).set(sec["cycles"])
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


@app.post("/api/monetise/wise/check-now")
async def check_wise_now():
    """Poll Wise live balances immediately so user doesn't wait 20s after making a swap on the Wise app."""
    await engine.refresh_market_rates(include_history=False)
    await engine.poll_wise_live_balances()
    det = await engine.detect_wise_real_changes()
    await engine.broadcast_snapshot()
    snap = await engine.get_portfolio_snapshot()
    return {"detection": det, "state": snap}


@app.post("/api/monetise/mission/reset", dependencies=[Depends(verify_admin)])
async def reset_guided_mission():
    assert engine.pool is not None
    await engine.poll_wise_live_balances()
    curr_map = {
        j["currency"]: round(float(j["amount"]), 4)
        for j in engine.market_state.get("wise_live_balances", [])
    }
    async with engine.pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE monetise_mission
            SET status = 'IDLE', current_currency = 'EUR', current_amount = 0.0,
                completed_steps = '[]'::jsonb, last_wise_snapshot = $1::jsonb,
                last_event_message = 'Missione azzerata — pronto per un nuovo piano.',
                updated_at = NOW()
            WHERE id = 1
            """,
            json.dumps(curr_map),
        )
    await engine.broadcast_snapshot()
    return await engine.get_portfolio_snapshot()


@app.post("/api/monetise/stocks/refresh")
async def refresh_stocks_now():
    assert engine.pool is not None
    await stocks.refresh_stock_quotes()
    await stocks.poll_trading212_positions(include_summary=True)
    det = await stocks.detect_t212_changes(engine.pool)
    await engine.broadcast_snapshot()
    snap = await engine.get_portfolio_snapshot()
    return {"detection": det, "state": snap}


@app.post("/api/monetise/stocks/auto-toggle", dependencies=[Depends(verify_admin)])
async def toggle_stock_auto_trade(body: StockAutoToggleRequest):
    assert engine.pool is not None
    await stocks.set_stock_auto_trade(engine.pool, body.enabled)
    if body.enabled:
        await stocks.run_t212_demo_autopilot(engine.pool, lot_eur=1.00, force=True)
    await engine.broadcast_snapshot()
    return await engine.get_portfolio_snapshot()


@app.post("/api/monetise/stocks/execute-now", dependencies=[Depends(verify_admin)])
async def execute_stock_order_now():
    assert engine.pool is not None
    await stocks.refresh_stock_quotes()
    await stocks.poll_trading212_positions(include_summary=False)
    res = await stocks.run_t212_demo_autopilot(engine.pool, lot_eur=1.00, force=True)
    await engine.broadcast_snapshot()
    snap = await engine.get_portfolio_snapshot()
    return {"execution": res, "state": snap}


@app.post("/api/monetise/stocks/confirm-buy", dependencies=[Depends(verify_admin)])
async def confirm_stock_buy(body: StockBuyRequest):
    assert engine.pool is not None
    try:
        await stocks.confirm_stock_buy(engine.pool, body.symbol, body.amount_eur)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await engine.broadcast_snapshot()
    return await engine.get_portfolio_snapshot()


@app.post("/api/monetise/stocks/confirm-sell", dependencies=[Depends(verify_admin)])
async def confirm_stock_sell():
    assert engine.pool is not None
    await stocks.confirm_stock_sell(engine.pool)
    await engine.broadcast_snapshot()
    return await engine.get_portfolio_snapshot()


@app.post("/api/monetise/stocks/reset", dependencies=[Depends(verify_admin)])
async def reset_stock_mission():
    assert engine.pool is not None
    await stocks.reset_stock_mission(engine.pool)
    await engine.broadcast_snapshot()
    return await engine.get_portfolio_snapshot()


@app.post("/api/monetise/bitcoin/refresh")
async def refresh_btc_now():
    assert engine.pool is not None
    await bitcoin.refresh_btc_market(include_history=False)
    await bitcoin.poll_kraken_balances()
    await engine.broadcast_snapshot()
    snap = await engine.get_portfolio_snapshot()
    return {"state": snap}


@app.post("/api/monetise/bitcoin/execute-now", dependencies=[Depends(verify_admin)])
async def execute_kraken_now():
    assert engine.pool is not None
    await bitcoin.refresh_btc_market(include_history=False)
    await bitcoin.poll_kraken_balances()
    res = await bitcoin.execute_kraken_order_now(engine.pool, lot_eur=1.00, force=True)
    await engine.broadcast_snapshot()
    snap = await engine.get_portfolio_snapshot()
    return {"execution": res, "state": snap}


@app.post("/api/monetise/bitcoin/confirm-buy", dependencies=[Depends(verify_admin)])
async def confirm_btc_buy(body: BtcBuyRequest):
    assert engine.pool is not None
    try:
        await bitcoin.confirm_btc_buy(engine.pool, body.amount_eur, auto=False, symbol=body.symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await engine.broadcast_snapshot()
    return await engine.get_portfolio_snapshot()


@app.post("/api/monetise/bitcoin/confirm-sell", dependencies=[Depends(verify_admin)])
async def confirm_btc_sell():
    assert engine.pool is not None
    await bitcoin.confirm_btc_sell(engine.pool, auto=False)
    await engine.broadcast_snapshot()
    return await engine.get_portfolio_snapshot()


@app.post("/api/monetise/bitcoin/auto-toggle", dependencies=[Depends(verify_admin)])
async def toggle_btc_auto_sim(body: StockAutoToggleRequest):
    assert engine.pool is not None
    await bitcoin.set_btc_auto_sim(engine.pool, body.enabled)
    if body.enabled:
        await bitcoin.run_btc_auto_sim_step(engine.pool, lot_eur=1.00)
    await engine.broadcast_snapshot()
    return await engine.get_portfolio_snapshot()


@app.post("/api/monetise/bitcoin/reset", dependencies=[Depends(verify_admin)])
async def reset_btc_mission():
    assert engine.pool is not None
    await bitcoin.reset_btc_mission(engine.pool)
    await engine.broadcast_snapshot()
    return await engine.get_portfolio_snapshot()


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


@app.get("/api/monetise/export/tax-csv", dependencies=[Depends(verify_admin)])
async def export_tax_csv():
    """Export all closed Monetise cycles from PostgreSQL as an Italian-tax-friendly CSV."""
    import csv
    import io

    assert engine.pool is not None
    async with engine.pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT closed_at, section, venue, asset, start_eur, exit_eur, gain_eur, note
            FROM monetise_cycle_history
            ORDER BY closed_at DESC
            """
        )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "closed_at_utc",
        "section",
        "venue",
        "asset",
        "start_eur",
        "exit_eur",
        "realized_gain_eur",
        "note",
    ])
    for r in rows:
        writer.writerow([
            r["closed_at"].isoformat() if r["closed_at"] else "",
            r["section"],
            r["venue"],
            r["asset"],
            f"{float(r['start_eur']):.4f}",
            f"{float(r['exit_eur']):.4f}",
            f"{float(r['gain_eur']):.4f}",
            r["note"] or "",
        ])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="monetise-tax-report.csv"',
            "Cache-Control": "no-store",
        },
    )
