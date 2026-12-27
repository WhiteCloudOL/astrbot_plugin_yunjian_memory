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

# AstrBot persists schema defaults alongside custom settings. Only these
# literal shipped values may follow the new defaults on a native upgrade.
_PREVIOUS_PROMPTS = {
    "prompt_extract": (
        "按时间通读全窗，覆盖不同话题、事件和个人事实。用自己的话写成独立可读的回忆，交代人物、事实和当前进展。同一件事合写，独立事情分开。保留关键时间和否定，区分本人自述与转述。长期偏好记录平时的习惯",
        "通读全窗，用自己的话写成独立可读的回忆，交代人物、事实和当前进展。一件事合写，独立事实分开。保留关键时间和否定，区分本人自述与转述。长期偏好只写平时的习惯，略过一次性例外",
    ),
    "prompt_summary": (
        "以事件为单位概括人物、话题、行动、互动和结果。多个话题分别整理，同一话题的后续回应合并。求助记谁帮谁处理什么问题，保留关键背景、结论或反馈，略去冗长细节。进展写到最后一次确认，计划写实际打算",
        "同一件事用一句话串起人物、行动与结果。求助记谁帮谁处理什么问题，略去日志、技术结论与操作步骤。进展写到最后一次确认，计划只写打算做什么",
    ),
    "prompt_verify": (
        "按问题中的人物、时间和进展选记忆。个人资料以本人自述为准，转述只作线索。比较时保留变化，区分计划与完成、建议与采纳",
    ),
    "prompt_inject": ("分清人物和时间，转述注明来源，计划按进展引用",),
    "prompt_search": (
        "按话题或日期查记忆。问本人在某群说了什么，用 current_speaker=true 和已知的 group_id，query 留空。有具体话题时只填话题。只查其他会话用 other_sessions=true，续查用 exclude_seen=true",
    ),
    "prompt_remember": (
        "仅在对方本轮明确要求记住时，原样保存请求中的正文。保留否定和条件，别把我的话、推测或他人的经历当作对方的资料。已处理的请求不要再写一次",
    ),
    "prompt_update": (
        "仅在对方明确要求把「旧内容」改成「新内容」时，先检索本人的旧记录，核对记忆正文与本轮编号后按明确指定的新内容修订。对象不清先询问，不改写自身回复、转述或共同对话",
    ),
}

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
        "extract_detail": "精简",
        "batch_messages": 100,
        "extract_limit": 6,
        "batch_chars": 8000,
        "idle_seconds": 7200,
        "max_tokens": 1024,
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
        "batch_messages": 30,
        "extract_limit": 10,
        "max_tokens": 4096,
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
    path = mode or config.get("mode", DEFAULTS["mode"])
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
        values = {**DEFAULTS, **flat}
    elif set(values) != set(FIELDS):
        raise ValueError("字段不完整或含未知配置，请刷新后重试")
    return {key: _validate_field(key, values[key]) for key in FIELDS}


def _validate_field(key: str, value: Any) -> Any:
    spec = FIELDS[key]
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
            # Trimming a customized value to the exact legacy literal would
            # make the next startup silently replace it.
            if value.strip() not in _PREVIOUS_PROMPTS.get(key, ()):
                value = value.strip() or spec["default"]
        case "string":
            if (
                not isinstance(value, str)
                or len(value) > 256
                or re.search(r"[\x00\ud800-\udfff]", value)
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
                    or re.search(r"[\x00\ud800-\udfff]", v)
                    or len(v) > (4096 if key == "custom_rules" else 256)
                    for v in value
                )
            ):
                raise ValueError(error)
            value = list(dict.fromkeys(x.strip() for x in value))
            if key == "trusted_plugins" and any(
                not re.fullmatch(r"[\w.-]{1,128}", item) for item in value
            ):
                raise ValueError("请填写精确的插件注册名，不支持通配符")
            if key == "capture_sessions" and any(
                not re.fullmatch(
                    r"[^:\s]+:(?:GroupMessage|FriendMessage):[^\x00-\x1f]+", item
                )
                for item in value
            ):
                raise ValueError("采集白名单需要完整的群聊或私聊 UMO")
            if key == "custom_rules":
                for item in value:
                    try:
                        rule = json.loads(item)
                    except (ValueError, RecursionError) as exc:
                        raise ValueError(error) from exc
                    if (
                        not isinstance(rule, dict)
                        or set(rule) != {"from", "to"}
                        or not all(_identifiers(v, 6) for v in rule.values())
                    ):
                        raise ValueError(error)
        case _:
            raise ValueError(error)
    return value


