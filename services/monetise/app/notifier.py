import datetime as dt
import logging
import os
from typing import Any, Dict

import httpx

logger = logging.getLogger("monetise.notifier")

WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "").strip()
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
WHATSAPP_TO_PHONE = os.getenv("WHATSAPP_TO_PHONE", "").strip()
WHATSAPP_TEMPLATE_NAME = os.getenv("WHATSAPP_TEMPLATE_NAME", "hello_world").strip()
WHATSAPP_API_VERSION = os.getenv("WHATSAPP_API_VERSION", "v21.0").strip()

# Anti-spam cooldown cache: alert_key -> UTC datetime of last alert
_last_alert_by_key: Dict[str, dt.datetime] = {}
alert_status: Dict[str, Any] = {
    "last_sent_at": None,
    "last_result": None,
    "sent_count": 0,
}


def is_configured() -> bool:
    return bool(WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID and WHATSAPP_TO_PHONE)


def get_status() -> Dict[str, Any]:
    return {
        "configured": is_configured(),
        "provider": "Meta WhatsApp Cloud API",
        "api_version": WHATSAPP_API_VERSION,
        "template_fallback": WHATSAPP_TEMPLATE_NAME,
        **alert_status,
    }


async def send_whatsapp_message(
    text: str,
    use_template: bool = False,
    cooldown_key: str | None = None,
    cooldown_hours: float = 4.0,
) -> Dict[str, Any]:
    """Send a WhatsApp message via official Meta Graph API.
    If free-form text is blocked by Meta's 24h customer-service window, automatically falls back to template.
    """
    if not is_configured():
        return {
            "sent": False,
            "reason": "WhatsApp not configured yet (run 'make whatsapp-secret-set' on your Mac)",
        }

    now = dt.datetime.now(dt.timezone.utc)
    if cooldown_key:
        prev = _last_alert_by_key.get(cooldown_key)
        if prev and (now - prev).total_seconds() < cooldown_hours * 3600:
            return {"sent": False, "skipped": True, "reason": "Cooldown active"}

    url = f"https://graph.facebook.com/{WHATSAPP_API_VERSION}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=10.0) as client:
        if not use_template:
            payload = {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": WHATSAPP_TO_PHONE,
                "type": "text",
                "text": {"preview_url": False, "body": text},
            }
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code in (200, 201):
                if cooldown_key:
                    _last_alert_by_key[cooldown_key] = now
                alert_status["last_sent_at"] = now.isoformat()
                alert_status["last_result"] = "OK (text)"
                alert_status["sent_count"] += 1
                return {"sent": True, "mode": "text", "response": resp.json()}

            # Check if Meta requires a template outside the 24h session window
            err_body = resp.text
            logger.warning("Meta WhatsApp text HTTP %d: %s", resp.status_code, err_body[:240])
            if resp.status_code not in (400, 403):
                alert_status["last_result"] = f"HTTP {resp.status_code}"
                return {"sent": False, "http_status": resp.status_code, "detail": err_body[:300]}

        # Template send (explicit or fallback when 24h session window is closed)
        tpl_payload = {
            "messaging_product": "whatsapp",
            "to": WHATSAPP_TO_PHONE,
            "type": "template",
            "template": {
                "name": WHATSAPP_TEMPLATE_NAME,
                "language": {"code": "en_US"},
            },
        }
        resp_tpl = await client.post(url, headers=headers, json=tpl_payload)
        if resp_tpl.status_code in (200, 201):
            if cooldown_key:
                _last_alert_by_key[cooldown_key] = now
            alert_status["last_sent_at"] = now.isoformat()
            alert_status["last_result"] = f"OK (template: {WHATSAPP_TEMPLATE_NAME})"
            alert_status["sent_count"] += 1
            return {
                "sent": True,
                "mode": "template",
                "template": WHATSAPP_TEMPLATE_NAME,
                "response": resp_tpl.json(),
            }

        alert_status["last_result"] = f"HTTP {resp_tpl.status_code}"
        return {
            "sent": False,
            "http_status": resp_tpl.status_code,
            "detail": resp_tpl.text[:300],
        }
