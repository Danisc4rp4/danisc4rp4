import asyncio
import base64
import datetime as dt
import json
import logging
import math
import os
from typing import Any, Dict, List
try:
    from zoneinfo import ZoneInfo
except Exception:
    ZoneInfo = None  # type: ignore

import asyncpg
import httpx

logger = logging.getLogger("monetise.stocks")

from . import gemma_brain
from .news_sentiment import get_news_signal
from .trade_calc import (
    TRADE_REGION_BUDGET_PCT as REGION_BUDGET_PCT,
    can_open_additional_lot,
    compute_progress_pct,
    compute_rolling_drawdown_bar,
    compute_trade_entry_score as compute_entry_score,
    compute_trade_region_budgets as compute_region_budgets,
    compute_trade_target_sell_price,
    empirical_hit_stats as _empirical_hit_stats,
    evaluate_trade_exit,
    is_rebound_ready,
    is_sell_ready,
    load_strategy_params,
    percentile_rank as _percentile_rank,
)
from .quant_core import compute_target_sell_price, evaluate_trailing_take_profit

# Liquid EUR-denominated European blue-chip stocks (€0 commission & €0 FX fee on Trading 212 EUR Invest)
# Every t212 ticker verified against Trading 212 /equity/metadata/instruments
STOCK_UNIVERSE: List[Dict[str, str]] = [
    # Italia (EUR su Trading 212)
    {"symbol": "ENEL.MI", "t212": "ENL1d_EQ", "name": "Enel", "exchange": "Milano/Xetra", "sector": "Energia"},
    {"symbol": "ISP.MI", "t212": "IESd_EQ", "name": "Intesa Sanpaolo", "exchange": "Milano/Xetra", "sector": "Banche"},
    {"symbol": "STLAM.MI", "t212": "STLAPp_EQ", "name": "Stellantis", "exchange": "Milano/Parigi", "sector": "Auto"},
    {"symbol": "ENI.MI", "t212": "ENI_BE_EQ", "name": "Eni", "exchange": "Milano", "sector": "Energia"},
    {"symbol": "LDO.MI", "t212": "FMNBd_EQ", "name": "Leonardo", "exchange": "Milano/Xetra", "sector": "Difesa/Aero"},
    # Xetra (Francoforte)
    {"symbol": "SAP.DE", "t212": "SAPd_EQ", "name": "SAP", "exchange": "Francoforte", "sector": "Tech"},
    {"symbol": "SIE.DE", "t212": "SIEd_EQ", "name": "Siemens", "exchange": "Francoforte", "sector": "Industria"},
    {"symbol": "ALV.DE", "t212": "ALVd_EQ", "name": "Allianz", "exchange": "Francoforte", "sector": "Assicurazioni"},
    {"symbol": "DTE.DE", "t212": "DTEd_EQ", "name": "Deutsche Telekom", "exchange": "Francoforte", "sector": "Telecom"},
    {"symbol": "IFX.DE", "t212": "IFXd_EQ", "name": "Infineon", "exchange": "Francoforte", "sector": "Semiconduttori"},
    {"symbol": "MBG.DE", "t212": "DAId_EQ", "name": "Mercedes-Benz", "exchange": "Francoforte", "sector": "Auto"},
    {"symbol": "BMW.DE", "t212": "BMWd_EQ", "name": "BMW", "exchange": "Francoforte", "sector": "Auto"},
    {"symbol": "ADS.DE", "t212": "ADSd_EQ", "name": "Adidas", "exchange": "Francoforte", "sector": "Consumi"},
    {"symbol": "BAS.DE", "t212": "BASd_EQ", "name": "BASF", "exchange": "Francoforte", "sector": "Chimica"},
    {"symbol": "MUV2.DE", "t212": "MUV2d_EQ", "name": "Munich Re", "exchange": "Francoforte", "sector": "Assicurazioni"},
    # Euronext Parigi
    {"symbol": "MC.PA", "t212": "MCp_EQ", "name": "LVMH", "exchange": "Parigi", "sector": "Lusso"},
    {"symbol": "AIR.PA", "t212": "AIRp_EQ", "name": "Airbus", "exchange": "Parigi", "sector": "Aerospazio"},
    {"symbol": "TTE.PA", "t212": "FPp_EQ", "name": "TotalEnergies", "exchange": "Parigi", "sector": "Energia"},
    {"symbol": "BNP.PA", "t212": "BNPp_EQ", "name": "BNP Paribas", "exchange": "Parigi", "sector": "Banche"},
    {"symbol": "SU.PA", "t212": "SUp_EQ", "name": "Schneider Electric", "exchange": "Parigi", "sector": "Industria"},
    {"symbol": "OR.PA", "t212": "ORp_EQ", "name": "L'Oréal", "exchange": "Parigi", "sector": "Consumi"},
    {"symbol": "SAN.PA", "t212": "SANp_EQ", "name": "Sanofi", "exchange": "Parigi", "sector": "Pharma"},
    {"symbol": "AI.PA", "t212": "AIp_EQ", "name": "Air Liquide", "exchange": "Parigi", "sector": "Industria"},
    # Euronext Amsterdam
    {"symbol": "ASML.AS", "t212": "ASMLa_EQ", "name": "ASML", "exchange": "Amsterdam", "sector": "Semiconduttori"},
    {"symbol": "ADYEN.AS", "t212": "ADYENa_EQ", "name": "Adyen", "exchange": "Amsterdam", "sector": "Fintech"},
    {"symbol": "INGA.AS", "t212": "INGAa_EQ", "name": "ING Groep", "exchange": "Amsterdam", "sector": "Banche"},
]

COMMODITIES_UNIVERSE: List[Dict[str, str]] = [
    {"symbol": "PPFB.DE", "t212": "IGLDd_EQ", "name": "Oro Fisico (iShares)", "exchange": "Francoforte", "sector": "Oro"},
    {"symbol": "4GLD.DE", "t212": "4GLDd_EQ", "name": "Oro Fisico (Xetra)", "exchange": "Francoforte", "sector": "Oro"},
    {"symbol": "SGLD.MI", "t212": "SGLDm_EQ", "name": "Oro Fisico (Invesco)", "exchange": "Milano", "sector": "Oro"},
    {"symbol": "PHAG.MI", "t212": "PHAGa_EQ", "name": "Argento Fisico", "exchange": "Amsterdam", "sector": "Argento"},
    {"symbol": "COPA.MI", "t212": "COPAPp_EQ", "name": "Rame (WisdomTree)", "exchange": "Parigi", "sector": "Metalli"},
    {"symbol": "CRUD.MI", "t212": "ECRDm_EQ", "name": "Petrolio WTI", "exchange": "Milano", "sector": "Energia"},
    {"symbol": "AIGI.MI", "t212": "EIMTm_EQ", "name": "Metalli Industriali", "exchange": "Milano", "sector": "Metalli"},
    {"symbol": "NGAS.MI", "t212": "NGASPp_EQ", "name": "Gas Naturale", "exchange": "Parigi", "sector": "Energia"},
]

ETFS_UNIVERSE: List[Dict[str, str]] = [
    {"symbol": "SPYL.DE", "t212": "SPYLa_EQ", "name": "S&P 500 (SPDR)", "exchange": "Amsterdam", "sector": "USA"},
    {"symbol": "QDVE.DE", "t212": "QDVEd_EQ", "name": "S&P 500 Tech USA", "exchange": "Francoforte", "sector": "Tech"},
    {"symbol": "XNAS.DE", "t212": "XNASd_EQ", "name": "Nasdaq 100", "exchange": "Francoforte", "sector": "Tech"},
    {"symbol": "SWDA.MI", "t212": "EUNLd_EQ", "name": "MSCI World", "exchange": "Francoforte", "sector": "Globale"},
    {"symbol": "IS3N.DE", "t212": "IS3Nd_EQ", "name": "Mercati Emergenti", "exchange": "Francoforte", "sector": "Emergenti"},
    {"symbol": "SMH.MI", "t212": "SMHm_EQ", "name": "Semiconduttori", "exchange": "Milano", "sector": "Tech"},
    {"symbol": "DFEN.DE", "t212": "DFENd_EQ", "name": "Difesa & Aerospazio", "exchange": "Francoforte", "sector": "Difesa"},
    {"symbol": "EXV1.DE", "t212": "EXV1d_EQ", "name": "Banche Europa", "exchange": "Francoforte", "sector": "Banche"},
    {"symbol": "INRG.MI", "t212": "IQQHd_EQ", "name": "Energia Pulita", "exchange": "Francoforte", "sector": "Energia"},
    {"symbol": "EXSA.DE", "t212": "EXSAd_EQ", "name": "STOXX Europe 600", "exchange": "Francoforte", "sector": "Europa"},
    {"symbol": "WTAI.MI", "t212": "WTAIm_EQ", "name": "Intelligenza Artificiale", "exchange": "Milano", "sector": "AI"},
    # Asia non-Cina (EUR · 0% cambio)
    {"symbol": "QDV5.DE", "t212": "QDV5d_EQ", "name": "India (MSCI India)", "exchange": "Francoforte", "sector": "Asia"},
    {"symbol": "XDJP.DE", "t212": "XDJPd_EQ", "name": "Giappone (Nikkei 225)", "exchange": "Francoforte", "sector": "Asia"},
]

CHINA_ETFS_UNIVERSE: List[Dict[str, str]] = [
    {"symbol": "ICGA.DE", "t212": "ICGAd_EQ", "name": "Cina (MSCI China)", "exchange": "Francoforte", "sector": "Cina"},
    {"symbol": "XCHA.DE", "t212": "XCHAd_EQ", "name": "Cina CSI 300", "exchange": "Francoforte", "sector": "Cina"},
]

