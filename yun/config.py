"""Validate native settings and expose the same fields to the dashboard."""

import hashlib
import json
import math
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[1] / "_conf_schema.json").read_text("utf-8")
)
FIELDS: dict[str, dict] = {}
GROUPS: list[dict] = []
BOUNDS: dict[str, list[float]] = {}
for _key, _group in [
    (
        "models",
        {
            "description": "模型选择",
            "items": {k: v for k, v in SCHEMA.items() if v["type"] != "object"},
        },
    ),
    *((k, v) for k, v in SCHEMA.items() if v["type"] == "object"),
]:
    _items = _group["items"]
    FIELDS.update(_items)
    GROUPS.append(
        {
            "key": _key,
            "title": _group["description"],
            "keys": list(_items),
            "advanced": [k for k, v in _items.items() if v.get("_advanced")],
        }
    )
    for _name, _item in _items.items():
        if _slider := _item.get("slider"):
            BOUNDS[_name] = [_slider["min"], _slider["max"]]

DEFAULTS = {k: v["default"] for k, v in FIELDS.items()}

# Presets are edits to the ordinary fields, never a hidden policy override.
_TUNING_KEYS = (
    "mode",
    "full_capture",
    "capture_whitelist_enabled",
    "instant_llm",
    "extract_detail",
    "batch_messages",
    "extract_limit",
    "batch_chars",
    "idle_seconds",
    "max_tokens",
    "retrieval_ms",
    "chat_recall_ms",
    "rerank",
    "deep_llm",
)
_BALANCED = {k: DEFAULTS[k] for k in _TUNING_KEYS}
PRESETS = {
    "light": {
        **_BALANCED,
        "mode": "keyword",
        "extract_detail": "精简",
        "chat_recall_ms": 800,
        "batch_messages": 50,
        "extract_limit": 6,
        "batch_chars": 8000,
        "idle_seconds": 7200,
        "max_tokens": 480,
        "retrieval_ms": 250,
    },
    "balanced": _BALANCED,
    "deep": {
        **_BALANCED,
        "mode": "deep",
        "extract_detail": "细致",
        "chat_recall_ms": 3200,
        "idle_seconds": 1800,
        "batch_chars": 4000,
        "batch_messages": 10,
        "extract_limit": 10,
        "max_tokens": 2000,
        "retrieval_ms": 4000,
        "rerank": True,
        "deep_llm": True,
    },
}


def recall_timeout(
    config: Mapping[str, Any],
    *,
    mode: str | None = None,
    rerank: bool | None = None,
    local_ms: int | None = None,
) -> float:
    """Reserve a separate model allowance outside the local search deadline.

    Args:
        config: Active policy snapshot.
        mode: Optional lab override of the active retrieval mode.
        rerank: Optional override of the reranking stage.
        local_ms: Budget for local processing only.

    Returns:
        Overall upper bound in seconds. Individual provider requests are
        independently bounded, and unused stages never incur a wait.
    """
    path = mode or config.get("mode", "auto")
    use_ranker = config.get("rerank") if rerank is None else rerank
    local = (
        config.get("retrieval_ms", DEFAULTS["retrieval_ms"])
        if local_ms is None
        else local_ms
    )
    seconds = max(0, local) / 1000
    if path != "keyword":
        steps = sum(
            (
                bool(config.get("embedding_provider")),
                bool(use_ranker and config.get("rerank_provider")),
                bool(path != "dense" and config.get("deep_llm")),
            )
        )
        seconds += steps * float(config.get("model_timeout", DEFAULTS["model_timeout"]))
    return seconds


def version(values: Mapping[str, Any]) -> str:
    """Fingerprint an immutable configuration snapshot."""
    return hashlib.sha256(
        json.dumps(dict(values), sort_keys=True).encode()
    ).hexdigest()[:24]


def _identifiers(values: object, length: int) -> bool:
    return (
        isinstance(values, list)
        and len(values) == length
        and all(values[:5])
        and all(
            isinstance(x, str)
            and len(x) <= 256
            and x.strip() == x
            and all(ord(c) >= 32 and not 0xD800 <= ord(c) <= 0xDFFF for c in x)
            for x in values
        )
    )


