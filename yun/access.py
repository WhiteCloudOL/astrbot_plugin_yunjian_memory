"""Audience construction and the two-stage read barrier shared by all clients."""

import hashlib
import json
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields, replace
from typing import Any

SCOPES = frozenset(
    {"default", "persona_user", "user", "session", "persona", "bot", "group", "custom"}
)
BOUNDARY = ("platform_id", "adapter_id", "bot_id", "persona_id", "user_id", "group_id")
IDENTITY = (*BOUNDARY, "conversation_id", "source_session_id")


def digest(*parts: object) -> str:
    """Hash a length-delimited structure so identifiers cannot collide on separators."""
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def admitted(
    config: Mapping[str, Any],
    user: str,
    group: str,
    *,
    capture_session: str | None = None,
) -> bool:
    """Apply source restrictions before buffering and again on the verified principal.

    Args:
        config: Current plugin policy.
        user: Platform sender ID.
        group: Exact group ID or an empty string in private chat.
        capture_session: UMO for automatic intake. Omit for the existing access policy.

    Returns:
        Whether the source passes the lists, independent of the persistent pause check.
    """
    if user in config["deny_users"] or (
        config["allow_users"] and user not in config["allow_users"]
    ):
        return False
    if group and (
        group in config["deny_groups"]
        or (config["allow_groups"] and group not in config["allow_groups"])
    ):
        return False
    if capture_session is None:
        return True
    return config["auto_capture"] and (
        not config["capture_whitelist_enabled"]
        or capture_session in config["capture_sessions"]
    )


def require_host_access(
    effective: Any, umo: str, platform: str, group: str, *, admin: bool = False
) -> None:
    """Apply the host access lists to a live message or a private follow-up."""
    # On both supported hosts these access stages run *after* wake
    # detection. Unawakened events never reach either stage.
    settings = effective.get("platform_settings", {})
    denied = {
        str(x).strip() for x in settings.get("id_blacklist", []) if str(x).strip()
    }
    allowed = {
        str(x).strip() for x in settings.get("id_whitelist", []) if str(x).strip()
    }
    exempt = admin and settings.get(
        "wl_ignore_admin_on_group" if group else "wl_ignore_admin_on_friend"
    )
    if (
        umo in denied
        or group in denied
        or (
            platform != "webchat"
            and settings.get("enable_id_white_list")
            and allowed
            and not exempt
            and umo not in allowed
            and group not in allowed
        )
    ):
        raise ValueError("宿主会话未获准入")


