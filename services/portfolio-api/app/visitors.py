import hashlib
import ipaddress
from typing import Tuple
from fastapi import Request


def mask_ip_gdpr(raw_ip: str) -> str:
    """Mask last octet of IPv4 or last 80 bits of IPv6 so raw personal IPs are never stored."""
    ip_str = (raw_ip or "").strip()
    if not ip_str:
        return "unknown"
    try:
        addr = ipaddress.ip_address(ip_str)
        if isinstance(addr, ipaddress.IPv4Address):
            parts = ip_str.split(".")
            return f"{parts[0]}.{parts[1]}.{parts[2]}.***"
        exploded = addr.exploded.split(":")
        return f"{exploded[0]}:{exploded[1]}:{exploded[2]}:****:****"
    except ValueError:
        return "masked"


def compute_visitor_id(raw_ip: str, user_agent: str) -> str:
    """Pseudonymous session key (irreversible SHA-256 prefix) to group hits from same visitor."""
    digest = hashlib.sha256(f"danisc4rp4-salt|{raw_ip}|{user_agent}".encode("utf-8")).hexdigest()
    return digest[:16]


def parse_user_agent(ua: str) -> Tuple[str, str, str]:
    """Lightweight User-Agent parser returning (browser, os_name, device_type)."""
    u = (ua or "").lower()
    if not u:
        return ("Unknown", "Unknown", "Unknown")

    if any(bot in u for bot in ("bot", "spider", "crawl", "slurp", "headless")):
        browser = "Bot / Crawler"
    elif "curl/" in u or "httpie" in u or "python-urllib" in u:
        browser = "CLI / API"
    elif "edg/" in u:
        browser = "Edge"
    elif "opr/" in u or "opera" in u:
        browser = "Opera"
    elif "firefox/" in u:
        browser = "Firefox"
    elif "chrome/" in u or "crios/" in u:
        browser = "Chrome"
    elif "safari/" in u:
        browser = "Safari"
    else:
        browser = "Browser"

    if "iphone" in u or "ipad" in u or "ios" in u:
        os_name = "iOS"
    elif "android" in u:
        os_name = "Android"
    elif "mac os x" in u or "macintosh" in u:
        os_name = "macOS"
    elif "windows" in u:
        os_name = "Windows"
    elif "linux" in u:
        os_name = "Linux"
    else:
        os_name = "Other"

    if browser in ("CLI / API", "Bot / Crawler"):
        device = browser
    elif "ipad" in u or "tablet" in u:
        device = "Tablet"
    elif "mobi" in u or "iphone" in u or "android" in u:
        device = "Mobile"
    else:
        device = "Desktop"

    return (browser, os_name, device)


def extract_visitor_context(request: Request, page_path: str = "/", referrer: str = "") -> dict | None:
    """Extract Cloudflare Edge GeoIP headers and return GDPR-masked visitor telemetry.
    Returns None for internal Kubernetes health probes / SSR pod-to-pod calls.
    """
    ua = request.headers.get("user-agent", "")
    if "kube-probe" in ua.lower() or "prometheus" in ua.lower():
        return {
        "visitor_id": "internal-probe",
        "masked_ip": "internal",
        "city": "internal",
        "region": "internal",
        "country": "XX",
        "continent": "internal",
        "latitude": None,
        "longitude": None,
        "timezone": "internal",
        "edge_colo": "internal",
        "browser": "internal",
        "os_name": "internal",
        "device_type": "internal",
        "current_path": "internal",
        "referrer": "internal",
    }

    cf_ip = request.headers.get("cf-connecting-ip", "").strip()
    if not cf_ip:
        # Internal K8s cluster call (e.g. Next.js SSR over ClusterIP or localhost dev without Cloudflare)
        return None

    def _float_or_none(val: str | None) -> float | None:
        if not val:
            return None
        try:
            return round(float(val), 4)
        except ValueError:
            return None

    cf_ray = request.headers.get("cf-ray", "")
    edge_colo = cf_ray.split("-")[-1].upper() if "-" in cf_ray else "CF"

    browser, os_name, device = parse_user_agent(ua)
    clean_ref = (referrer or request.headers.get("referer", "") or "direct").strip()
    if clean_ref.startswith("https://danisc4rp4.com") or clean_ref.startswith("https://www.danisc4rp4.com"):
        clean_ref = "internal"
    elif len(clean_ref) > 80:
        clean_ref = clean_ref[:80]

    return {
        "visitor_id": compute_visitor_id(cf_ip, ua),
        "masked_ip": mask_ip_gdpr(cf_ip),
        "city": request.headers.get("cf-ipcity", "Unknown").strip() or "Unknown",
        "region": request.headers.get("cf-region", "").strip(),
        "country": request.headers.get("cf-ipcountry", "XX").strip() or "XX",
        "continent": request.headers.get("cf-ipcontinent", "").strip(),
        "latitude": _float_or_none(request.headers.get("cf-iplatitude")),
        "longitude": _float_or_none(request.headers.get("cf-iplongitude")),
        "timezone": request.headers.get("cf-timezone", "").strip(),
        "edge_colo": edge_colo,
        "browser": browser,
        "os_name": os_name,
        "device_type": device,
        "current_path": (page_path or "/")[:120],
        "referrer": clean_ref or "direct",
    }
