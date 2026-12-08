"""Multi-account Gemini API key pool with automatic quota/error failover & global switch-off."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import time
from typing import Any, Callable, Optional, TypeVar

from app.config import settings

logger = logging.getLogger(__name__)
T = TypeVar("T")

# key -> unix timestamp until which it stays in cooldown
_KEY_COOLDOWN: dict[str, float] = {}
_TTS_FREE_TIER_DAILY_LIMIT = 10


def _quota_usage_file() -> Path:
    p = Path(settings.VIDEOS_DIR).parent
    p.mkdir(parents=True, exist_ok=True)
    return p / "gemini_quota_usage.json"


def _today_key() -> str:
    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    return datetime.now(local_tz).strftime("%Y-%m-%d")


def _mask_key(key: str) -> str:
    k = (key or "").strip()
    return f"...{k[-4:]}" if len(k) >= 4 else "****"


def _slot_entries() -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = [
        {
            "slot": "api_1",
            "label": "API 1",
            "key": (settings.GEMINI_API_KEY or "").strip(),
            "enabled": bool(getattr(settings, "GEMINI_API_KEY_1_ENABLED", True)),
        },
        {
            "slot": "api_2",
            "label": "API 2",
            "key": (getattr(settings, "GEMINI_API_KEY_2", "") or "").strip(),
            "enabled": bool(getattr(settings, "GEMINI_API_KEY_2_ENABLED", True)),
        },
        {
            "slot": "api_3",
            "label": "API 3",
            "key": (getattr(settings, "GEMINI_API_KEY_3", "") or "").strip(),
            "enabled": bool(getattr(settings, "GEMINI_API_KEY_3_ENABLED", True)),
        },
    ]
    seen = {e["key"] for e in entries if e["key"]}
    extra_idx = 4
    for extra_key in _parse_keys(getattr(settings, "GEMINI_API_KEYS", "") or ""):
        if extra_key in seen:
            continue
        seen.add(extra_key)
        entries.append({
            "slot": f"api_{extra_idx}",
            "label": f"API {extra_idx}",
            "key": extra_key,
            "enabled": True,
        })
        extra_idx += 1
    return entries


def get_key_slot_label(api_key: str) -> str:
    k = (api_key or "").strip()
    for entry in _slot_entries():
        if entry["key"] and entry["key"] == k:
            return f"{entry['label']} ({_mask_key(k)})"
    return f"Key ({_mask_key(k)})"


def _load_quota_data() -> dict[str, Any]:
    qf = _quota_usage_file()
    if not qf.is_file():
        return {}
    try:
        data = json.loads(qf.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_quota_data(data: dict[str, Any]) -> None:
    try:
        qf = _quota_usage_file()
        qf.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def record_gemini_usage(
    api_key: str,
    model: str,
    kind: str = "script",
    exhausted: bool = False,
) -> None:
    """Persist per-key daily Gemini usage & 429 exhaustion status so Studio UI can display live quota."""
    k = (api_key or "").strip()
    if not k:
        return
    slot_id = _mask_key(k)
    slot_label = get_key_slot_label(k)
    for entry in _slot_entries():
        if entry["key"] and entry["key"] == k:
            slot_id = entry["slot"]
            break

    today = _today_key()
    data = _load_quota_data()
    if data.get("date") != today:
        data = {"date": today, "slots": {}, "last_active": None}
    slots = data.setdefault("slots", {})
    bucket = slots.setdefault(
        slot_id,
        {"script_calls": 0, "tts_by_model": {}, "exhausted_models": []},
    )
    if exhausted:
        ex_list: list[str] = bucket.setdefault("exhausted_models", [])
        if model and model not in ex_list:
            ex_list.append(model)
        if kind == "tts" and model:
            tts_map = bucket.setdefault("tts_by_model", {})
            tts_map[model] = max(int(tts_map.get(model, 0)), _TTS_FREE_TIER_DAILY_LIMIT)
    else:
        if kind == "tts":
            tts_map = bucket.setdefault("tts_by_model", {})
            tts_map[model] = int(tts_map.get(model, 0)) + 1
        else:
            bucket["script_calls"] = int(bucket.get("script_calls", 0)) + 1
        data["last_active"] = {
            "slot": slot_id,
            "label": slot_label,
            "model": model,
            "kind": kind,
            "at": datetime.now(timezone.utc).isoformat(),
        }
    _save_quota_data(data)


def is_model_exhausted_today(api_key: str, model: str) -> bool:
    """Return True if this key already hit 429 RESOURCE_EXHAUSTED on `model` today."""
    k = (api_key or "").strip()
    if not k or not model:
        return False
    slot_id = _mask_key(k)
    for entry in _slot_entries():
        if entry["key"] and entry["key"] == k:
            slot_id = entry["slot"]
            break
    data = _load_quota_data()
    if data.get("date") != _today_key():
        return False
    bucket = (data.get("slots") or {}).get(slot_id) or {}
    return model in (bucket.get("exhausted_models") or [])


def get_gemini_quota_status(clear_cooldowns: bool = False) -> dict[str, Any]:
    """Return live daily quota & active status for all configured Gemini API keys."""
    if clear_cooldowns:
        _KEY_COOLDOWN.clear()
    today = _today_key()
    data = _load_quota_data()
    if data.get("date") != today:
        data = {"date": today, "slots": {}, "last_active": None}
    slots_data = data.get("slots") or {}
    now = time.time()
    result_slots: list[dict[str, Any]] = []
    active_key_labels: list[str] = []
    for entry in _slot_entries():
        sid = entry["slot"]
        key_val = entry["key"]
        bucket = slots_data.get(sid) or {}
        tts_map = bucket.get("tts_by_model") or {}
        ex_models = list(bucket.get("exhausted_models") or [])
        tts_25_used = int(tts_map.get("gemini-2.5-flash-preview-tts", 0))
        tts_25_exhausted = (
            "gemini-2.5-flash-preview-tts" in ex_models
            or tts_25_used >= _TTS_FREE_TIER_DAILY_LIMIT
        )
        tts_31_used = int(tts_map.get("gemini-3.1-flash-tts-preview", 0))
        tts_31_exhausted = (
            "gemini-3.1-flash-tts-preview" in ex_models
            or tts_31_used >= _TTS_FREE_TIER_DAILY_LIMIT
        )
        cd_rem = max(0, int(_KEY_COOLDOWN.get(key_val, 0.0) - now)) if key_val else 0
        enabled = bool(entry["enabled"]) if key_val else False
        if key_val and enabled:
            active_key_labels.append(f"{entry['label']} ({_mask_key(key_val)})")
        result_slots.append({
            "slot": sid,
            "label": entry["label"],
            "configured": bool(key_val),
            "enabled": enabled,
            "masked": _mask_key(key_val) if key_val else "",
            "tts_25_used": tts_25_used,
            "tts_25_limit": _TTS_FREE_TIER_DAILY_LIMIT,
            "tts_25_remaining": 0 if tts_25_exhausted else max(0, _TTS_FREE_TIER_DAILY_LIMIT - tts_25_used),
            "tts_25_exhausted": tts_25_exhausted,
            "tts_31_used": tts_31_used,
            "tts_31_limit": _TTS_FREE_TIER_DAILY_LIMIT,
            "tts_31_remaining": 0 if tts_31_exhausted else max(0, _TTS_FREE_TIER_DAILY_LIMIT - tts_31_used),
            "tts_31_exhausted": tts_31_exhausted,
            "tts_total_today": sum(int(v) for v in tts_map.values()),
            "script_calls_today": int(bucket.get("script_calls", 0)),
            "exhausted_models": ex_models,
            "cooldown_sec": cd_rem,
        })
    return {
        "date": today,
        "gemini_enabled": is_gemini_enabled(),
        "slots": result_slots,
        "last_active": data.get("last_active"),
        "fallback_chain": [
            "1. Gemini 2.5 Flash TTS across active keys (" + (", ".join(active_key_labels) if active_key_labels else "None") + ")",
            "2. Gemini 3.1 Flash TTS across active keys",
            "3. Edge TTS (Machine Voice) if allowed",
        ],
    }


def is_gemini_enabled() -> bool:
    return bool(getattr(settings, "GEMINI_ENABLED", True))


def _parse_keys(raw: str) -> list[str]:
    if not raw:
        return []
    return [k.strip() for k in re.split(r"[,\r\n;]+", raw) if k.strip()]


def get_gemini_keys(primary_override: Optional[str] = None) -> list[str]:
    """Return ordered list of active Gemini API keys, or [] when Gemini API is switched off."""
    if not is_gemini_enabled():
        return []

    raw_pool: list[str] = []
    if primary_override and primary_override.strip() and getattr(settings, "GEMINI_API_KEY_1_ENABLED", True):
        raw_pool.append(primary_override.strip())
    if settings.GEMINI_API_KEY and settings.GEMINI_API_KEY.strip() and getattr(settings, "GEMINI_API_KEY_1_ENABLED", True):
        raw_pool.append(settings.GEMINI_API_KEY.strip())
    if getattr(settings, "GEMINI_API_KEY_2", "") and settings.GEMINI_API_KEY_2.strip() and getattr(settings, "GEMINI_API_KEY_2_ENABLED", True):
        raw_pool.append(settings.GEMINI_API_KEY_2.strip())
    if getattr(settings, "GEMINI_API_KEY_3", "") and settings.GEMINI_API_KEY_3.strip() and getattr(settings, "GEMINI_API_KEY_3_ENABLED", True):
        raw_pool.append(settings.GEMINI_API_KEY_3.strip())
    raw_pool.extend(_parse_keys(getattr(settings, "GEMINI_API_KEYS", "") or ""))

    deduped: list[str] = []
    seen: set[str] = set()
    for k in raw_pool:
        if k not in seen:
            seen.add(k)
            deduped.append(k)

    now = time.time()
    healthy = [k for k in deduped if _KEY_COOLDOWN.get(k, 0.0) <= now]
    cooling = [k for k in deduped if _KEY_COOLDOWN.get(k, 0.0) > now]
    # Prefer healthy keys first; if all are in cooldown, allow trying oldest-cooldown keys as last resort
    return healthy + sorted(cooling, key=lambda k: _KEY_COOLDOWN.get(k, 0.0))


def mark_key_cooldown(api_key: str, exc: Optional[Exception] = None) -> None:
    """Place a failing key into cooldown so subsequent steps immediately use backup keys."""
    msg = str(exc or "").upper()
    if "ALREADY EXHAUSTED TODAY" in msg:
        return  # Per-model exhaustion should not lock out other models on the same key
    if any(tok in msg for tok in ("429", "RESOURCE_EXHAUSTED", "QUOTA", "403", "API_KEY_INVALID", "PERMISSION_DENIED")):
        secs = 600.0  # 10 min cooldown on quota/auth exhaustion
    else:
        secs = 45.0   # 45s cooldown on transient 503/network issues
    _KEY_COOLDOWN[api_key] = time.time() + secs


def run_with_gemini_keys(
    fn: Callable[[str], T],
    primary_override: Optional[str] = None,
) -> T:
    """Execute `fn(api_key)` across primary + backup Gemini keys until one succeeds."""
    keys = get_gemini_keys(primary_override)
    if not keys:
        raise RuntimeError("Gemini API is switched off or no Gemini API keys are configured.")

    last_exc: Optional[Exception] = None
    for idx, key in enumerate(keys, start=1):
        masked = f"...{key[-4:]}" if len(key) >= 4 else "****"
        try:
            return fn(key)
        except Exception as exc:
            last_exc = exc
            mark_key_cooldown(key, exc)
            logger.warning(
                "Gemini key #%d (%s) failed (%s); failing over to next key if available.",
                idx,
                masked,
                str(exc)[:180],
            )
    if last_exc is not None and type(last_exc).__name__ == "ScriptTooShortError":
        raise last_exc
    raise RuntimeError(f"All {len(keys)} Gemini API key(s) failed: {last_exc}")