@dataclass(frozen=True, slots=True)
class Identity:
    """A resolved host principal. Empty optional strings never act as wildcards."""

    platform_id: str
    adapter_id: str
    bot_id: str
    persona_id: str
    user_id: str
    group_id: str = ""
    conversation_id: str = ""
    source_session_id: str = ""

    def __post_init__(self) -> None:
        for attr in fields(self):
            v = getattr(self, attr.name)
            if (
                not isinstance(v, str)
                or len(v) > 256
                or v.strip() != v
                or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in v)
                or (attr.name in BOUNDARY[:5] and not v)
            ):
                raise ValueError("缺少有效的来源身份")
        if self.persona_id in ("[%None]", "None"):
            raise ValueError("当前会话没有有效人格")

    @classmethod
    def from_row(cls, row: Mapping[str, Any] | sqlite3.Row) -> "Identity":
        """Read only the eight identity fields from a trusted row."""
        return cls(**{k: row[k] for k in IDENTITY})

    @property
    def owner(self) -> str:
        """Return an account identifier local to one adapter and bot."""
        return digest(self.platform_id, self.adapter_id, self.bot_id, self.user_id)

    @property
    def thread(self) -> str:
        """Identify one actor in one conversation for deduplication and ownership."""
        return digest(*asdict(self).values())

    @property
    def window(self) -> str:
        """Share a timeline only inside a fully resolved group conversation."""
        if not (self.group_id and self.source_session_id and self.conversation_id):
            return self.thread
        return digest(
            "group-window",
            *self.principal[:4],
            self.group_id,
            self.source_session_id,
            self.conversation_id,
        )

    @property
    def principal(self) -> tuple[str, ...]:
        """Return the stable tuple used by explicit, exact sharing rules."""
        return tuple(getattr(self, k) for k in BOUNDARY)

    def audience(self, scope: str) -> str:
        """Build an indexable key for one grant, independently of displayed names."""
        if scope not in SCOPES:
            raise ValueError("未知记忆范围")
        if scope == "group" and not self.group_id:
            raise ValueError("群聊记忆需要来源群")
        if scope == "session" and not self.source_session_id:
            raise ValueError("会话范围需要 AstrBot 来源会话标识")
        if scope in {"default", "persona_user"}:
            return digest(scope, *self.principal[:4])
        if scope == "user":
            return digest(scope, self.owner)
        if scope == "session":
            # The UMO is stable across /new. A group can also have per-member UMOs.
            return digest(
                scope,
                *self.principal[:4],
                self.group_id,
                "" if self.group_id else self.user_id,
                self.source_session_id,
            )
        return digest(
            scope,
            self.platform_id,
            self.adapter_id,
            self.bot_id,
            "" if scope == "bot" else self.persona_id,
            "" if scope in {"persona", "group", "bot"} else self.user_id,
            self.group_id,
        )

    def permitted(self, config: Mapping[str, Any]) -> bool:
        """Evaluate exact deny/allow lists, with explicit denials taking precedence."""
        return admitted(config, self.user_id, self.group_id)

    def can_capture(self, config: Mapping[str, Any]) -> bool:
        """Intersect capture-only admission with the unchanged access policy."""
        return admitted(
            config, self.user_id, self.group_id, capture_session=self.source_session_id
        )


def visibility(scope: str, group_id: str = "") -> str:
    """Translate a scope into the corresponding disclosure label."""
    return {
        "default": "default",
        "persona_user": "public",
        "session": "group" if group_id else "private",
        "group": "group",
        "custom": "custom",
        "bot": "public",
        "persona": "public",
    }.get(scope, "private")


def participant_sql(alias: str = "m") -> str:
    """Return the caller's authenticated membership on an attributed group event."""
    if not alias.isidentifier():
        raise ValueError("Invalid alias")
    return (
        f"(SELECT ep.owner_id FROM event_participants ep WHERE ep.memory_id={alias}.id "
        f"AND {alias}.source='summary' AND ep.owner_id=?)"
    )