def repair_native(values: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Recover malformed persisted host settings field by field.

    Args:
        values: Native nested plugin configuration received during startup.

    Returns:
        Validated flat settings and the names of fields repaired, without their
        contents.
    """
    result = validate(DEFAULTS)
    repaired: set[str] = set()
    flat: dict[str, Any] = {}
    for name, spec in SCHEMA.items():
        if name not in values:
            continue
        value = values[name]
        if spec["type"] != "object":
            flat[name] = value
        elif isinstance(value, Mapping):
            flat.update({k: value[k] for k in spec["items"] if k in value})
        else:
            # A malformed group has no usable field values.
            flat.update(dict.fromkeys(spec["items"]))
    access_unresolved = False
    integration_unresolved = False
    for key, value in flat.items():
        if isinstance(value, str) and value in _PREVIOUS_PROMPTS.get(key, ()):
            repaired.add(key)
            continue
        try:
            normalized = _validate_field(key, value)
            if normalized != value:
                repaired.add(key)
            result[key] = normalized
            continue
        except ValueError:
            repaired.add(key)

        spec = FIELDS[key]
        kind = spec["type"]
        if kind == "list":
            candidates = value if isinstance(value, list) else [value]
            accepted: dict[str, None] = {}
            lost = False
            for item in candidates:
                if type(item) is int and key in {
                    "allow_users",
                    "deny_users",
                    "allow_groups",
                    "deny_groups",
                }:
                    item = str(item)
                elif key == "custom_rules" and isinstance(item, dict):
                    try:
                        item = json.dumps(item, ensure_ascii=False)
                    except (ValueError, TypeError, RecursionError):
                        continue
                try:
                    [normalized] = _validate_field(key, [item])
                except ValueError:
                    lost |= bool(item.strip() if isinstance(item, str) else item)
                    continue
                accepted[normalized] = None
            result[key] = list(accepted)[:100]
            if key in {"allow_users", "allow_groups"} and lost and not accepted:
                access_unresolved = True
            if key in {"deny_users", "deny_groups", "isolated_sessions"} and (
                lost or len(accepted) > 100
            ):
                access_unresolved = True
            if key == "trusted_plugins" and lost and not accepted:
                integration_unresolved = True
        elif kind == "bool":
            flag = str(value).strip().casefold()
            if flag in {"true", "1", "on", "yes", "false", "0", "off", "no"}:
                result[key] = flag in {"true", "1", "on", "yes"}
            elif key == "capture_whitelist_enabled":
                result[key] = True
            elif key in {
                "auto_capture",
                "full_capture",
                "use_llm",
                "capture_replies",
                "image_captions",
                "commands_enabled",
                "plugin_api_enabled",
            }:
                result[key] = False
        elif kind in {"int", "float"} and type(value) in {str, int, float}:
            try:
                number = float(value)
                if math.isfinite(number) and (kind == "float" or number.is_integer()):
                    result[key] = _validate_field(
                        key, int(number) if kind == "int" else number
                    )
            except (ValueError, OverflowError):
                # Keep the schema default for out-of-range values, especially
                # for retention and resource limits.
                pass
        elif key == "default_scope":
            labels = dict(zip(spec["labels"], spec["options"], strict=True))
            result[key] = (
                labels.get(value, "session") if isinstance(value, str) else "session"
            )

    # Empty allow lists have unrestricted semantics. Keep the management UI
    # usable when an existing restriction cannot be represented faithfully.
    if access_unresolved or (
        "privacy" in values and not isinstance(values["privacy"], Mapping)
    ):
        for key, value in {
            "auto_capture": False,
            "max_tokens": 0,
            "plugin_api_enabled": False,
            "commands_enabled": False,
        }.items():
            if result[key] != value:
                repaired.add(key)
                result[key] = value
    if integration_unresolved and result["plugin_api_enabled"]:
        result["plugin_api_enabled"] = False
        repaired.add("plugin_api_enabled")
    return validate(result), sorted(repaired)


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