def validate(values: Mapping[str, Any], *, native: bool = False) -> dict[str, Any]:
    """Flatten and validate settings before swapping the active snapshot.

    Args:
        values: Settings supplied by AstrBot or a complete dashboard payload.
        native: Accept partial nested AstrBot settings and fill missing defaults.

    Raises:
        ValueError: A field has an invalid type, bound or sharing rule.
    """
    if not isinstance(values, Mapping):
        raise ValueError("配置必须是对象")
    if native:
        flat: dict[str, Any] = {}
        for name, entry in SCHEMA.items():
            if entry["type"] == "object":
                group = values.get(name, {})
                if not isinstance(group, Mapping):
                    raise ValueError(f"配置组格式错误 {name}")
                flat.update({k: group[k] for k in entry["items"] if k in group})
            elif name in values:
                flat[name] = values[name]
        # Native installs persist the shipped instructions as ordinary text.
        # Preserve every user edit, even if it only changes a single character.
        for key, fingerprints in {
            "prompt_extract": {
                "d78a89eee9519792f8765af58c5056aa52fb8fb58faf6098cf7cedb76e21bdc4",
                "9735f6621cb8ca5bebdfdfa0e518ba407af2126e9062bf0a2021b0b1cc648a0a",
                "8fa076378a5b92abee1ecdd685fc9d816405cb9b0e3bf37adb8a293438554255",
                "f3a6bd36f3d06c0bc57c19fc3095f428bfaf84b5e7c64bfb9cdbb3bf56e80670",
            },
            "prompt_summary": {
                "ada241ba0c94a0802ff239dea1bf9229a76ba7c84ca80f96dcaeae9ea636a35a",
                "da007908236e0fa58bbd44e99959d43559004dcaa2dc6c25c25dcc572f1deea3",
            },
            "prompt_verify": {
                "cf5cdfc6d0d2107010e0a77dfc469122d3738f86c35169b8938628adfda7d5d1",
                "9b997aa2cc41f1cf78e51a69a1cc06e3e12399749f387b84ac85f02d7d27b30e",
            },
            "prompt_inject": {
                "d4912d570832f9811d2b5079659a9e61ad6c4b97485e24c1dc93766a400e78e2"
            },
            "prompt_search": {
                "78d060a00b7459be5aefece4d50598cc7fafef09bd283b110b7fb2aa0b4c44c0",
                "3722c1e0fea5e69891e2c20b83039b810c0984a4aee735bb1390b336e00ea083",
            },
            "prompt_evidence": {
                "d90a492d56b6056a4f9f517b14ce8d93febf9b1bdcefaf7bad076aa811616ae1"
            },
            "prompt_remember": {
                "8f10c905fd1c75635d5716c920fb4977a2e6c2f50382cb7951ce880d9397a5d3"
            },
            "prompt_update": {
                "27b0b62fb7cc41a99a37abc2ad74524a5cacc4766e6d5b6f9ee3e8c80ad1950a"
            },
        }.items():
            prior = flat.get(key)
            if (
                isinstance(prior, str)
                and hashlib.sha256(prior.encode("utf-8", errors="replace")).hexdigest()
                in fingerprints
            ):
                if key == "prompt_summary":
                    # Only a complete, stock tuning profile with the old shipped
                    # guidance qualifies. Keep all custom windows and policies.
                    for name, window in (
                        ("light", (16, 3600, 1800)),
                        ("balanced", (8, 1800, 900)),
                        ("deep", (6, 2400, 180)),
                    ):
                        tuning = PRESETS[name]
                        fields = ("batch_messages", "batch_chars", "idle_seconds")
                        previous = {
                            **tuning,
                            **dict(zip(fields, window, strict=True)),
                            "extract_limit": DEFAULTS["extract_limit"],
                        }
                        if all(
                            flat.get(k, DEFAULTS[k]) == v for k, v in previous.items()
                        ):
                            flat.update(
                                {k: tuning[k] for k in (*fields, "extract_limit")}
                            )
                            break
                flat.pop(key)
        values = {**DEFAULTS, **flat}
    elif set(values) != set(FIELDS):
        raise ValueError("字段不完整或含未知配置，请刷新后重试")
    result = {}
    for key, spec in FIELDS.items():
        value = values[key]
        error = f"请检查「{spec['description']}」的格式和范围"
        match spec["type"]:
            case "int" | "float":
                lo, hi = BOUNDS[key]
                if (
                    type(value) not in (int, float)
                    or not lo <= value <= hi
                    or not math.isfinite(value)
                    or (spec["type"] == "int" and type(value) is not int)
                ):
                    raise ValueError(error)
            case "bool":
                if type(value) is not bool:
                    raise ValueError(error)
            case "text":
                if not isinstance(value, str):
                    raise ValueError(error)
                value = value.replace("\r\n", "\n").replace("\r", "\n")
                if len(value) > spec["_max_chars"] or re.search(
                    r"[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff]", value
                ):
                    raise ValueError(error)
                value = value.strip() or spec["default"]
            case "string":
                if (
                    not isinstance(value, str)
                    or len(value) > 256
                    or "\0" in value
                    or ("options" in spec and value not in spec["options"])
                ):
                    raise ValueError(error)
            case "list":
                if (
                    not isinstance(value, list)
                    or len(value) > 100
                    or any(
                        not isinstance(v, str)
                        or not v.strip()
                        or "\0" in v
                        or len(v)
                        > (4096 if key in ("custom_rules", "shared_bots") else 256)
                        for v in value
                    )
                ):
                    raise ValueError(error)
                value = list(dict.fromkeys(x.strip() for x in value))
                if key == "capture_sessions" and any(
                    not re.fullmatch(
                        r"[^:\s]+:(?:GroupMessage|FriendMessage):[^\x00-\x1f]+", item
                    )
                    for item in value
                ):
                    raise ValueError("采集白名单需要完整的群聊或私聊 UMO")
                if key in ("custom_rules", "shared_bots"):
                    for item in value:
                        try:
                            rule = json.loads(item)
                        except (ValueError, RecursionError) as exc:
                            raise ValueError(error) from exc
                        if key == "shared_bots":
                            if not _identifiers(rule, 3):
                                raise ValueError(error)
                        elif (
                            not isinstance(rule, dict)
                            or set(rule) != {"from", "to"}
                            or not all(_identifiers(v, 6) for v in rule.values())
                        ):
                            raise ValueError(error)
            case _:
                raise ValueError(error)
        result[key] = value
    return result


def nested(values: Mapping[str, Any]) -> dict:
    """Rebuild the host's native group layout without storing a second copy."""
    return {
        k: (
            {key: values[key] for key in v["items"]}
            if v["type"] == "object"
            else values[k]
        )
        for k, v in SCHEMA.items()
    }
