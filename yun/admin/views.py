"""Compact read-only payloads for the authenticated AstrBot dashboard."""

from collections.abc import Iterable

from ..access import IDENTITY, digest
from ..records import Row

_LINK = (
    *IDENTITY,
    "id",
    "text",
    "kind",
    "state",
    "subject",
    "pinned",
    "event_at",
    "created_at",
    "updated_at",
    "deadline",
)
_LIST = (*_LINK, "subject_name", "scope", "importance", "revision")
_CATALOG = ("recent", "identities", "personas", "persona_labels", "providers", "models")


def _entries(rows: Iterable[Row], *, editable: bool = False) -> list[Row]:
    fields = _LIST if editable else _LINK
    result = []
    for row in rows:
        item = {k: row[k] for k in fields if k in row}
        # Batch merges start with the exact selected text. A link only
        # needs a preview, with the full record available in the drawer.
        if not editable and len(item["text"]) > 160:
            item["text"] = item["text"][:159] + "…"
        result.append(item)
    return result


def compact(operation: str, result: Row, snapshot: str) -> Row:
    """Compare authorized display data without mutating the server cache.

    Args:
        operation: Current dashboard read operation.
        result: Freshly authorized payload including computed states.
        snapshot: Content tag from the same view or an empty string.

    Returns:
        A compact payload, or a match marker plus live fields.
    """
    payload = result.copy()
    live: Row = {}
    if operation == "overview":
        payload = {k: result[k] for k in _CATALOG}
        payload["recent"] = _entries(result["recent"][:5])
        # The directory can outweigh every visible counter combined.
        # Always update live jobs, counters and window deadlines.
        live = {
            k: v
            for k, v in result.items()
            if k not in _CATALOG
            and k
            not in {
                "activity",
                "failure_counts",
                "counter",
                "integrity",
                "schema_version",
                "pending_evidence",
                "fts",
            }
        }
        live["jobs"] = live["jobs"][:5]
    elif operation == "memories":
        payload["items"] = _entries(result["items"], editable=True)
    elif operation == "detail":
        live["memory"] = payload.pop("memory")
        for key in ("versions", "related"):
            payload[key] = _entries(result[key])
    elif operation == "person":
        payload["memories"] = _entries(result["memories"])
    elif operation == "lifecycle":
        for key in ("upcoming", "protected"):
            payload[key] = _entries(result[key])
    elif operation == "graph":
        # The graph owns the node table. Repeating long account and room
        # identifiers in every edge dominates the size of a connected graph.
        positions = {n["id"]: i for i, n in enumerate(result["nodes"])}
        links = []
        for edge in payload.pop("edges"):
            link = [
                positions[edge["source"]],
                positions[edge["target"]],
                edge["label"],
                edge.get("kind"),
            ]
            if "count" in edge:
                link.extend((edge["count"], edge["memory_ids"]))
            if "via" in edge:
                link.append([positions[person] for person in edge["via"]])
            links.append(link)
        payload["links"] = links
        payload["nodes"] = [
            {**node, "detail": node["detail"][:159] + "…"}
            if node["memory_id"] and len(node["detail"]) > 160
            else node
            for node in result["nodes"]
        ]
    tag = digest(operation, payload)
    if snapshot == tag:
        return {"snapshot": tag, "unchanged": True, **live}
    return {"snapshot": tag, **payload, **live}