class Access:
    """A policy snapshot with an epoch guard for revocation during model calls."""

    def __init__(
        self,
        identity: Identity,
        config: Mapping[str, Any],
        *,
        linked: Sequence[Identity] = (),
        admin: bool = False,
        epoch: int = 0,
        current: Callable[[], int] | None = None,
        paused: bool = False,
        zone: str = "",
        target: Mapping[str, str] | None = None,
        same_user_sessions: bool | None = None,
        same_user_only: bool = False,
        source_allowed: Callable[[Identity], bool] | None = None,
    ) -> None:
        self.identity, self.admin = identity, admin
        # A plugin lookup can bypass the requester list only with exact source
        # predicates. Bind the caller's deployment and persona even for custom grants.
        self._target: tuple[tuple[str, str], ...] = ()
        if target is not None:
            if (
                not target
                or not target.keys()
                <= {"user_id", "group_id", "source_session_id", "conversation_id"}
                or any(
                    not isinstance(v, str) or not v.strip() or v in {"*", "%", "?"}
                    for v in target.values()
                )
            ):
                raise ValueError("请指定精确的用户、群聊、来源会话或对话 ID")
            verified = replace(identity, **dict(target))
            self._target = tuple(
                (key, getattr(verified, key))
                for key in (*BOUNDARY[:4], *sorted(target))
            )
        self._same_user_only = same_user_only
        self._same_sessions = (
            bool(config.get("same_user_sessions", True))
            and same_user_sessions is not False
        )
        if (
            self._same_user_only
            and target
            and (
                target.get("user_id", identity.user_id) != identity.user_id
                or (
                    identity.group_id
                    and target.get("group_id", identity.group_id) != identity.group_id
                )
            )
        ):
            raise ValueError("同用户查询需要当前真实用户和目标群")
        self._source_allowed = source_allowed
        self.zone = zone
        self._epoch, self._current = epoch, current
        self._config = config
        self.linked_accounts = tuple(linked) if self._target else ()
        self._enabled = not paused and (admin or identity.permitted(config))
        self._isolated = identity.source_session_id in config["isolated_sessions"]
        self._mode = "session" if self._isolated else config["default_scope"]
        # Apply the list to the requester, independently of sender admission.
        self._local_only = (
            not admin
            and (not self._target or self._same_user_only)
            and config["shared_recall_restricted"]
            and (
                identity.user_id not in config["shared_recall_whitelist"]
                if config["shared_recall_mode"] == "whitelist"
                else identity.user_id in config["shared_recall_blacklist"]
            )
        )
        self._general = identity.audience("default")
        self._group_history = (
            not self._isolated and not identity.group_id and config["group_to_private"]
        )
        self._persona_groups = (
            not self._isolated and bool(identity.group_id) and config["cross_groups"]
        )
        self._linked_target = (
            self._same_user_only
            and self._same_sessions
            and not identity.group_id
            and target is not None
            and set(target) == {"user_id"}
        )
        self._audiences: set[str] = set()
        self._linked: set[tuple[str, str]] = set()
        if self._enabled and not admin:
            if self._mode == "persona_user":
                self._audiences.add(self._general)
            if identity.source_session_id:
                self._audiences.add(identity.audience("session"))
            if not self._isolated:
                self._grants(identity, linked)
        self.key = digest(
            identity.thread,
            zone,
            sorted(self._audiences),
            sorted(self._linked),
            self._enabled,
            epoch,
            admin,
            self._isolated,
            self._local_only,
            self._target,
            self._mode,
            self._same_sessions,
            self._same_user_only,
            self._group_history,
            self._persona_groups,
            *(
                config[k]
                for k in (
                    "deny_users",
                    "allow_users",
                    "deny_groups",
                    "allow_groups",
                    "isolated_sessions",
                )
            ),
        )

    def _grants(self, me: Identity, linked: Sequence[Identity]) -> None:
        for scope in ("persona_user", "user", "persona", "bot", "custom"):
            self._audiences.add(me.audience(scope))
        if me.group_id and self._config["group_recall"]:
            self._audiences.add(me.audience("group"))
        if not me.group_id:
            for other in linked:
                if (
                    self._mode != "session"
                    and not other.group_id
                    and other.persona_id == me.persona_id
                    and other.permitted(self._config)
                ):
                    self._linked.add((other.audience("persona_user"), other.owner))
                    self._linked.add((other.audience("default"), other.owner))
        for rule_text in self._config["custom_rules"]:
            rule = json.loads(rule_text)
            if tuple(rule["to"]) == me.principal:
                other = Identity(*rule["from"])
                if (
                    not other.group_id
                    and me.group_id
                    and not self._config["private_to_group"]
                ):
                    continue
                if other.permitted(self._config):
                    self._audiences.add(other.audience("custom"))

    @property
    def audiences(self) -> tuple[str, ...] | None:
        """Return a safe candidate upper bound when the grant is finite."""
        if not self.valid:
            return ()
        if (
            self.admin
            or self._group_history
            or self._persona_groups
            or self._mode == "user"
        ):
            return None
        partitions = self._audiences.union(grant for grant, _ in self._linked)
        partitions.add(self._general)
        return tuple(sorted(partitions))

    @property
    def valid(self) -> bool:
        """Reject stale ACL snapshots after a settings or authorization change."""
        return self._enabled and (
            self._current is None or self._current() == self._epoch
        )

    def current_source_allowed(self) -> bool:
        """Recheck the active host session before a role background can be exposed."""
        return self.valid and (
            self._source_allowed is None or self._source_allowed(self.identity)
        )

    def sql(self, alias: str = "m") -> tuple[str, list[Any]]:
        """Constrain retrieval to readable audiences before ranking.

        Args:
            alias: Internal SQL identifier of the memories table.

        Returns:
            A parenthesized expression and bound parameters.
        """
        if not alias.isidentifier():
            raise ValueError("Invalid alias")
        if not self.valid:
            return "(0)", []
        if self.admin:
            return "(1)", []
        a = alias + "."
        args: list[Any] = sorted(self._audiences)
        clauses = [f"{a}audience IN ({','.join('?' for _ in args) or 'NULL'})"]
        me = self.identity
        if self._mode == "session" and me.source_session_id:
            clauses.append(
                f"({a}audience=? AND {a}source_session_id=? AND {a}group_id=? "
                f"AND ({a}group_id<>'' OR {a}owner_id=?))"
            )
            args.extend((self._general, me.source_session_id, me.group_id, me.owner))
        elif self._mode == "user":
            clauses.append(
                f"({a}scope='default' AND {a}persona_id=? AND ({a}owner_id=? OR {participant_sql(alias)} IS NOT NULL))"
            )
            args.extend((me.persona_id, me.owner, me.owner))
        if self._same_sessions and not self._isolated and self._mode != "session":
            clauses.append(
                f"({a}scope='default' AND {a}owner_id=? AND {a}persona_id=? AND {a}group_id=?)"
            )
            args.extend((me.owner, me.persona_id, me.group_id))
        # Cross-instance links authorize only the bound account in private chat.
        if self._linked:
            clauses.append(
                f"({a}group_id='' AND ({a}audience,{a}owner_id) IN "
                f"({','.join('(?,?)' for _ in self._linked)}))"
            )
            for pair in sorted(self._linked):
                args.extend(pair)
        if self._group_history:
            clauses.append(
                f"({a}owner_id=? AND {a}persona_id=? AND {a}group_id<>'' "
                f"AND {a}scope='group')"
            )
            args += [me.owner, me.persona_id]
        if self._persona_groups:
            clauses.append(
                f"({a}scope='persona' AND {a}group_id<>'' AND {a}platform_id=? "
                f"AND {a}adapter_id=? AND {a}bot_id=? AND {a}persona_id=?)"
            )
            args.extend(me.principal[:4])
        conditions = [
            "(" + " OR ".join(clauses) + ")",
            f"({a}visibility<>'private' OR {a}scope NOT IN ('persona_user','session') "
            f"OR ({a}owner_id=? AND {a}group_id=?))",
            f"NOT EXISTS (SELECT 1 FROM pauses WHERE owner_id={a}owner_id)",
        ]
        args.extend((me.owner, me.group_id))
        conditions.append(f"({a}scope NOT IN ('default','user') OR {a}persona_id=?)")
        args.append(me.persona_id)
        if self._local_only and not self._same_user_only:
            local = f"({a}group_id=? AND ({a}owner_id=? OR {participant_sql(alias)} IS NOT NULL))"
            args.extend((me.group_id, me.owner, me.owner))
            if self._same_sessions and self._linked:
                local += f" OR ({a}group_id='' AND ({a}audience,{a}owner_id) IN ({','.join('(?,?)' for _ in self._linked)}))"
                for pair in sorted(self._linked):
                    args.extend(pair)
            if not me.group_id:
                local += f" OR ({a}owner_id=? AND {a}persona_id=? AND {a}scope='user' AND {a}visibility='private')"
                args.extend((me.owner, me.persona_id))
            if self._same_sessions and self._group_history:
                local += f" OR ({a}owner_id=? AND {a}persona_id=? AND {a}scope='group')"
                args.extend((me.owner, me.persona_id))
            conditions.append("(" + local + ")")
        if self._same_user_only:
            conditions.append(f"{a}source_session_id<>''")
            own = f"({a}owner_id=? AND {a}persona_id=? AND ({a}group_id=?"
            args.extend((me.owner, me.persona_id, me.group_id))
            if not me.group_id:
                own += f" OR ({a}scope='user' AND {a}visibility='private')"
            if self._group_history:
                own += f" OR ({a}group_id<>'' AND {a}scope='group' AND {a}visibility='group')"
            if me.group_id and self._config["private_to_group"]:
                own += f" OR ({a}group_id='' AND {a}scope='custom' AND {a}visibility='custom')"
            if self._persona_groups:
                own += f" OR ({a}group_id<>'' AND {a}scope='persona' AND {a}visibility='public')"
            own += "))"
            if self._linked_target and self._linked:
                own += f" OR ({a}group_id='' AND ({a}audience,{a}owner_id) IN ({','.join('(?,?)' for _ in self._linked)}))"
                for pair in sorted(self._linked):
                    args.extend(pair)
            conditions.append("(" + own + ")")
            if me.group_id:
                conditions.append(
                    f"({a}visibility IN ('group','public','default','custom') AND {a}scope<>'user')"
                    if self._config["group_recall"]
                    else "0"
                )
            if not self._same_sessions or self._mode == "session":
                conditions.append(f"{a}source_session_id=?")
                args.append(me.source_session_id)
        elif not self._same_sessions and not self._target:
            conditions.append(
                f"({a}owner_id<>? OR {a}scope<>'default' OR {a}source_session_id=?)"
            )
            args.extend((me.owner, me.source_session_id))
        if self._isolated:
            conditions.append(f"{a}source_session_id=? AND {a}group_id=?")
            args.extend((me.source_session_id, me.group_id))
        # Ordinary private-origin records are not a group disclosure grant.
        if me.group_id:
            conditions.append(
                f"({a}group_id<>'' OR {a}scope='custom') AND {a}visibility<>'private'"
            )
        else:
            conditions.append(
                f"({a}group_id<>'' OR {a}owner_id=? OR {a}visibility='public' OR {a}scope='custom' "
                + (
                    f"OR ({a}audience,{a}owner_id) IN ({','.join('(?,?)' for _ in self._linked)})"
                    if self._linked
                    else ""
                )
                + ")"
            )
            args.append(me.owner)
            for pair in sorted(self._linked):
                args.extend(pair)
        if self._target:
            exact = " AND ".join(f"{a}{column}=?" for column, _ in self._target)
            args.extend(value for _, value in self._target)
            if self._linked_target and self._linked:
                exact += f" OR ({a}group_id='' AND ({a}audience,{a}owner_id) IN ({','.join('(?,?)' for _ in self._linked)}))"
                for pair in sorted(self._linked):
                    args.extend(pair)
            conditions.append("(" + exact + ")")
        blocked = ["EXISTS (SELECT 1 FROM pauses x WHERE x.owner_id=p.owner_id)"]
        for key, operator in (("deny_users", "IN"), ("allow_users", "NOT IN")):
            values = self._config[key]
            if values:
                blocked.append(
                    f"p.user_id {operator} ({','.join('?' for _ in values)})"
                )
                args.extend(values)
        conditions.append(
            f"NOT EXISTS (SELECT 1 FROM event_participants p WHERE p.memory_id={a}id "
            f"AND ({' OR '.join(blocked)}))"
        )
        for key, column, negate in (
            ("isolated_sessions", "source_session_id", True),
            ("deny_users", "user_id", True),
            ("allow_users", "user_id", False),
            ("deny_groups", "group_id", True),
            ("allow_groups", "group_id", False),
        ):
            values = self._config[key]
            if not values or (self._isolated and key == "isolated_sessions"):
                continue
            test = f"{a}{column} {'NOT ' if negate else ''}IN ({','.join('?' for _ in values)})"
            conditions.append(
                f"({a}group_id='' OR {test})" if column == "group_id" else test
            )
            args.extend(values)
        return "(" + " AND ".join(conditions) + ")", args

    def allows(self, row: Mapping[str, Any]) -> bool:
        """Revalidate source identity and audience on a freshly loaded memory."""
        if not self.valid:
            return False
        if self.admin:
            return True
        src = Identity.from_row(row)
        linked = bool(
            self._linked_target
            and not src.group_id
            and (row["audience"], src.owner) in self._linked
        )
        if not linked and any(
            getattr(src, key) != value for key, value in self._target
        ):
            return False
        scope = row["scope"]
        if not src.permitted(self._config) or (
            self._source_allowed and not self._source_allowed(src)
        ):
            return False
        if (
            src.source_session_id in self._config["isolated_sessions"]
            and not self._isolated
        ):
            return False
        if src.audience(scope) != row["audience"] or src.owner != row["owner_id"]:
            return False
        me = self.identity
        if scope in {"default", "user"} and src.persona_id != me.persona_id:
            return False
        if me.group_id and row["visibility"] == "private":
            return False
        participant = (
            "_participant" in row.keys()
            and row["source"] == "summary"
            and row["_participant"] == me.owner
        )
        if (
            self._local_only
            and not self._same_user_only
            and (
                src.group_id != me.group_id
                or (src.owner != me.owner and not participant)
            )
            and not (
                not me.group_id
                and scope == "user"
                and row["visibility"] == "private"
                and src.owner == me.owner
                and src.persona_id == me.persona_id
            )
            and not (
                self._same_sessions
                and (
                    (not src.group_id and (row["audience"], src.owner) in self._linked)
                    or (
                        self._group_history
                        and scope == "group"
                        and src.owner == me.owner
                        and src.persona_id == me.persona_id
                    )
                )
            )
        ):
            return False
        if self._isolated and (
            src.source_session_id != me.source_session_id or src.group_id != me.group_id
        ):
            return False
        if self._same_user_only:
            if not src.source_session_id:
                return False
            if not linked and (
                src.owner != me.owner
                or src.persona_id != me.persona_id
                or (
                    src.group_id != me.group_id
                    and not (
                        (
                            not me.group_id
                            and scope == "user"
                            and row["visibility"] == "private"
                        )
                        or (
                            me.group_id
                            and not src.group_id
                            and self._config["private_to_group"]
                            and scope == "custom"
                            and row["visibility"] == "custom"
                        )
                        or (
                            self._persona_groups
                            and src.group_id
                            and scope == "persona"
                            and row["visibility"] == "public"
                        )
                        or (
                            self._group_history
                            and src.group_id
                            and scope == "group"
                            and row["visibility"] == "group"
                        )
                    )
                )
            ):
                return False
            if me.group_id and (
                not self._config["group_recall"]
                or row["visibility"] not in {"group", "public", "default", "custom"}
                or scope == "user"
            ):
                return False
            if (
                not self._same_sessions or self._mode == "session"
            ) and src.source_session_id != me.source_session_id:
                return False
        elif (
            not self._same_sessions
            and not self._target
            and src.owner == me.owner
            and scope == "default"
            and src.source_session_id != me.source_session_id
        ):
            return False
        if not src.group_id and (
            (me.group_id and scope != "custom")
            or (
                not me.group_id
                and src.owner != me.owner
                and row["visibility"] != "public"
                and scope != "custom"
                and (row["audience"], src.owner) not in self._linked
            )
        ):
            return False
        if (
            row["visibility"] == "private"
            and scope in {"persona_user", "session"}
            and (src.owner != me.owner or src.group_id != me.group_id)
        ):
            return False
        if row["audience"] in self._audiences:
            return True
        if scope == "default":
            if self._mode == "session":
                return bool(
                    me.source_session_id
                    and src.source_session_id
                    and src.audience("session") == me.audience("session")
                )
            if (
                self._mode == "user"
                and src.persona_id == me.persona_id
                and (src.owner == me.owner or participant)
            ):
                return True
            if (
                self._same_sessions
                and not self._isolated
                and self._mode != "session"
                and src.owner == me.owner
                and src.persona_id == me.persona_id
                and src.group_id == me.group_id
            ):
                return True
        if not src.group_id and (row["audience"], src.owner) in self._linked:
            return True
        return bool(
            src.group_id
            and (
                (
                    self._group_history
                    and scope == "group"
                    and src.owner == me.owner
                    and src.persona_id == me.persona_id
                )
                or (
                    self._persona_groups
                    and scope == "persona"
                    and src.principal[:4] == me.principal[:4]
                )
            )
        )
