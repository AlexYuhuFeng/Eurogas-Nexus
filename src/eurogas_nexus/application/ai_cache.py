"""Model texts served again for the same input (stage of ``application/ai_call.ask_model``).

The same facts are not sent twice: a text a provider returned is kept for the use's time to
live and served again when everything that shaped it is the same. The key is a SHA-256 over

* the use, its prompt version and prompt fingerprint (any prompt change is a new key),
* the provider and the model that answered,
* the exact minimised payload as it was sent (aliases in place), and the call budget,
* the controls version (:data:`CONTROLS_VERSION`) and the administrator's data-sharing state,
* the caller (``scope``: the principal id).

Entitlement on a hit: the lookup sits after the gate and the licence stage, so every check
for *this* caller has already passed with *this* payload; and the key carries the caller, so
a text is only ever served back to the principal whose own entitled facts built it. A call
with no principal is not cached. Only answered texts are kept; a failure, a timeout or a
refusal never is. The text kept is the provider's own (aliases in place), so names are put
back and the feature's checks run on every hit, exactly as on a fresh answer.

Where: the shared cache (``core/shared_cache``) when it is Valkey, shared by every API
process; otherwise, or while Valkey cannot be reached, a bounded in-process LRU.

模型文本缓存：键覆盖用途、提示词版本、模型、实际发送的内容、管控版本与调用者。
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from typing import Any

#: Bumped whenever a control that shapes what is sent or shown changes: every key changes.
CONTROLS_VERSION = "ai-controls-2026.12.15"
#: Entries the in-process cache holds at most.
LOCAL_MAX_ENTRIES = 512
KEY_PREFIX = "egn:ai:text:"

_lock = threading.Lock()
_local: OrderedDict[str, tuple[float, bytes]] = OrderedDict()


def cache_key(*, feature: str, prompt_version: str, prompt_fingerprint: str, provider: str,
              model: str, sent: list[dict[str, str]], call: dict[str, Any], sharing: Any,
              scope: str) -> str:
    material = json.dumps(
        {
            "feature": feature,
            "prompt_version": prompt_version,
            "prompt_fingerprint": prompt_fingerprint,
            "provider": provider,
            "model": model,
            "sent": sent,
            "call": call,
            "controls": CONTROLS_VERSION,
            "sharing": sharing,
            "scope": scope,
        },
        ensure_ascii=False, sort_keys=True, default=str,
    )
    return KEY_PREFIX + hashlib.sha256(material.encode("utf-8")).hexdigest()


def _shared() -> Any | None:
    from eurogas_nexus.core.shared_cache import shared_cache

    cache = shared_cache()
    return cache if getattr(cache, "shared", False) else None


def get(key: str) -> dict[str, Any] | None:
    raw: bytes | None = None
    shared = _shared()
    if shared is not None:
        from eurogas_nexus.core.shared_cache import SharedCacheUnavailable

        try:
            raw = shared.get(key)
        except SharedCacheUnavailable:
            raw = None
    if raw is None:
        with _lock:
            held = _local.get(key)
            if held is not None:
                expires, raw = held
                if time.monotonic() >= expires:
                    _local.pop(key, None)
                    raw = None
                else:
                    _local.move_to_end(key)
    if raw is None:
        return None
    try:
        entry = json.loads(raw)
    except ValueError:
        return None
    return entry if isinstance(entry, dict) and isinstance(entry.get("text"), str) else None


def put(key: str, entry: dict[str, Any], ttl_seconds: int) -> None:
    if ttl_seconds <= 0:
        return
    raw = json.dumps(entry, ensure_ascii=False).encode("utf-8")
    shared = _shared()
    if shared is not None:
        from eurogas_nexus.core.shared_cache import SharedCacheUnavailable

        try:
            shared.set(key, raw, ttl_seconds=ttl_seconds)
            return
        except SharedCacheUnavailable:
            pass
    with _lock:
        _local[key] = (time.monotonic() + ttl_seconds, raw)
        _local.move_to_end(key)
        while len(_local) > LOCAL_MAX_ENTRIES:
            _local.popitem(last=False)


def clear() -> None:
    with _lock:
        _local.clear()


__all__ = ["CONTROLS_VERSION", "LOCAL_MAX_ENTRIES", "cache_key", "clear", "get", "put"]
