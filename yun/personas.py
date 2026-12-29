"""Keep storage identities stable when AstrBot changes a persona's name."""

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from .access import digest

WEB_DEFAULT = "_chatui_default_"


@lru_cache(maxsize=512)
def _fingerprint(number: int, created: datetime) -> str:
    # SQLite can reuse an integer key after deletion. A name or a matching
    # prompt is never evidence of continuity. AstrBot stores naive UTC.
    return digest("persona", number, created.astimezone(UTC).isoformat())


def reserved_default(context: Any, name: str) -> bool:
    """Only recognize the real host's non-deletable built-in default record."""
    if name != "default":
        return False
    try:
        from astrbot.core.persona_mgr import SYSTEM_DEFAULT_PERSONA_ID, PersonaManager

        manager = context.persona_manager
        return (
            isinstance(manager, PersonaManager)
            and name == SYSTEM_DEFAULT_PERSONA_ID
            and manager.get_persona_v3_by_id(name) is not None
        )
    except (ImportError, AttributeError):
        return False


def catalog(context: Any) -> dict[str, str]:
    """Read host identifiers, preserving the established row-based slot mapping."""
    manager = getattr(context, "persona_manager", None)
    result: dict[str, str] = {}
    seen = set()
    for row in getattr(manager, "personas", ()):
        name = getattr(row, "persona_id", None)
        number = getattr(row, "id", None)
        created = getattr(row, "created_at", None)
        stable = getattr(row, "stable_id", None)
        if (
            not isinstance(name, str)
            or not name
            or len(name) > 256
            or name in (WEB_DEFAULT, "None", "[%None]")
            or name.strip() != name
            or any(ord(c) < 32 for c in name)
        ):
            continue
        if type(number) is int and number > 0 and isinstance(created, datetime):
            marker = _fingerprint(
                number, created if created.tzinfo else created.replace(tzinfo=UTC)
            )
        elif stable:
            marker = digest("persona-stable", str(stable))
        elif reserved_default(context, name):
            marker = digest("persona-reserved-default")
        else:
            continue
        if name in result or marker in seen:
            raise ValueError("宿主人格记录存在冲突，请刷新人格列表")
        result[name] = marker
        seen.add(marker)
    return result


@dataclass(frozen=True, slots=True)
class Directory:
    """Resolve live host names to immutable storage IDs, including after a restart."""

    host: dict[str, str]
    active: dict[str, str]
    labels: dict[str, str]

    @classmethod
    def load(cls, conn: sqlite3.Connection, host: dict[str, str]) -> "Directory":
        """Reconcile the host inventory without altering evidence, permissions or vectors.

        Args:
            conn: Serialized SQLite writer.
            host: Names and verified record identities from AstrBot.

        Returns:
            A new in-memory snapshot for chat and administration.
        """
        rows = {
            slot: (name, key)
            for slot, name, key in conn.execute(
                "SELECT slot,name,host_key FROM persona_bindings"
            )
        }
        # A stored name without a host identity needs an explicit binding.
        historical = conn.execute(
            "SELECT DISTINCT persona_id FROM memories UNION SELECT DISTINCT persona_id FROM evidence "
            "UNION SELECT DISTINCT persona_id FROM profiles UNION SELECT DISTINCT persona_id FROM role_life"
        )
        for (slot,) in historical:
            if slot in rows or slot == WEB_DEFAULT:
                continue
            key = None
            rows[slot] = (slot, key)
            conn.execute(
                "INSERT INTO persona_bindings VALUES (?,?,?)", (slot, slot, key)
            )
        by_key = {key: slot for slot, (_, key) in rows.items() if key}
        active = {}
        labels = {slot: f"{name}（未绑定）" for slot, (name, _) in rows.items()}
        for name, key in host.items():
            slot = by_key.get(key)
            if slot is None:
                slot = name
                while slot in labels or (slot != name and slot in host):
                    slot = f"{name[:210]}#{uuid.uuid4().hex[:12]}"
                conn.execute(
                    "INSERT INTO persona_bindings VALUES (?,?,?)", (slot, name, key)
                )
            elif rows[slot][0] != name:
                conn.execute(
                    "UPDATE persona_bindings SET name=? WHERE slot=?", (name, slot)
                )
            active[name] = slot
            labels[slot] = name
        return cls(host, active, labels)