US_STOCKS_UNIVERSE: List[Dict[str, str]] = [
    {"symbol": "AAPL", "t212": "AAPL_US_EQ", "name": "Apple", "exchange": "NASDAQ", "sector": "Tech"},
    {"symbol": "NVDA", "t212": "NVDA_US_EQ", "name": "NVIDIA", "exchange": "NASDAQ", "sector": "AI/Chip"},
    {"symbol": "MSFT", "t212": "MSFT_US_EQ", "name": "Microsoft", "exchange": "NASDAQ", "sector": "Tech"},
    {"symbol": "AMZN", "t212": "AMZN_US_EQ", "name": "Amazon", "exchange": "NASDAQ", "sector": "Tech"},
    {"symbol": "GOOGL", "t212": "GOOGL_US_EQ", "name": "Alphabet", "exchange": "NASDAQ", "sector": "Tech"},
    {"symbol": "META", "t212": "FB_US_EQ", "name": "Meta", "exchange": "NASDAQ", "sector": "Tech"},
    {"symbol": "TSLA", "t212": "TSLA_US_EQ", "name": "Tesla", "exchange": "NASDAQ", "sector": "Auto/AI"},
    {"symbol": "AMD", "t212": "AMD_US_EQ", "name": "AMD", "exchange": "NASDAQ", "sector": "Chip"},
    {"symbol": "PLTR", "t212": "PLTR_US_EQ", "name": "Palantir", "exchange": "NASDAQ", "sector": "AI"},
    {"symbol": "KO", "t212": "KO_US_EQ", "name": "Coca-Cola", "exchange": "NYSE", "sector": "Consumi"},
    {"symbol": "INTC", "t212": "INTC_US_EQ", "name": "Intel", "exchange": "NASDAQ", "sector": "Chip"},
    {"symbol": "UBER", "t212": "UBER_US_EQ", "name": "Uber", "exchange": "NYSE", "sector": "Tech"},
    {"symbol": "PYPL", "t212": "PYPL_US_EQ", "name": "PayPal", "exchange": "NASDAQ", "sector": "Fintech"},
    {"symbol": "DIS", "t212": "DIS_US_EQ", "name": "Disney", "exchange": "NYSE", "sector": "Media"},
    {"symbol": "F", "t212": "F_US_EQ", "name": "Ford", "exchange": "NYSE", "sector": "Auto"},
    {"symbol": "BAC", "t212": "BAC_US_EQ", "name": "Bank of America", "exchange": "NYSE", "sector": "Banche"},
]

CHINA_STOCKS_UNIVERSE: List[Dict[str, str]] = [
    # ADR Cina (NYSE / NASDAQ · USD · 15:30–22:00 CET)
    {"symbol": "BABA", "t212": "BABA_US_EQ", "name": "Alibaba", "exchange": "NYSE", "sector": "Cina/Tech"},
    {"symbol": "PDD", "t212": "PDD_US_EQ", "name": "PDD / Temu", "exchange": "NASDAQ", "sector": "Cina/Tech"},
    {"symbol": "JD", "t212": "JD_US_EQ", "name": "JD.com", "exchange": "NASDAQ", "sector": "Cina/Tech"},
    {"symbol": "BIDU", "t212": "BIDU_US_EQ", "name": "Baidu", "exchange": "NASDAQ", "sector": "Cina/AI"},
    {"symbol": "NIO", "t212": "NIO_US_EQ", "name": "NIO", "exchange": "NYSE", "sector": "Cina/Auto"},
]

for _item in STOCK_UNIVERSE:
    _item.setdefault("category", "stocks")
    _item.setdefault("currency", "EUR")
for _item in COMMODITIES_UNIVERSE:
    _item.setdefault("category", "commodities")
    _item.setdefault("currency", "EUR")
for _item in ETFS_UNIVERSE:
    _item.setdefault("category", "etfs")
    _item.setdefault("currency", "EUR")
for _item in CHINA_ETFS_UNIVERSE:
    _item.setdefault("category", "china_etfs")
    _item.setdefault("currency", "EUR")
for _item in US_STOCKS_UNIVERSE:
    _item.setdefault("category", "us_stocks")
    _item.setdefault("currency", "USD")
for _item in CHINA_STOCKS_UNIVERSE:
    _item.setdefault("category", "china")
    _item.setdefault("currency", "USD")

ALL_T212_UNIVERSE: List[Dict[str, str]] = (
    STOCK_UNIVERSE
    + COMMODITIES_UNIVERSE
    + ETFS_UNIVERSE
    + CHINA_ETFS_UNIVERSE
    + US_STOCKS_UNIVERSE
    + CHINA_STOCKS_UNIVERSE
)
STOCK_MAP: Dict[str, Dict[str, str]] = {s["symbol"]: s for s in ALL_T212_UNIVERSE}

T212_CATEGORIES: Dict[str, Dict[str, Any]] = {
    "stocks": {
        "label": "Azioni EU",
        "region": "eu",
        "max_slots": 5,
        "max_total_slots": 5,
        "park_pct": 1.0,
        "fx_fee_pct": 0.0,
        "qty_prec": 2,
    },
    "commodities": {
        "label": "Materie Prime (ETC EUR)",
        "region": "eu",
        "max_slots": 5,
        "max_total_slots": 5,
        "park_pct": 1.0,
        "fx_fee_pct": 0.0,
        "qty_prec": 2,
    },
    "etfs": {
        "label": "ETF EUR",
        "region": "eu",
        "max_slots": 5,
        "max_total_slots": 5,
        "park_pct": 1.0,
        "fx_fee_pct": 0.0,
        "qty_prec": 2,
    },
    "us_stocks": {
        "label": "Azioni USA (15:30–22:00)",
        "region": "usa",
        "max_slots": 5,
        "max_total_slots": 5,
        "park_pct": 1.0,
        "fx_fee_pct": 0.15,
        "qty_prec": 4,
    },
    "china": {
        "label": "Azioni Cina (ADR · 15:30–22:00)",
        "region": "china",
        "max_slots": 5,
        "max_total_slots": 5,
        "park_pct": 1.0,
        "fx_fee_pct": 0.15,
        "qty_prec": 4,
    },
    "china_etfs": {
        "label": "ETF Cina (EUR · 09:00–17:30)",
        "region": "china",
        "max_slots": 5,
        "max_total_slots": 5,
        "park_pct": 1.0,
        "fx_fee_pct": 0.0,
        "qty_prec": 2,
    },
}

TRADING212_CREDS = (
    os.getenv("TRADING212_CREDS", "").strip()
    or os.getenv("TRADING212_API_KEY", "").strip()
)
TRADING212_ENV = os.getenv("TRADING212_ENV", "live").strip().lower()
MAX_STOCK_ORDER_EUR = 4.00  # Strict hard safety cap per real Trading 212 order
MAX_STOCK_SLOTS = 5         # Up to 5 active parallel positions per Trading 212 section
MAX_STOCK_TOTAL_SLOTS = 5   # Hard total cap including parked recovery positions (never sell at a loss!)
STOCK_PARK_THRESHOLD_PCT = 1.0  # Below -1.0%: park slot in recovery & unlock a slot for another dip stock
TRADING212_BASE = (
    "https://live.trading212.com/api/v0"
    if TRADING212_ENV == "live"
    else "https://demo.trading212.com/api/v0"
)

stock_market_state: Dict[str, Any] = {
    "quotes": {},
    "updated_at": None,
    "source": "Yahoo Finance Live (EU + USA + ETF + Materie Prime · 90g)",
    "eur_usd_rate": 1.08,
    "t212_connected": False,
    "t212_last_poll_ok": False,
    "t212_env": TRADING212_ENV,
    "t212_positions": [],
    "t212_cash_eur": None,
    "t212_total_eur": None,
    "t212_realized_pnl_eur": None,
    "slot_peaks": {},           # symbol -> drop_start_eur (start of current consecutive drop in profit)
    "slot_last_net": {},        # symbol -> previous tick exact_net_eur for consecutive drop detection
    "open_lots": [],            # independent open lots from monetise_lots (venue='t212')
    "last_auto_attempt_ts": 0.0,
    "last_order_error": "",
    "bad_tickers": set(),       # tickers that returned 400 invalid ticker on T212
    "recently_sold_ts": {},     # symbol -> unix ts (prevents duplicate sell/log while T212 settles)
}


def _rome_now() -> dt.datetime:
    if ZoneInfo is not None:
        try:
            return dt.datetime.now(ZoneInfo("Europe/Rome"))
        except Exception:
            pass
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=1)))


def _easter_sunday(year: int) -> dt.date:
    """Anonymous Gregorian algorithm (Meeus/Jones/Butcher) for Easter Sunday."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return dt.date(year, month, day)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    """Return the n-th `weekday` (0=Mon..6=Sun) of `month` in `year` (or last if n == -1)."""
    if n == -1:
        nxt = dt.date(year + (1 if month == 12 else 0), 1 if month == 12 else month + 1, 1)
        d = nxt - dt.timedelta(days=1)
        while d.weekday() != weekday:
            d -= dt.timedelta(days=1)
        return d
    d = dt.date(year, month, 1)
    while d.weekday() != weekday:
        d += dt.timedelta(days=1)
    return d + dt.timedelta(weeks=n - 1)


def _observed_us(d: dt.date) -> dt.date:
    if d.weekday() == 5:
        return d - dt.timedelta(days=1)
    if d.weekday() == 6:
        return d + dt.timedelta(days=1)
    return d


def get_market_holiday_name(market: str, day: dt.date) -> str | None:
    """Return holiday name (IT) if `day` is a full exchange holiday for `market` ('eu' or 'us')."""
    y = day.year
    easter = _easter_sunday(y)
    good_friday = easter - dt.timedelta(days=2)
    easter_monday = easter + dt.timedelta(days=1)
    if market == "eu":
        eu_holidays = {
            dt.date(y, 1, 1): "Capodanno",
            good_friday: "Venerdì Santo",
            easter_monday: "Pasquetta",
            dt.date(y, 5, 1): "Festa dei Lavoratori",
            dt.date(y, 12, 24): "Vigilia di Natale",
            dt.date(y, 12, 25): "Natale",
            dt.date(y, 12, 26): "Santo Stefano",
            dt.date(y, 12, 31): "San Silvestro",
        }
        return eu_holidays.get(day)
    if market == "us":
        us_holidays = {
            _observed_us(dt.date(y, 1, 1)): "Capodanno (USA)",
            _nth_weekday(y, 1, 0, 3): "MLK Day (USA)",
            _nth_weekday(y, 2, 0, 3): "Presidents' Day (USA)",
            good_friday: "Venerdì Santo (USA)",
            _nth_weekday(y, 5, 0, -1): "Memorial Day (USA)",
            _observed_us(dt.date(y, 6, 19)): "Juneteenth (USA)",
            _observed_us(dt.date(y, 7, 4)): "Independence Day (USA)",
            _nth_weekday(y, 9, 0, 1): "Labor Day (USA)",
            _nth_weekday(y, 11, 3, 4): "Thanksgiving (USA)",
            _observed_us(dt.date(y, 12, 25)): "Natale (USA)",
        }
        return us_holidays.get(day)
    return None


def _us_early_close_minute(day: dt.date) -> int:
    """NYSE/NASDAQ close at 19:00 CET (13:00 ET) on Christmas Eve & day after Thanksgiving."""
    thanksgiving = _nth_weekday(day.year, 11, 3, 4)
    if day in (dt.date(day.year, 12, 24), thanksgiving + dt.timedelta(days=1)):
        return 19 * 60
    return 22 * 60


def is_market_open(category: str, now_rome: dt.datetime | None = None) -> bool:
    """Return True if the exchange for `category` is currently open (Europe/Rome local time, weekdays & holidays)."""
    if category == "crypto":
        return True
    now = now_rome or _rome_now()
    if now.weekday() >= 5:  # Saturday / Sunday
        return False
    today = now.date()
    hm = now.hour * 60 + now.minute
    if category in ("us_stocks", "china"):
        if get_market_holiday_name("us", today):
            return False
        return (15 * 60 + 30) <= hm < _us_early_close_minute(today)
    # EU exchanges (Milano, Xetra, Parigi, Amsterdam): Lun-Ven 09:00 - 17:30 CET/CEST (excl. EU holidays)
    if get_market_holiday_name("eu", today):
        return False
    return (9 * 60) <= hm < (17 * 60 + 30)


def get_market_hours_summary(now_rome: dt.datetime | None = None) -> Dict[str, Any]:
    now = now_rome or _rome_now()
    today = now.date()
    days_it = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]
    is_weekend = now.weekday() >= 5
    eu_holiday = get_market_holiday_name("eu", today)
    us_holiday = get_market_holiday_name("us", today)
    us_close_m = _us_early_close_minute(today)
    us_close_str = f"{us_close_m // 60:02d}:{us_close_m % 60:02d}"

    eu_open = is_market_open("stocks", now)
    us_open = is_market_open("us_stocks", now)
    china_etf_open = is_market_open("china_etfs", now)
    china_adr_open = is_market_open("china", now)
    china_open = china_etf_open or china_adr_open

    eu_reason = "Fine settimana" if is_weekend else (f"Festivo: {eu_holiday}" if eu_holiday else "")
    us_reason = (
        "Fine settimana"
        if is_weekend
        else (
            f"Festivo: {us_holiday}"
            if us_holiday
            else (f"Chiusura anticipata {us_close_str}" if us_close_m < 22 * 60 else "")
        )
    )
    day_type = "Fine settimana" if is_weekend else ("Festivo" if (eu_holiday or us_holiday) else "Feriale")

    return {
        "rome_time": f"{days_it[now.weekday()]} {now.strftime('%H:%M')} (ora italiana)",
        "day_type": day_type,
        "is_weekend": is_weekend,
        "eu_holiday": eu_holiday or "",
        "us_holiday": us_holiday or "",
        "eu_reason": eu_reason,
        "us_reason": us_reason,
        "us_close_time": us_close_str,
        "eu_open": eu_open,
        "us_open": us_open,
        "china_etf_open": china_etf_open,
        "china_adr_open": china_adr_open,
        "china_open": china_open,
        "crypto_open": True,
        "summary": (
            f"{days_it[now.weekday()]} {now.strftime('%H:%M')} (IT · {day_type}) · "
            f"Borse EU (Lun–Ven 09:00-17:30): {'APERTE' if eu_open else 'CHIUSE'} · "
            f"Wall Street USA (Lun–Ven 15:30-{us_close_str}): {'APERTA' if us_open else 'CHIUSA'} · "
            f"Cina (ETF 09:00-17:30 / ADR 15:30-{us_close_str}): {'APERTA' if china_open else 'CHIUSA'} · "
            f"Crypto: APERTE 24/7 (anche festivi)"
        ),
    }


def _t212_auth_header() -> str | None:
    if not TRADING212_CREDS:
        return None
    if ":" in TRADING212_CREDS:
        b64 = base64.b64encode(TRADING212_CREDS.encode("utf-8")).decode("utf-8")
        return f"Basic {b64}"
    return TRADING212_CREDS


T212_TICKER_ALIASES: Dict[str, str] = {
    "STLAP": "STLAM.MI",
    "STLA": "STLAM.MI",
}


def _match_t212_ticker(t212_ticker: str) -> Dict[str, str]:
    raw = str(t212_ticker or "").strip()
    for s in ALL_T212_UNIVERSE:
        if s["t212"] == raw:
            return s
    prefix = raw.split("_")[0]
    upper_prefix = prefix.upper()
    stripped = prefix[:-1].upper() if len(prefix) > 2 and prefix[-1].islower() else upper_prefix
    if stripped in T212_TICKER_ALIASES:
        return STOCK_MAP[T212_TICKER_ALIASES[stripped]]
    if upper_prefix in T212_TICKER_ALIASES:
        return STOCK_MAP[T212_TICKER_ALIASES[upper_prefix]]
    for s in ALL_T212_UNIVERSE:
        sym_base = s["symbol"].split(".")[0].upper()
        if sym_base in (upper_prefix, stripped):
            return s
    cat = "us_stocks" if raw.endswith("_US_EQ") else "stocks"
    ccy = "USD" if raw.endswith("_US_EQ") else "EUR"
    return {"symbol": raw, "t212": raw, "name": stripped or raw, "exchange": "Trading 212", "sector": "Azioni", "category": cat, "currency": ccy}


async def init_stock_tables(conn: asyncpg.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS monetise_stock_mission (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            status TEXT NOT NULL DEFAULT 'IDLE',
            symbol TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL DEFAULT '',
            shares DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            entry_price_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            initial_eur DOUBLE PRECISION NOT NULL DEFAULT 1.00,
            goal_eur DOUBLE PRECISION NOT NULL DEFAULT 1.01,
            started_at TIMESTAMPTZ,
            completed_steps_json TEXT NOT NULL DEFAULT '[]',
            recalc_count INTEGER NOT NULL DEFAULT 0,
            recalc_reason TEXT NOT NULL DEFAULT '',
            last_t212_snapshot_json TEXT NOT NULL DEFAULT '{}',
            last_event_message TEXT NOT NULL DEFAULT '',
            completed_missions_count INTEGER NOT NULL DEFAULT 0,
            total_realized_gain_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )
    await conn.execute(
        "INSERT INTO monetise_stock_mission (id) VALUES (1) ON CONFLICT (id) DO NOTHING"
    )
    await conn.execute(
        "ALTER TABLE monetise_stock_mission ADD COLUMN IF NOT EXISTS auto_trade_enabled BOOLEAN NOT NULL DEFAULT TRUE"
    )
    await conn.execute(
        "ALTER TABLE monetise_stock_mission ADD COLUMN IF NOT EXISTS t212_ticker TEXT NOT NULL DEFAULT ''"
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS monetise_slot_peaks (
            section TEXT NOT NULL,
            symbol TEXT NOT NULL,
            peak_net_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (section, symbol)
        );
        """
    )
    rows = await conn.fetch("SELECT symbol, peak_net_eur FROM monetise_slot_peaks WHERE section = 'stocks'")
    stock_market_state["slot_peaks"] = {r["symbol"]: float(r["peak_net_eur"]) for r in rows}
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS monetise_lots (
            id SERIAL PRIMARY KEY,
            venue TEXT NOT NULL,
            category TEXT NOT NULL,
            symbol TEXT NOT NULL,
            t212_ticker TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL DEFAULT '',
            qty DOUBLE PRECISION NOT NULL,
            entry_price_eur DOUBLE PRECISION NOT NULL,
            cost_eur DOUBLE PRECISION NOT NULL,
            peak_net_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            status TEXT NOT NULL DEFAULT 'OPEN',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            closed_at TIMESTAMPTZ
        );
        """
    )
    lot_rows = await conn.fetch("SELECT * FROM monetise_lots WHERE venue = 't212' AND status = 'OPEN' ORDER BY id ASC")
    stock_market_state["open_lots"] = [dict(r) for r in lot_rows]


async def _save_slot_peak(pool: asyncpg.Pool, symbol: str, peak_eur: float) -> None:
    stock_market_state["slot_peaks"][symbol] = peak_eur
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO monetise_slot_peaks (section, symbol, peak_net_eur, updated_at)
            VALUES ('stocks', $1, $2, NOW())
            ON CONFLICT (section, symbol) DO UPDATE SET peak_net_eur = $2, updated_at = NOW()
            """,
            symbol, float(peak_eur),
        )


async def _clear_slot_peak(pool: asyncpg.Pool, symbol: str) -> None:
    stock_market_state["slot_peaks"].pop(symbol, None)
    stock_market_state["slot_last_net"].pop(symbol, None)
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM monetise_slot_peaks WHERE section = 'stocks' AND symbol = $1", symbol)