def options(
    conn: sqlite3.Connection, directory: Directory, slots: tuple[str, ...] = ()
) -> list[dict[str, Any]]:
    """Preview counts for each persona and a version for an exact subsequent transfer.

    Args:
        conn: Read snapshot or writer validating a transfer.
        directory: Currently verified binding map.
        slots: Restrict revalidation to the selected pair.

    Returns:
        Account-independent counts, stable form IDs, labels and opaque versions.
    """
    clause = " WHERE persona_id IN (?,?)" if slots else ""
    counts: dict[str, dict[str, Any]] = {}
    for table, expr in (
        (
            "memories",
            "count(*) memories, max(id) latest, sum(revision) revisions, max(updated_at) modified",
        ),
        ("evidence", "count(*) evidence, sum(processed=0) pending, max(id) recent"),
        ("profiles", "count(*) profiles, sum(binding<>'') linked"),
        (
            "role_life",
            "sum(state IN ('active','archived')) role_facts, max(updated_at) role_modified, "
            "group_concat(DISTINCT CASE WHEN state IN ('active','archived') THEN host_key END) role_hosts",
        ),
    ):
        for row in conn.execute(
            f"SELECT persona_id,{expr} FROM {table}{clause} GROUP BY persona_id", slots
        ):
            values = dict(row)
            counts.setdefault(values.pop("persona_id"), {}).update(values)
    # Changing a private account link can leave the total number of
    # linked profiles unchanged. The confirmation must still expire.
    links: dict[str, str] = {}
    for slot, owner, binding, link_revision in conn.execute(
        f"SELECT persona_id,owner_id,binding,link_revision FROM profiles{clause} "
        + ("AND " if slots else "WHERE ")
        + "binding<>'' ORDER BY persona_id,owner_id",
        slots,
    ):
        links[slot] = digest(links.get(slot, ""), owner, binding, link_revision)
    targets = {slot: name for name, slot in directory.active.items()}
    by_host = {directory.host[name]: slot for name, slot in directory.active.items()}
    result = []
    for slot, name, key in conn.execute(
        "SELECT slot,name,host_key FROM persona_bindings"
        + (" WHERE slot IN (?,?)" if slots else "")
        + " ORDER BY name,slot",
        slots,
    ):
        stats = counts.get(slot, {})
        active = targets.get(slot) == name and directory.host.get(name) == key
        if not active and not any(
            stats.get(k) for k in ("memories", "evidence", "profiles", "role_facts")
        ):
            continue
        # Role sources remain bound to their original host identity. A slot
        # can have several owners in its history, including after a rename.
        markers = (stats.pop("role_hosts", None) or "").split(",")
        role_targets = sorted(by_host[m] for m in markers if m in by_host)
        result.append(
            {
                "slot": slot,
                "name": name,
                "active": active,
                "version": digest(
                    slot, name, key, active, stats, links.get(slot), role_targets
                ),
                "role_targets": role_targets,
                **{
                    k: stats.get(k, 0)
                    for k in (
                        "memories",
                        "evidence",
                        "pending",
                        "profiles",
                        "linked",
                        "role_facts",
                    )
                },
            }
        )
    return result


def rebind(
    conn: sqlite3.Connection,
    directory: Directory,
    *,
    source: str,
    target: str,
    source_version: str,
    target_version: str,
    keep_separate: bool,
    confirm: bool,
) -> Directory:
    """Reassign one whole partition after an administrator previews the affected pair.

    Args:
        conn: Serialized SQLite writer.
        directory: Verified inventory used to validate the target record.
        source: Original storage ID.
        target: Selected target storage ID, which must still be active.
        source_version: Preview digest of the source.
        target_version: Preview digest of the target.
        keep_separate: Explicitly retain occupied target data as an unbound partition.
        confirm: Administrator confirmation.

    Returns:
        A fresh directory. The previous host receives an empty partition if still active.

    Raises:
        ValueError: The preview is stale, absent, unconfirmed or ambiguous.
    """
    if not confirm or source == target or not source or not target:
        raise ValueError("请选择不同的人格并确认重新绑定")
    items = {item["slot"]: item for item in options(conn, directory, (source, target))}
    old, new = items.get(source), items.get(target)
    if (
        not old
        or not new
        or not new["active"]
        or old["version"] != source_version
        or new["version"] != target_version
    ):
        raise ValueError("人格或关联数据已变化，请刷新预览并重新确认")
    fields = ("memories", "evidence", "profiles")
    if not any(old[k] for k in fields):
        if not old["role_facts"]:
            raise ValueError("所选人格没有可绑定的记录")
        if target not in old["role_targets"]:
            raise ValueError("仅有角色生活事实时，只能重新绑定到原宿主人格")
    if (new["role_facts"] or any(new[k] for k in fields)) and not keep_separate:
        raise ValueError("目标人格已有记录，请确认单独保留原有数据")
    # Never merge histories or copy personal grants between two live partitions.
    conn.execute("UPDATE persona_bindings SET host_key=NULL WHERE slot=?", (target,))
    conn.execute(
        "UPDATE persona_bindings SET name=?,host_key=? WHERE slot=?",
        (new["name"], directory.host[new["name"]], source),
    )
    conn.execute("DELETE FROM decisions")
    return Directory.load(conn, directory.host)