async def fetch_single_stock(client: httpx.AsyncClient, meta_info: Dict[str, str]) -> Dict[str, Any] | None:
    symbol = meta_info["symbol"]
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=3mo&interval=1d"
    try:
        r = await client.get(url)
        if r.status_code != 200:
            return None
        data = r.json()
        res_list = data.get("chart", {}).get("result") or []
        if not res_list:
            return None
        res = res_list[0]
        meta = res.get("meta", {})
        closes_raw = (res.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
        closes = [round(float(c), 4) for c in closes_raw if c is not None and float(c) > 0]
        price = float(meta.get("regularMarketPrice") or (closes[-1] if closes else 0.0))
        if price <= 0:
            return None
        if len(closes) >= 2:
            # Yahoo's `chartPreviousClose` is 3 MONTHS ago! Use yesterday's actual daily close instead.
            prev_close = closes[-2] if abs(closes[-1] - price) / max(price, 1e-9) < 0.002 else closes[-1]
        else:
            prev_close = float(meta.get("previousClose") or price)
        change_pct = ((price - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
        high_90d = max(closes + [price]) if closes else price
        low_90d = min(closes + [price]) if closes else price
        sma20 = sum(closes[-20:]) / len(closes[-20:]) if closes else price
        pct_rank = _percentile_rank(closes, price)
        return {
            "symbol": symbol,
            "t212": meta_info["t212"],
            "name": meta_info["name"],
            "exchange": meta_info["exchange"],
            "sector": meta_info["sector"],
            "currency": meta.get("currency", "EUR"),
            "price": round(price, 4),
            "prev_close": round(prev_close, 4),
            "change_pct": round(change_pct, 2),
            "high_90d": round(high_90d, 4),
            "low_90d": round(low_90d, 4),
            "sma20": round(sma20, 4),
            "percentile_90d": pct_rank,
            "history": closes[-65:],
        }
    except Exception:
        return None


async def refresh_stock_quotes() -> None:
    headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}
    sem = asyncio.Semaphore(10)

    async def _bounded(client: httpx.AsyncClient, item: Dict[str, str]):
        async with sem:
            return await fetch_single_stock(client, item)

    async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
        results = await asyncio.gather(*[_bounded(client, item) for item in ALL_T212_UNIVERSE], return_exceptions=True)

    updated = 0
    for item in results:
        if isinstance(item, dict) and item.get("symbol"):
            stock_market_state["quotes"][item["symbol"]] = item
            updated += 1
    if updated > 0:
        stock_market_state["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()


async def poll_trading212_positions(include_summary: bool = False, pool: asyncpg.Pool | None = None) -> None:
    """Sync with Trading 212 API (Live or Demo), respecting rate limits & auto-reconciling realizedProfitLoss."""
    stock_market_state["t212_last_poll_ok"] = False
    auth_hdr = _t212_auth_header()
    if not auth_hdr:
        stock_market_state["t212_connected"] = False
        return
    try:
        async with httpx.AsyncClient(
            timeout=8.0,
            headers={"Authorization": auth_hdr, "Accept": "application/json"},
        ) as client:
            r_port = await client.get(f"{TRADING212_BASE}/equity/portfolio")
            if r_port.status_code == 200:
                positions = r_port.json() if isinstance(r_port.json(), list) else []
                stock_market_state["t212_connected"] = True
                stock_market_state["t212_last_poll_ok"] = True
                stock_market_state["t212_positions"] = positions
            elif r_port.status_code == 429:
                pass
            else:
                stock_market_state["t212_connected"] = False

            if include_summary:
                r_sum = await client.get(f"{TRADING212_BASE}/equity/account/summary")
                if r_sum.status_code == 200:
                    sdata = r_sum.json()
                    stock_market_state["t212_connected"] = True
                    stock_market_state["t212_cash_eur"] = round(
                        float((sdata.get("cash") or {}).get("availableToTrade", 0.0)), 2
                    )
                    stock_market_state["t212_total_eur"] = round(float(sdata.get("totalValue", 0.0)), 2)
                    inv = sdata.get("investments") or {}
                    if "realizedProfitLoss" in inv and inv["realizedProfitLoss"] is not None:
                        real_pnl = round(float(inv["realizedProfitLoss"]), 2)
                        stock_market_state["t212_realized_pnl_eur"] = real_pnl
                        # Auto-reconcile DB realized gain with Trading 212's official realizedProfitLoss!
                        if pool is not None and TRADING212_ENV == "live":
                            async with pool.acquire() as conn:
                                await conn.execute(
                                    "UPDATE monetise_stock_mission SET total_realized_gain_eur = $1 WHERE id = 1",
                                    real_pnl,
                                )
    except Exception:
        pass


async def place_t212_market_order(t212_ticker: str, quantity: float, default_prec: int = 2) -> Dict[str, Any]:
    """Execute a market order on Trading 212 (Live or Demo), auto-adapting to exact instrument quantity precision."""
    auth_hdr = _t212_auth_header()
    if not auth_hdr:
        return {"ok": False, "error": "Credenziali Trading 212 non configurate."}
    headers = {
        "Authorization": auth_hdr,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    def _fmt_qty(q: float, prec: int) -> float:
        factor = 10 ** prec
        if q >= 0:
            return math.ceil(q * factor) / factor
        # For full-position SELL orders, preserve exact broker quantity (up to 8 decimals)
        # so we never leave sub-€1.00 dust that triggers Trading 212 `min-opened-position-exceeded`!
        if prec >= 8:
            return -round(abs(q), 8)
        return -math.floor(abs(q) * factor) / factor

    prec = 8 if float(quantity) < 0 else default_prec
    try:
        async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
            for _attempt in range(2):
                payload = {"ticker": t212_ticker, "quantity": _fmt_qty(float(quantity), prec)}
                r = await client.post(f"{TRADING212_BASE}/equity/orders/market", json=payload)
                if r.status_code in (200, 201):
                    stock_market_state["last_order_error"] = ""
                    return {"ok": True, "order": r.json(), "executed_qty": payload["quantity"]}
                err_txt = r.text[:220]
                if "invalid quantity precision" in err_txt and _attempt == 0:
                    digits = [int(tok) for tok in err_txt.replace('"', " ").split() if tok.isdigit()]
                    if digits and 0 <= digits[-1] <= 6:
                        prec = digits[-1]
                        continue
                if "instrument" in err_txt.lower() or "ticker" in err_txt.lower():
                    stock_market_state["bad_tickers"].add(t212_ticker)
                stock_market_state["last_order_error"] = f"HTTP {r.status_code}: {err_txt}"
                return {"ok": False, "status_code": r.status_code, "error": err_txt}
    except Exception as exc:
        stock_market_state["last_order_error"] = str(exc)
        return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": "Ordine non eseguito"}


async def detect_t212_changes(pool: asyncpg.Pool) -> Dict[str, Any]:
    """Sync DB primary mission snapshot with confirmed HTTP 200 Trading 212 portfolio."""
    if not stock_market_state.get("t212_connected") or not stock_market_state.get("t212_last_poll_ok"):
        return {"detected": False}
    positions = stock_market_state.get("t212_positions") or []
    curr_map: Dict[str, Dict[str, float]] = {}
    for p in positions:
        ticker = str(p.get("ticker", ""))
        qty = float(p.get("quantity", 0.0))
        avg_p = float(p.get("averagePrice", 0.0))
        cur_p = float(p.get("currentPrice", avg_p))
        if qty > 0:
            curr_map[ticker] = {
                "quantity": round(qty, 6),
                "averagePrice": round(avg_p, 4),
                "currentPrice": round(cur_p, 4),
            }

    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE monetise_stock_mission SET last_t212_snapshot_json = $1, updated_at = NOW() WHERE id = 1",
            json.dumps(curr_map),
        )
        # Reconcile independent lots in `monetise_lots` with live Trading 212 portfolio
        eur_usd = max(0.5, float(stock_market_state.get("eur_usd_rate") or 1.08))
        open_rows = await conn.fetch("SELECT * FROM monetise_lots WHERE venue = 't212' AND status = 'OPEN' ORDER BY id ASC")
        by_sym: Dict[str, List[Dict[str, Any]]] = {}
        for r in open_rows:
            by_sym.setdefault(r["symbol"], []).append(dict(r))

        live_syms: set[str] = set()
        for p in positions:
            qty = float(p.get("quantity") or 0.0)
            if qty <= 0:
                continue
            t212_ticker = str(p.get("ticker") or "")
            meta = _match_t212_ticker(t212_ticker)
            sym = meta["symbol"]
            live_syms.add(sym)
            if sym not in by_sym:
                is_usd = (meta.get("currency") == "USD") or t212_ticker.endswith("_US_EQ")
                raw_avg = float(p.get("averagePrice") or 0.0)
                avg_eur = (raw_avg / eur_usd) if is_usd else raw_avg
                cost_eur = round(qty * avg_eur, 2) if avg_eur > 0 else 1.00
                await conn.execute(
                    """
                    INSERT INTO monetise_lots (venue, category, symbol, t212_ticker, name, qty, entry_price_eur, cost_eur, peak_net_eur, status)
                    VALUES ('t212', $1, $2, $3, $4, $5, $6, $7, 0.0, 'OPEN')
                    """,
                    meta.get("category", "stocks"), sym, t212_ticker, meta["name"],
                    round(qty, 8), round(avg_eur, 6), cost_eur,
                )
        # Close any DB lot whose symbol vanished completely from Trading 212
        for sym, lots in by_sym.items():
            if sym not in live_syms:
                await conn.execute(
                    "UPDATE monetise_lots SET status = 'CLOSED', closed_at = NOW() WHERE venue = 't212' AND symbol = $1 AND status = 'OPEN'",
                    sym,
                )
        refreshed = await conn.fetch("SELECT * FROM monetise_lots WHERE venue = 't212' AND status = 'OPEN' ORDER BY id ASC")
        stock_market_state["open_lots"] = [dict(r) for r in refreshed]
    return {"detected": False}


def _score_buy_candidates(
    lot_eur: float,
    exclude_symbols: set[str] | None = None,
    category: str = "stocks",
    existing_entries: Dict[str, List[float]] | None = None,
) -> List[Dict[str, Any]]:
    cat_cfg = T212_CATEGORIES.get(category, T212_CATEGORIES["stocks"])
    lot = max(1.00, round(float(lot_eur), 2))
    fx_fee_pct = float(cat_cfg["fx_fee_pct"])
    qty_prec = int(cat_cfg["qty_prec"])
    factor = 10 ** qty_prec
    eur_usd = max(0.5, float(stock_market_state.get("eur_usd_rate") or 1.08))
    goal_eur = round(lot + 0.01, 2)
    # Include both buy & sell FX fees when computing safe target
    safe_goal_eur = (goal_eur + 0.005) / max(0.5, (1.0 - fx_fee_pct / 100.0) ** 2)
    excluded = exclude_symbols or set()
    entries_map = existing_entries or {}
    bad_t = stock_market_state.get("bad_tickers") or set()

    candidates: List[Dict[str, Any]] = []
    for meta in ALL_T212_UNIVERSE:
        if meta.get("category", "stocks") != category:
            continue
        if meta["t212"] in bad_t:
            continue
        q = stock_market_state["quotes"].get(meta["symbol"])
        if not q or q.get("price", 0) <= 0:
            continue
        raw_price = float(q["price"])
        is_usd = (meta.get("currency") == "USD") or (q.get("currency") == "USD")
        price_eur = (raw_price / eur_usd) if is_usd else raw_price
        history_raw = list(q.get("history") or [])
        history = [round(h / eur_usd, 4) for h in history_raw] if is_usd else history_raw
        shares = lot / price_eur
        qty_min = math.ceil(((lot + 0.02) / price_eur) * factor) / factor
        est_cost = round(qty_min * price_eur, 2)
        target_price = round(safe_goal_eur / shares, 4)
        req_move_pct = ((target_price - price_eur) / price_eur) * 100.0
        stats = _empirical_hit_stats(history, target_price, "gte")
        pct_rank = int(q.get("percentile_90d", 50))

        # Multi-lot grid rule: allow a 2nd independent lot ONLY if price dropped >= 2.0% below existing lot!
        # Near the same price, reuse the existing lot instead of rebuying.
        t2_params = load_strategy_params()["t212"]
        sym_entries = entries_map.get(meta["symbol"]) or []
        lot_allowed = (
            can_open_additional_lot(
                price_eur, sym_entries, min_drop_pct=t2_params["additional_lot_drop_pct"], max_lots_per_symbol=2
            )
            if sym_entries
            else (meta["symbol"] not in excluded)
        )
        news_sig = get_news_signal(meta["symbol"], sector=meta.get("sector", ""), category=category)
        n_score = float(news_sig["score"])
        is_dip = (
            est_cost <= MAX_STOCK_ORDER_EUR
            and pct_rank <= 55
            and stats["hits_90d"] >= 8
            and lot_allowed
            and n_score > -9.5
            and is_rebound_ready(
                float(q.get("change_pct") or 0.0),
                min_green_pct=t2_params["min_green_pct"],
                max_chase_pct=t2_params["max_chase_pct"],
            )
        )
        score = compute_entry_score(
            stats["hits_90d"],
            pct_rank,
            day_change_pct=float(q.get("change_pct") or 0.0),
            news_score=n_score,
        )
        candidates.append({
            "symbol": meta["symbol"],
            "t212": meta["t212"],
            "name": meta["name"],
            "category": category,
            "news_score": n_score,
            "news_reason": news_sig["reason"],
            "currency": "USD" if is_usd else "EUR",
            "exchange": meta["exchange"],
            "sector": meta["sector"],
            "price": round(price_eur, 4),
            "raw_price": round(raw_price, 4),
            "change_pct": q["change_pct"],
            "high_90d": round(q["high_90d"] / eur_usd, 4) if is_usd else q["high_90d"],
            "low_90d": round(q["low_90d"] / eur_usd, 4) if is_usd else q["low_90d"],
            "percentile_90d": pct_rank,
            "shares": round(shares, 5),
            "qty_prec": qty_prec,
            "target_price": target_price,
            "req_move_pct": round(req_move_pct, 2),
            "hits_90d": stats["hits_90d"],
            "total_days": stats["total_days"],
            "est_days": stats["est_days"],
            "is_dip": is_dip,
            "already_held": meta["symbol"] in excluded,
            "score": round(score, 2),
        })

    candidates.sort(key=lambda c: (c["is_dip"], c["score"]), reverse=True)
    return candidates


def _build_live_slots(category: str | None = None) -> List[Dict[str, Any]]:
    """Build live multi-lot slot view combining live Trading 212 prices with independent `monetise_lots`."""
    slots: List[Dict[str, Any]] = []
    peaks = stock_market_state.get("slot_peaks") or {}
    eur_usd = max(0.5, float(stock_market_state.get("eur_usd_rate") or 1.08))

    # Index live broker positions by normalized symbol
    pos_by_sym: Dict[str, Dict[str, Any]] = {}
    for p in (stock_market_state.get("t212_positions") or []):
        if float(p.get("quantity") or 0.0) <= 0:
            continue
        meta = _match_t212_ticker(str(p.get("ticker") or ""))
        pos_by_sym[meta["symbol"]] = {"pos": p, "meta": meta}

    open_lots = list(stock_market_state.get("open_lots") or [])
    # Group open lots by symbol to know if a symbol has multiple independent lots
    lots_by_sym: Dict[str, List[Dict[str, Any]]] = {}
    for lt in open_lots:
        lots_by_sym.setdefault(lt["symbol"], []).append(lt)

    # Fallback if DB lots haven't been synced yet: synthesize 1 lot per live broker position
    if not open_lots:
        for sym, info in pos_by_sym.items():
            p, meta = info["pos"], info["meta"]
            t212_ticker = str(p.get("ticker") or "")
            is_usd = (meta.get("currency") == "USD") or t212_ticker.endswith("_US_EQ")
            raw_avg = float(p.get("averagePrice") or 0.0)
            avg_p = (raw_avg / eur_usd) if is_usd else raw_avg
            qty = float(p.get("quantity") or 0.0)
            lots_by_sym[sym] = [{
                "id": None,
                "category": meta.get("category", "stocks"),
                "symbol": sym,
                "t212_ticker": t212_ticker,
                "name": meta["name"],
                "qty": qty,
                "entry_price_eur": avg_p,
                "cost_eur": round(qty * avg_p, 2) if avg_p > 0 else 1.00,
                "peak_net_eur": float(peaks.get(sym) or 0.0),
            }]

    for sym, sym_lots in lots_by_sym.items():
        info = pos_by_sym.get(sym)
        if not info:
            continue
        p, meta = info["pos"], info["meta"]
        pos_cat = meta.get("category", "stocks")
        if category is not None and pos_cat != category:
            continue
        cat_cfg = T212_CATEGORIES.get(pos_cat, T212_CATEGORIES["stocks"])
        t212_ticker = str(p.get("ticker") or "")
        is_usd = (meta.get("currency") == "USD") or t212_ticker.endswith("_US_EQ")
        raw_cur = float(p.get("currentPrice") or p.get("averagePrice") or 0.0)
        cur_p = (raw_cur / eur_usd) if is_usd else raw_cur
        total_broker_qty = float(p.get("quantity") or 0.0)
        total_broker_ppl = float(p.get("ppl") or 0.0)
        multi = len(sym_lots) > 1
        exit_fee_pct = float(cat_cfg["fx_fee_pct"])
        park_thr = float(cat_cfg["park_pct"])
        q = stock_market_state["quotes"].get(sym) or {}
        hist_raw = list(q.get("history") or [])
        hist = [round(h / eur_usd, 4) for h in hist_raw] if is_usd else hist_raw

        for idx_lot, lt in enumerate(sym_lots, start=1):
            qty = min(float(lt["qty"]), total_broker_qty) if multi else total_broker_qty
            if qty <= 0:
                continue
            avg_p = float(lt["entry_price_eur"] or cur_p)
            cost_eur = round(float(lt["cost_eur"] or (qty * avg_p)), 2)
            exact_val = qty * cur_p
            val_eur = round(exact_val, 2)
            goal_eur = round(cost_eur + 0.01, 2)
            target_p = round(compute_target_sell_price(cost_eur, qty, exit_fee_pct=exit_fee_pct), 4)
            pnl_pct = round(((cur_p - avg_p) / avg_p * 100.0), 2) if avg_p > 0 else 0.0
            progress = compute_progress_pct(cur_p, avg_p, target_p, inverse=False)
            dd = compute_rolling_drawdown_bar(pnl_pct, threshold_pct=park_thr)
            parked = pnl_pct <= -park_thr
            peak_key = f"{sym}#{lt['id']}" if lt.get("id") else sym
            peak = float(peaks[peak_key]) if peak_key in peaks else float(lt.get("peak_net_eur") or 0.0)
            last_net = stock_market_state.get("slot_last_net", {}).get(peak_key)
            # For single-lot positions verify broker ppl; for independent 2nd lots use lot's own exact net value!
            broker_ppl_arg = total_broker_ppl if not multi else None
            t2_p = load_strategy_params()["t212"]
            created_at = lt.get("created_at")
            hours_held = 0.0
            if isinstance(created_at, dt.datetime):
                now_utc = dt.datetime.now(dt.timezone.utc)
                c_utc = created_at if created_at.tzinfo else created_at.replace(tzinfo=dt.timezone.utc)
                hours_held = max(0.0, (now_utc - c_utc).total_seconds() / 3600.0)
            sl_news = get_news_signal(sym, sector=meta.get("sector", ""), category=pos_cat)
            exact_net_val = exact_val * (1.0 - exit_fee_pct / 100.0)
            tp = evaluate_trailing_take_profit(
                exact_net_val,
                cost_eur,
                peak,
                trail_drop_pct=t2_p["trail_drop_pct"],
                broker_ppl_eur=broker_ppl_arg,
                hours_held=hours_held,
                breakeven_exit_hours=t2_p["breakeven_exit_hours"],
                stop_loss_pct=t2_p["stop_loss_pct"],
                news_stop_loss_pct=t2_p["news_stop_loss_pct"],
                news_score=float(sl_news["score"]),
                universal_cent_drop_eur=t2_p["universal_cent_drop_eur"],
                last_net_eur=last_net,
            )
            stats = _empirical_hit_stats(hist, target_p, "gte")
            # For partial sells on Trading 212, BOTH sold value and remaining position must be >= €1.01 (avoids HTTP 400 min-value-exceeded!)
            # If individual lot or remaining value is < €1.01, flag sell_all_symbol=True so we close the full combined position cleanly!
            rem_val = (total_broker_qty - qty) * cur_p
            can_sell_partial = (not multi) or (exact_val >= 1.01 and rem_val >= 1.01)
            sell_all_symbol = bool(multi and tp["should_sell"] and not can_sell_partial and (total_broker_qty * cur_p) >= 1.01)

            slots.append({
                "lot_id": lt.get("id"),
                "peak_key": peak_key,
                "symbol": sym,
                "t212_ticker": t212_ticker,
                "name": f"{meta['name']} #{idx_lot}" if multi else meta["name"],
                "category": pos_cat,
                "shares": round(qty, 6),
                "total_broker_qty": round(total_broker_qty, 6),
                "sell_all_symbol": sell_all_symbol,
                "entry_price": round(avg_p, 4),
                "live_price": round(cur_p, 4),
                "target_price": target_p,
                "target_price_eur": target_p,
                "start_eur": cost_eur,
                "goal_eur": goal_eur,
                "exact_value_eur": exact_val,
                "exact_net_eur": exact_net_val,
                "current_value_eur": val_eur,
                "ppl_eur": round(total_broker_ppl if not multi else (exact_val - cost_eur), 2),
                "pnl_pct": pnl_pct,
                "progress_pct": 100 if tp["armed"] else progress,
                "trailing_armed": tp["armed"],
                "should_sell": bool(tp["should_sell"] and (can_sell_partial or sell_all_symbol)),
                "sell_reason": tp.get("reason"),
                "age_hours": round(hours_held, 2),
                "news_score": float(sl_news["score"]),
                "parked": parked,
                "peak_net_eur": tp["new_peak_eur"],
                "trailing_floor_eur": tp["trailing_floor_eur"],
                "recalc_threshold_pct": dd["recalc_threshold_pct"],
                "recalc_checks_done": dd["recalc_checks_done"],
                "recalc_used_pct": dd["recalc_used_pct"],
                "hits_90d": stats["hits_90d"],
                "total_days": stats["total_days"],
                "est_days": stats["est_days"],
            })
    return slots


def build_stock_guided_plan(
    lot_eur: float,
    mission: Dict[str, Any] | None = None,
    category: str = "stocks",
) -> Dict[str, Any]:
    cat_cfg = T212_CATEGORIES.get(category, T212_CATEGORIES["stocks"])
    cat_max_slots = int(cat_cfg["max_slots"])
    cat_label = str(cat_cfg["label"])
    lot = max(1.00, round(float(lot_eur), 2))
    goal_eur = round(lot + 0.01, 2)
    live_slots = _build_live_slots(category=category)
    held_syms = {s["symbol"] for s in live_slots}
    candidates = _score_buy_candidates(lot, exclude_symbols=held_syms, category=category)

    # Primary active slot (all open lots sorted closest-to-sale first, no artificial "parked" split)
    if live_slots:
        live_slots.sort(
            key=lambda s: (s["should_sell"], s["trailing_armed"], s["progress_pct"], s["pnl_pct"]),
            reverse=True,
        )
        active_slots = live_slots
        parked_slots: List[Dict[str, Any]] = []
        sell_slot = next((s for s in live_slots if s["should_sell"]), None)
        primary = sell_slot or live_slots[0]
        sym = primary["symbol"]
        name = primary["name"]
        shares = primary["shares"]
        live_price = primary["live_price"]
        target_sell_price = primary["target_price"]
        start_eur = primary["start_eur"]
        m_goal_eur = primary["goal_eur"]
        display_value_eur = primary["current_value_eur"]
        pnl_pct = primary["pnl_pct"]
        total_open_val = round(sum(s["current_value_eur"] for s in live_slots), 2)
        total_open_cost = round(sum(s["start_eur"] for s in live_slots), 2)

        step_done = {
            "step_num": 1,
            "status": "DONE",
            "action": "BUY",
            "symbol": sym,
            "name": name,
            "instruction": f"Posizione aperta su Trading 212: €{start_eur:.2f} di {name} ({sym})",
            "detail": f"{shares:.4f} azioni al prezzo medio reale €{primary['entry_price']:.4f} ({len(live_slots)}/{MAX_STOCK_SLOTS} slot attivi).",
            "progress_pct": 100,
        }

        if primary["should_sell"]:
            step_sell = {
                "step_num": 2,
                "status": "ACTION_NOW",
                "action": "SELL",
                "symbol": sym,
                "name": name,
                "instruction": f"VENDI tutte le azioni di {name} ({sym})",
                "detail": f"Incassi €{display_value_eur:.2f} netti (Trailing TP chiuso con +€{max(0.01, display_value_eur - start_eur):.2f} reali!).",
                "progress_pct": 100,
                "hits_90d": primary["hits_90d"],
            }
            return {
                "mode": "ACTIVE_MISSION",
                "action_status": "ACTION_NOW",
                "action_type": "SELL",
                "headline": f"VENDI ADESSO: {name} ({sym}) → €{display_value_eur:.2f}",
                "subheadline": f"Obiettivo Trailing Take-Profit raggiunto! ({len(live_slots)}/{MAX_STOCK_SLOTS} slot attivi).",
                "symbol": sym,
                "name": name,
                "action_amount_eur": display_value_eur,
                "shares": shares,
                "live_price": live_price,
                "target_price": target_sell_price,
                "start_eur": total_open_cost,
                "goal_eur": round(total_open_cost + 0.01 * len(live_slots), 2),
                "current_value_eur": total_open_val,
                "pnl_pct": pnl_pct,
                "recalculated": False,
                "recalc_reason": "",
                "steps": [step_done, step_sell],
                "slots": active_slots,
                "parked_slots": parked_slots,
                "max_slots": cat_max_slots,
                "category": category,
                "category_label": cat_label,
                "stocks": candidates,
                "t212_connected": stock_market_state["t212_connected"],
                "t212_env": stock_market_state["t212_env"],
                "updated_at": stock_market_state["updated_at"],
                "last_event_message": (mission or {}).get("last_event_message", ""),
                "completed_missions_count": (mission or {}).get("completed_missions_count", 0),
                "total_realized_gain_eur": (mission or {}).get("total_realized_gain_eur", 0.0),
            }

        all_slot_steps: List[Dict[str, Any]] = []
        for idx, sl in enumerate(active_slots, start=1):
            sl_miss = max(0.0, ((sl["target_price"] - sl["live_price"]) / sl["live_price"]) * 100.0) if sl["live_price"] > 0 else 0.0
            sl_est = f" (~{sl['est_days']}g stimati)" if sl.get("est_days") else ""
            sl_instr = (
                f"🚀 Slot #{idx} TRAILING ATTIVO: {sl['name']} ({sl['symbol']}) · picco €{sl['peak_net_eur']:.2f}, floor €{sl['trailing_floor_eur']:.2f}"
                if sl["trailing_armed"]
                else f"Slot #{idx}: tieni {sl['name']} ({sl['symbol']}) fino a ≥ €{sl['target_price']:.2f}"
            )
            sl_det = (
                f"Profitto già blindato! Lascio correre finché sale; vendo automaticamente se arretra dello 0.50% dal picco."
                if sl["trailing_armed"]
                else (
                    f"Sotto ingresso di {sl['pnl_pct']:+.2f}% (live €{sl['live_price']:.3f}, ingresso €{sl['entry_price']:.3f} → target €{sl['target_price']:.2f})."
                    if sl["pnl_pct"] < 0
                    else f"Sopra ingresso ({sl['pnl_pct']:+.2f}% · live €{sl['live_price']:.3f}, manca +{sl_miss:.2f}% al target €{sl['target_price']:.2f})."
                )
            )
            all_slot_steps.append({
                "step_num": idx,
                "status": "WAITING",
                "action": "SELL",
                "symbol": sl["symbol"],
                "name": sl["name"],
                "instruction": sl_instr,
                "detail": sl_det,
                "progress_pct": sl["progress_pct"],
                "pnl_pct": sl["pnl_pct"],
                "hits_90d": sl["hits_90d"],
            })
        if len(active_slots) < cat_max_slots:
            free_n = cat_max_slots - len(active_slots)
            all_slot_steps.append({
                "step_num": len(active_slots) + 1,
                "status": "UPCOMING",
                "action": "BUY",
                "symbol": "",
                "name": "",
                "instruction": f"Slot libero ({len(active_slots)}/{cat_max_slots} attivi): pronto ad aprire {free_n} nuovo asset verde in salita",
                "detail": f"Appena uno strumento ({cat_label}) gira in verde (≥ +0.10%) a mercato aperto, entra automaticamente in questo slot.",
                "progress_pct": 0,
                "hits_90d": 0,
            })
        return {
            "mode": "ACTIVE_MISSION",
            "action_status": "WAIT",
            "action_type": "WAIT",
            "headline": (
                f"🚀 TRAILING ATTIVO: {name} ({sym}) · {len(active_slots)}/{cat_max_slots} slot attivi"
                if primary["trailing_armed"]
                else f"ATTIVI {len(active_slots)}/{cat_max_slots} SLOT: {', '.join(s['name'] for s in active_slots) or 'in attesa segnale verde'}"
            ),
            "subheadline": (
                f"Valore totale {cat_label}: €{total_open_val:.2f} (costo €{total_open_cost:.2f}). "
                + (f"{len(parked_slots)} tornato nel mucchio (rientra appena risale)." if parked_slots else "Trailing Take-Profit attivo su tutti gli slot.")
            ),
            "symbol": sym,
            "name": name,
            "action_amount_eur": display_value_eur,
            "shares": shares,
            "live_price": live_price,
            "target_price": target_sell_price,
            "start_eur": total_open_cost,
            "goal_eur": round(total_open_cost + 0.01 * len(live_slots), 2),
            "current_value_eur": total_open_val,
            "pnl_pct": pnl_pct,
            "recalculated": False,
            "recalc_reason": "",
            "steps": all_slot_steps,
            "slots": active_slots,
            "parked_slots": parked_slots,
            "max_slots": cat_max_slots,
            "category": category,
            "category_label": cat_label,
            "stocks": candidates,
            "t212_connected": stock_market_state["t212_connected"],
            "t212_env": stock_market_state["t212_env"],
            "updated_at": stock_market_state["updated_at"],
            "last_event_message": (mission or {}).get("last_event_message", ""),
            "completed_missions_count": (mission or {}).get("completed_missions_count", 0),
            "total_realized_gain_eur": (mission or {}).get("total_realized_gain_eur", 0.0),
        }

    # --- NO OPEN POSITIONS: PICK BEST BUY CANDIDATE ---
    if not candidates:
        return {
            "mode": "READY_TO_START",
            "action_status": "WAIT",
            "action_type": "WAIT",
            "headline": f"Caricamento {cat_label}...",
            "subheadline": "Sto scaricando i prezzi live e lo storico 90g.",
            "symbol": "",
            "name": "",
            "action_amount_eur": lot,
            "shares": 0.0,
            "live_price": 0.0,
            "target_price": 0.0,
            "start_eur": lot,
            "goal_eur": goal_eur,
            "current_value_eur": lot,
            "pnl_pct": 0.0,
            "recalculated": False,
            "recalc_reason": "",
            "steps": [],
            "slots": [],
            "parked_slots": [],
            "max_slots": cat_max_slots,
            "category": category,
            "category_label": cat_label,
            "stocks": [],
            "t212_connected": stock_market_state["t212_connected"],
            "t212_env": stock_market_state["t212_env"],
            "updated_at": stock_market_state["updated_at"],
            "last_event_message": (mission or {}).get("last_event_message", ""),
            "completed_missions_count": (mission or {}).get("completed_missions_count", 0),
            "total_realized_gain_eur": (mission or {}).get("total_realized_gain_eur", 0.0),
        }

    best = candidates[0]
    if best["is_dip"]:
        step1 = {
            "step_num": 1,
            "status": "ACTION_NOW",
            "action": "BUY",
            "symbol": best["symbol"],
            "name": best["name"],
            "instruction": f"Compra €{lot:.2f} di {best['name']} ({best['symbol']})",
            "detail": f"Prezzo live €{best['price']:.2f} ({best['change_pct']:+.2f}% oggi). Più conveniente del {100 - best['percentile_90d']}% degli ultimi 90g.",
            "progress_pct": 100 - best["percentile_90d"],
            "hits_90d": best["hits_90d"],
        }
        step2 = {
            "step_num": 2,
            "status": "UPCOMING",
            "action": "SELL",
            "symbol": best["symbol"],
            "name": best["name"],
            "instruction": f"Quando {best['name']} sale a ≥ €{best['target_price']:.2f}, attiva Trailing & vendi",
            "detail": f"Incassi ≥ €{goal_eur:.2f} netti (+€0.01 minimo). Toccato {best['hits_90d']}/{best['total_days']}g in 90g.",
            "progress_pct": 0,
            "hits_90d": best["hits_90d"],
        }
        return {
            "mode": "READY_TO_START",
            "action_status": "ACTION_NOW",
            "action_type": "BUY",
            "headline": f"COMPRA ADESSO: €{lot:.2f} di {best['name']} ({best['symbol']})",
            "subheadline": f"Migliore tra {len(candidates)} {cat_label} (0/{cat_max_slots} slot attivi). Target ≥ €{goal_eur:.2f} con Trailing Take-Profit.",
            "symbol": best["symbol"],
            "name": best["name"],
            "action_amount_eur": lot,
            "shares": best["shares"],
            "live_price": best["price"],
            "target_price": best["target_price"],
            "start_eur": lot,
            "goal_eur": goal_eur,
            "current_value_eur": lot,
            "pnl_pct": 0.0,
            "recalculated": False,
            "recalc_reason": "",
            "steps": [step1, step2],
            "slots": [],
            "max_slots": MAX_STOCK_SLOTS,
            "stocks": candidates,
            "t212_connected": stock_market_state["t212_connected"],
            "t212_env": stock_market_state["t212_env"],
            "updated_at": stock_market_state["updated_at"],
            "last_event_message": (mission or {}).get("last_event_message", ""),
            "completed_missions_count": (mission or {}).get("completed_missions_count", 0),
            "total_realized_gain_eur": (mission or {}).get("total_realized_gain_eur", 0.0),
        }

    return {
        "mode": "READY_TO_START",
        "action_status": "WAIT",
        "action_type": "WAIT",
        "headline": f"ASPETTA: nessuno strumento ({cat_label}) è in rimbalzo verde adesso",
        "subheadline": f"Monitoraggio live attivo su {len(candidates)} {cat_label}. Appena uno gira in verde (≥ +0.10%) a sconto, parte l'acquisto automatico.",
        "symbol": best["symbol"],
        "name": best["name"],
        "action_amount_eur": lot,
        "shares": best["shares"],
        "live_price": best["price"],
        "target_price": best["target_price"],
        "start_eur": lot,
        "goal_eur": goal_eur,
        "current_value_eur": lot,
        "pnl_pct": 0.0,
        "recalculated": False,
        "recalc_reason": "",
        "steps": [],
        "slots": [],
        "parked_slots": [],
        "max_slots": cat_max_slots,
        "category": category,
        "category_label": cat_label,
        "stocks": candidates,
        "t212_connected": stock_market_state["t212_connected"],
        "t212_env": stock_market_state["t212_env"],
        "updated_at": stock_market_state["updated_at"],
        "last_event_message": (mission or {}).get("last_event_message", ""),
        "completed_missions_count": (mission or {}).get("completed_missions_count", 0),
        "total_realized_gain_eur": (mission or {}).get("total_realized_gain_eur", 0.0),
    }


async def get_t212_category_plans(pool: asyncpg.Pool, lot_eur: float) -> Dict[str, Dict[str, Any]]:
    """Build live multi-slot plans for all 4 Trading 212 categories (EU Stocks, Commodities, ETFs, US Stocks)."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM monetise_stock_mission WHERE id = 1")
    mission: Dict[str, Any] | None = None
    auto_enabled = True
    if row:
        auto_enabled = bool(row["auto_trade_enabled"])
        mission = {
            "status": row["status"],
            "symbol": row["symbol"],
            "t212_ticker": row["t212_ticker"],
            "name": row["name"],
            "shares": float(row["shares"]),
            "entry_price_eur": float(row["entry_price_eur"]),
            "initial_eur": float(row["initial_eur"]),
            "goal_eur": float(row["goal_eur"]),
            "completed_steps": json.loads(row["completed_steps_json"] or "[]"),
            "recalc_count": int(row["recalc_count"]),
            "recalc_reason": row["recalc_reason"],
            "last_event_message": row["last_event_message"],
            "completed_missions_count": int(row["completed_missions_count"]),
            "total_realized_gain_eur": round(float(row["total_realized_gain_eur"]), 2),
        }
    out: Dict[str, Dict[str, Any]] = {}
    t212_cash = stock_market_state.get("t212_cash_eur")
    t212_total = stock_market_state.get("t212_total_eur")
    t212_conn = bool(stock_market_state.get("t212_connected"))
    region_budgets = compute_region_budgets(_build_live_slots(), t212_total, t212_cash)
    for cat in ("stocks", "commodities", "etfs", "us_stocks", "china", "china_etfs"):
        p = build_stock_guided_plan(lot_eur=lot_eur, mission=mission, category=cat)
        reg = str(T212_CATEGORIES[cat].get("region", "eu"))
        p["region"] = reg
        p["region_budget"] = region_budgets[reg]
        p["auto_trade_enabled"] = auto_enabled
        p["t212_cash_eur"] = t212_cash
        p["t212_total_eur"] = t212_total
        p["last_order_error"] = stock_market_state.get("last_order_error", "")
        open_cnt = len(p.get("slots") or [])
        max_s = int(p.get("max_slots") or 5)
        if t212_conn and t212_cash is not None and open_cnt < max_s and float(t212_cash) < 1.20:
            p["cash_warning"] = (
                f"💳 In attesa di liquidità EUR su Trading 212: €{float(t212_cash):.3f} disponibili "
                f"(minimo prossimo ordine €1.200). Riparte in automatico appena chiude un lotto."
            )
        else:
            p["cash_warning"] = ""
        out[cat] = p
    out["_region_budgets"] = region_budgets
    return out


async def get_stock_plan_snapshot(pool: asyncpg.Pool, lot_eur: float) -> Dict[str, Any]:
    plans = await get_t212_category_plans(pool, lot_eur)
    return plans["stocks"]


async def set_stock_auto_trade(pool: asyncpg.Pool, enabled: bool) -> None:
    msg = (
        f"🤖 Auto-Pilot Trading 212 ATTIVO (fino a {MAX_STOCK_SLOTS} slot paralleli + Trailing Take-Profit)."
        if enabled
        else "⏸️ Auto-Pilot Trading 212 in PAUSA (solo monitoraggio)."
    )
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE monetise_stock_mission SET auto_trade_enabled = $1, last_event_message = $2, updated_at = NOW() WHERE id = 1",
            bool(enabled), msg,
        )


async def run_t212_demo_autopilot(pool: asyncpg.Pool, lot_eur: float = 1.00, force: bool = False) -> Dict[str, Any]:
    """Multi-slot (up to 3 parallel EUR stocks) + Trailing Take-Profit autopilot on Trading 212."""
    from . import engine as _eng
    if not force and not _eng.is_trading_leader:
        return {"executed": False, "reason": "standby_follower"}
    if not stock_market_state.get("t212_connected") or not stock_market_state.get("t212_last_poll_ok"):
        return {"executed": False, "reason": "In attesa di risposta HTTP 200 da Trading 212"}
    env_label = "Trading 212 Live" if TRADING212_ENV == "live" else "Trading 212 Demo"

    now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
    if not force and (now_ts - float(stock_market_state.get("last_auto_attempt_ts", 0.0))) < 55.0:
        return {"executed": False, "reason": "cooldown"}

    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT auto_trade_enabled FROM monetise_stock_mission WHERE id = 1")
    if not force and row and not bool(row["auto_trade_enabled"]):
        return {"executed": False, "reason": "auto_trade_disabled"}

    # 1. Evaluate Trailing Take-Profit on ALL open independent lots
    live_slots = _build_live_slots()
    for sl in live_slots:
        pkey = sl.get("peak_key") or sl["symbol"]
        prev_saved_peak = float(stock_market_state["slot_peaks"].get(pkey, 0.0))
        if abs(float(sl["peak_net_eur"]) - prev_saved_peak) > 1e-6:
            await _save_slot_peak(pool, pkey, sl["peak_net_eur"])
            if sl.get("lot_id"):
                async with pool.acquire() as conn:
                    await conn.execute("UPDATE monetise_lots SET peak_net_eur = $1 WHERE id = $2", float(sl["peak_net_eur"]), int(sl["lot_id"]))
        stock_market_state["slot_last_net"][pkey] = float(sl.get("exact_net_eur") or sl.get("exact_value_eur") or 0.0)
        if sl["should_sell"]:
            if not is_market_open(str(sl.get("category", "stocks"))):
                continue
            if (now_ts - float(stock_market_state["recently_sold_ts"].get(sl["symbol"], 0.0))) < 180.0:
                continue
            stock_market_state["last_auto_attempt_ts"] = now_ts
            sell_all = bool(sl.get("sell_all_symbol"))
            sell_qty = float(sl.get("total_broker_qty") or sl["shares"]) if sell_all else float(sl["shares"])
            res = await place_t212_market_order(sl["t212_ticker"], -sell_qty)
            if res.get("ok"):
                stock_market_state["recently_sold_ts"][sl["symbol"]] = now_ts
                if sell_all:
                    same_sym = [x for x in live_slots if x["symbol"] == sl["symbol"]]
                    for x in same_sym:
                        await _clear_slot_peak(pool, x.get("peak_key") or x["symbol"])
                    async with pool.acquire() as conn:
                        await conn.execute("UPDATE monetise_lots SET status = 'CLOSED', closed_at = NOW() WHERE venue = 't212' AND symbol = $1 AND status = 'OPEN'", sl["symbol"])
                    tot_start = round(sum(float(x["start_eur"]) for x in same_sym), 2)
                    tot_curr = round(sum(float(x["current_value_eur"]) for x in same_sym), 2)
                    gain = round(tot_curr - tot_start, 2)
                    exit_eur = tot_curr
                    start_for_hist = tot_start
                else:
                    await _clear_slot_peak(pool, pkey)
                    if sl.get("lot_id"):
                        async with pool.acquire() as conn:
                            await conn.execute("UPDATE monetise_lots SET status = 'CLOSED', closed_at = NOW() WHERE id = $1", int(sl["lot_id"]))
                    gain = round(sl["ppl_eur"] if sl.get("ppl_eur") is not None else (sl["current_value_eur"] - sl["start_eur"]), 2)
                    exit_eur = round(sl["start_eur"] + gain, 2)
                    start_for_hist = sl["start_eur"]
                peak_eur = max(float(sl.get("peak_net_eur") or 0.0), float(sl.get("exact_value_eur") or exit_eur))
                drop_pct = ((peak_eur - float(sl.get("exact_value_eur") or exit_eur)) / peak_eur * 100.0) if peak_eur > 0 else 0.0
                msg = (
                    f"{'🎉' if gain >= 0 else '🛑'} Vendita ({sl.get('sell_reason') or 'TP'}) su {env_label}: {sl['name']} ({sl['symbol']}) → €{exit_eur:.2f} ({gain:+.2f}€ netti)!"
                )
                async with pool.acquire() as conn:
                    await conn.execute(
                        """
                        UPDATE monetise_stock_mission
                        SET completed_missions_count = completed_missions_count + 1,
                            total_realized_gain_eur = total_realized_gain_eur + $1,
                            last_event_message = $2, updated_at = NOW()
                        WHERE id = 1
                        """,
                        gain, msg,
                    )
                    await conn.execute(
                        """
                        INSERT INTO monetise_cycle_history (section, venue, asset, start_eur, exit_eur, gain_eur, note)
                        VALUES ($1, $2, $3, $4, $5, $6, $7)
                        """,
                        sl.get("category", "stocks"), env_label, f"{sl['name']} ({sl['symbol']})", start_for_hist, exit_eur, gain, msg,
                    )
                asyncio.create_task(
                    gemma_brain.record_trade_lesson(
                        pool,
                        venue="t212",
                        category=str(sl.get("category", "stocks")),
                        symbol=str(sl["symbol"]),
                        name=str(sl["name"]),
                        gain_eur=float(gain),
                        exit_reason=str(sl.get("sell_reason") or "Trailing TP"),
                        hold_hours=sl.get("age_hours"),
                        news_score=float(sl.get("news_score") or 0.0),
                    )
                )
                return {"executed": True, "action": "SELL", "symbol": sl["symbol"], "message": msg}
            if res.get("status_code") == 400:
                continue
            return {"executed": False, "error": res.get("error", "Errore vendita")}

    # 2. Multi-category Auto-Pilot with 40% EU / 40% USA / 20% China regional budget caps!
    cash = stock_market_state.get("t212_cash_eur")
    if cash is not None and cash < 1.20:
        return {"executed": False, "reason": "Cash insufficiente per nuovo slot"}

    region_budgets = compute_region_budgets(live_slots, stock_market_state.get("t212_total_eur"), cash)
    entries_by_sym: Dict[str, List[float]] = {}
    for s in live_slots:
        entries_by_sym.setdefault(s["symbol"], []).append(float(s["entry_price"]))
    for cat in ("us_stocks", "china", "china_etfs", "commodities", "etfs", "stocks"):
        if not is_market_open(cat):
            continue
        cat_cfg = T212_CATEGORIES[cat]
        reg = str(cat_cfg.get("region", "eu"))
        reg_rem = float(region_budgets.get(reg, {}).get("remaining_eur", 0.0))
        cat_slots = [s for s in live_slots if s.get("category", "stocks") == cat]
        cands = _score_buy_candidates(lot_eur, existing_entries=entries_by_sym, category=cat)
        dip_cands = [c for c in cands if c["is_dip"]]
        if len(cat_slots) >= int(cat_cfg["max_total_slots"]):
            # Proactive Unblocker: section full with stagnant red slots while NEW (not already owned) strong green candidates wait
            open_syms = {s["symbol"] for s in cat_slots}
            green_waiting = [c for c in dip_cands if c["symbol"] not in open_syms and float(c.get("change_pct") or 0.0) >= 0.5]
            stagnant_reds = [s for s in cat_slots if float(s.get("pnl_pct") or 0.0) <= -0.5 and not s.get("trailing_armed")]
            if green_waiting and len(stagnant_reds) >= 1:
                unb = await gemma_brain.evaluate_section_deadlock(
                    pool,
                    venue="t212",
                    category=cat,
                    open_slots=cat_slots,
                    waiting_candidates=green_waiting[:3],
                )
                if unb.get("action") == "UNBLOCK" and unb.get("symbol"):
                    target_sl = next((s for s in cat_slots if s["symbol"] == unb["symbol"]), None)
                    if target_sl:
                        stock_market_state["last_auto_attempt_ts"] = now_ts
                        res = await place_t212_market_order(target_sl["t212_ticker"], -target_sl["shares"])
                        if res.get("ok"):
                            pkey = target_sl.get("peak_key") or target_sl["symbol"]
                            await _clear_slot_peak(pool, pkey)
                            if target_sl.get("lot_id"):
                                async with pool.acquire() as conn:
                                    await conn.execute("UPDATE monetise_lots SET status = 'CLOSED', closed_at = NOW() WHERE id = $1", int(target_sl["lot_id"]))
                            exit_eur = round(float(target_sl["current_value_eur"]), 2)
                            gain = round(exit_eur - float(target_sl["start_eur"]), 2)
                            msg = (
                                f"🔓 Sblocco Deadlock Gemma su {env_label}: chiuso {target_sl['name']} ({target_sl['symbol']}) "
                                f"({gain:+.2f}€) — {unb.get('reasoning', '')}"
                            )
                            async with pool.acquire() as conn:
                                await conn.execute(
                                    """
                                    UPDATE monetise_stock_mission
                                    SET completed_missions_count = completed_missions_count + 1,
                                        total_realized_gain_eur = total_realized_gain_eur + $1,
                                        last_event_message = $2, updated_at = NOW()
                                    WHERE id = 1
                                    """,
                                    gain, msg,
                                )
                                await conn.execute(
                                    """
                                    INSERT INTO monetise_cycle_history (section, venue, asset, start_eur, exit_eur, gain_eur, note)
                                    VALUES ($1, $2, $3, $4, $5, $6, $7)
                                    """,
                                    cat, env_label, f"{target_sl['name']} ({target_sl['symbol']})", target_sl["start_eur"], exit_eur, gain, msg,
                                )
                            asyncio.create_task(
                                gemma_brain.record_trade_lesson(
                                    pool,
                                    venue="t212",
                                    category=cat,
                                    symbol=str(target_sl["symbol"]),
                                    name=str(target_sl["name"]),
                                    gain_eur=float(gain),
                                    exit_reason="Gemma Deadlock Unblock",
                                    hold_hours=target_sl.get("age_hours"),
                                    news_score=float(target_sl.get("news_score") or 0.0),
                                )
                            )
                            return {"executed": True, "action": "UNBLOCK_SELL", "category": cat, "symbol": target_sl["symbol"], "message": msg}
            continue
        if not dip_cands:
            continue
        if reg_rem < 1.05:
            continue
        qty_prec = int(cat_cfg["qty_prec"])
        factor = 10 ** qty_prec
        t2_lot = load_strategy_params()["t212"]["target_lot_eur"]
        cash_cap = (float(cash) - 0.05) if cash is not None else MAX_STOCK_ORDER_EUR
        max_cap = min(MAX_STOCK_ORDER_EUR, cash_cap, reg_rem)
        lot = min(max_cap, max(1.05, round(max(float(lot_eur), t2_lot), 2)))

        # Pre-filter to strictly affordable & officially verified T212 candidates
        invalid_syms = stock_market_state.setdefault("invalid_t212_symbols", set())
        valid_tickers = stock_market_state.get("valid_t212_tickers")
        affordable_cands: List[Dict[str, Any]] = []
        for cand in dip_cands[:8]:
            if cand["symbol"] in invalid_syms:
                continue
            if valid_tickers and cand.get("t212") not in valid_tickers:
                continue
            price_eur = float(cand["price"])
            if price_eur <= 0:
                continue
            qty = math.ceil(((lot + 0.01) / price_eur) * factor) / factor
            est_cost = round(qty * price_eur, 2)
            if est_cost > max_cap:
                qty = math.floor((max_cap / price_eur) * factor) / factor
                est_cost = round(qty * price_eur, 2)
            if 1.02 <= est_cost <= max_cap and qty > 0:
                c_copy = dict(cand)
                c_copy["_order_qty"] = qty
                affordable_cands.append(c_copy)
        if not affordable_cands:
            continue

        # Consult Gemma Trading Brain ONLY on truly executable candidates
        brain_dec = await gemma_brain.evaluate_buy_candidates(
            pool,
            venue="t212",
            category=cat,
            candidates=affordable_cands[:3],
            cash_eur=float(cash) if cash is not None else 0.0,
            open_symbols=[s["symbol"] for s in cat_slots],
        )
        if brain_dec.get("action") == "WAIT":
            continue
        chosen_sym = brain_dec.get("symbol")
        if chosen_sym:
            affordable_cands = sorted(affordable_cands[:4], key=lambda c: 0 if c["symbol"] == chosen_sym else 1)
        for best in affordable_cands[:4]:
            price_eur = float(best["price"])
            qty = float(best["_order_qty"])
            stock_market_state["last_auto_attempt_ts"] = now_ts
            res = await place_t212_market_order(best["t212"], qty, default_prec=qty_prec)
            if res.get("ok"):
                actual_qty = float(res.get("executed_qty") or qty)
                actual_eur = round(actual_qty * price_eur, 2)
                lot_num = len(entries_by_sym.get(best["symbol"]) or []) + 1
                lot_tag = f" (Lotto #{lot_num})" if lot_num > 1 else ""
                msg = f"🤖 [{cat_cfg['label']}] Lotto {len(cat_slots)+1}/{cat_cfg['max_total_slots']} aperto su {env_label}: {actual_qty:.4g} {best['name']}{lot_tag} (€{actual_eur:.2f})!"
                async with pool.acquire() as conn:
                    await conn.execute(
                        """
                        INSERT INTO monetise_lots (venue, category, symbol, t212_ticker, name, qty, entry_price_eur, cost_eur, peak_net_eur, status)
                        VALUES ('t212', $1, $2, $3, $4, $5, $6, $7, 0.0, 'OPEN')
                        """,
                        cat, best["symbol"], best["t212"], best["name"],
                        round(actual_qty, 8), round(price_eur, 6), actual_eur,
                    )
                    await conn.execute(
                        "UPDATE monetise_stock_mission SET last_event_message = $1, updated_at = NOW() WHERE id = 1",
                        msg,
                    )
                return {"executed": True, "action": "BUY", "category": cat, "symbol": best["symbol"], "message": msg}
            err_low = str(res.get("error", "")).lower()
            if res.get("status_code") in (400, 404) and any(
                k in err_low for k in ("instrument", "ticker", "disabled", "not found", "precision", "closed", "market")
            ):
                if any(k in err_low for k in ("instrument", "ticker", "disabled", "not found")):
                    stock_market_state.setdefault("invalid_t212_symbols", set()).add(best["symbol"])
                    logger.warning("🚫 Ticker T212 escluso automaticamente: %s (%s) — %s", best["symbol"], best["t212"], res.get("error"))
                continue
            return {"executed": False, "error": res.get("error", "Errore acquisto")}

    return {"executed": False, "reason": "no_action_needed"}


async def confirm_stock_buy(pool: asyncpg.Pool, symbol: str, amount_eur: float = 1.00) -> Dict[str, Any]:
    return await get_stock_plan_snapshot(pool, amount_eur)


async def confirm_stock_sell(pool: asyncpg.Pool, lot_eur: float = 1.00) -> Dict[str, Any]:
    return await get_stock_plan_snapshot(pool, lot_eur)


async def reset_stock_mission(pool: asyncpg.Pool, lot_eur: float = 1.00) -> Dict[str, Any]:
    stock_market_state["slot_peaks"] = {}
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM monetise_slot_peaks WHERE section = 'stocks'")
        await conn.execute(
            "UPDATE monetise_stock_mission SET last_event_message = 'Picchi Trailing Azioni azzerati.', updated_at = NOW() WHERE id = 1"
        )
    return await get_stock_plan_snapshot(pool, lot_eur)


async def sync_t212_valid_tickers() -> None:
    """Fetch official instrument list from Trading 212 Metadata API to auto-verify tradeable tickers."""
    auth = _t212_auth_header()
    if not auth:
        return
    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            r = await client.get(
                f"{TRADING212_BASE}/equity/metadata/instruments",
                headers={"Authorization": auth},
            )
            if r.status_code == 200:
                items = r.json()
                valid = {str(x.get("ticker") or "") for x in items if x.get("ticker")}
                stock_market_state["valid_t212_tickers"] = valid
                missing = [u["symbol"] for u in ALL_T212_UNIVERSE if u["t212"] not in valid]
                logger.info("✅ Trading 212 Metadata sync: %d strumenti ufficiali verificati (%d esclusi)", len(valid), len(missing))
    except Exception as exc:
        logger.warning("Trading 212 Metadata sync skipped: %s", exc)


async def background_stock_worker(pool: asyncpg.Pool, stop_event: asyncio.Event, broadcast_fn) -> None:
    await sync_t212_valid_tickers()
    await refresh_stock_quotes()
    await poll_trading212_positions(include_summary=True, pool=pool)
    await detect_t212_changes(pool)
    await run_t212_demo_autopilot(pool, lot_eur=1.00, force=False)
    await broadcast_fn()
    tick = 0
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            tick += 1
            if tick % 6 == 0:
                await refresh_stock_quotes()
            await poll_trading212_positions(include_summary=(tick % 3 == 0), pool=pool)
            await detect_t212_changes(pool)
            await run_t212_demo_autopilot(pool, lot_eur=1.00, force=False)
            await broadcast_fn()
