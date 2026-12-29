"""Strict payloads for the plugin Bridge. Only domain inputs cross the boundary."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..access import IDENTITY, Identity
from ..write import clean

Short = Annotated[str, Field(max_length=256)]
RecordID = Annotated[int, Field(ge=1, le=9_007_199_254_740_991)]
Timestamp = Annotated[float, Field(ge=0, le=32_503_680_000)]
Ratio = Annotated[float, Field(ge=0, le=1)]
Content = Annotated[str, Field(min_length=1, max_length=2000)]
Scope = Literal[
    "default", "persona_user", "session", "user", "group", "persona", "bot", "custom"
]
Kind = Literal[
    "working",
    "status",
    "emotion",
    "episode",
    "preference",
    "relation",
    "important",
    "core",
    "fact",
    "profile",
    "plan",
    "summary",
]
NodeKind = Literal[
    "person", "group", "event", "place", "project", "topic", "relation", "memory"
]
Status = Literal["", "pending", "completed", "cancelled", "unknown"]


class Form(BaseModel):
    """Reject extra privileges, implicit string conversions and nonfinite numbers."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class View(Form):
    """Opt-in compact dashboard response with a server-validated content tag."""

    snapshot: Annotated[str, Field(pattern=r"^(?:[a-f0-9]{64})?$")] | None = Field(
        default=None, exclude=True
    )


class Origin(Form):
    """Explicit target of an administrator action, never a login credential."""

    platform_id: Short
    adapter_id: Short
    bot_id: Short
    persona_id: Short
    user_id: Short
    group_id: Short = ""
    conversation_id: Short = ""
    source_session_id: Short = ""

    def identity_value(self) -> Identity:
        """Construct the same validated identity as used by the chat adapter."""
        fields = {key: getattr(self, key) for key in IDENTITY}
        if any(v and clean(v) != v for v in fields.values()):
            raise ValueError("身份标识包含不支持的内容")
        return Identity(**fields)


class Entity(Form):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    kind: Literal["person", "event", "place", "project", "topic", "relation"]
    relation: Annotated[str, Field(max_length=120)] = ""


class Item(View):
    id: RecordID


class Save(Form):
    identity: Origin
    id: RecordID | None = None
    revision: RecordID | None = None
    text: Content
    kind: Kind = "fact"
    scope: Scope = "default"
    importance: Ratio = 0.6
    pinned: bool = False
    event_at: Timestamp | None = None
    plan_status: Status = ""
    entities: list[Entity] = Field(default_factory=list, max_length=24)
    confirm: bool = False

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        """Never pass rejected content to the persistence layer."""
        if not (safe := clean(value)):
            raise ValueError("敏感或空白内容")
        return safe


class Imported(Origin):
    """Only portable data is accepted. History, grants and IDs are not restored."""

    model_config = ConfigDict(extra="ignore", strict=True, allow_inf_nan=False)
    text: Content
    kind: Kind
    scope: Scope
    importance: Ratio
    pinned: bool
    event_at: Timestamp
    plan_status: Status = ""
    state: Short = "active"
    subject: Literal[
        "self", "context", "interaction", "image", "reported", "assistant", "dialogue"
    ] = "self"
    subject_name: Annotated[str, Field(max_length=24)] = ""


class Import(Form):
    items: list[Imported] = Field(min_length=1, max_length=100)
    confirm: bool


class Batch(Form):
    ids: list[RecordID] = Field(min_length=1, max_length=100)
    revisions: list[RecordID] | None = Field(default=None, min_length=1, max_length=100)
    action: Literal[
        "pin", "unpin", "archive", "restore", "delete", "merge", "scope", "importance"
    ]
    confirm: bool = False
    scope: Scope | None = None
    importance: Ratio | None = None
    text: Content | None = None


PurgeKey = Literal[
    "platform_id", "adapter_id", "bot_id", "persona_id", "user_id", "source_session_id"
]


class PurgeOptions(Form):
    """Page through the actual identifiers matching the other selected fields."""

    field: PurgeKey
    filters: dict[PurgeKey, Short] = Field(default_factory=dict)
    q: Short = ""
    after: Short = ""


class Purge(Form):
    platform_id: Short = ""
    adapter_id: Short = ""
    bot_id: Short = ""
    persona_id: Short = ""
    user_id: Short = ""
    group_id: Short = ""
    conversation_id: Short = ""
    source_session_id: Short = ""
    count: int | None = None
    evidence_count: int | None = None
    profile_count: int | None = None
    snapshot: Annotated[str, Field(pattern="^[0-9a-f]{64}$")] | None = None
    confirm: bool = False


class Window(Form):
    start: Timestamp | None = None
    end: Timestamp | None = None

    @model_validator(mode="after")
    def valid_range(self) -> "Window":
        """Require an ordered interval for every date filter."""
        if self.start is not None and self.end is not None and self.end <= self.start:
            raise ValueError("无效的时间范围")
        return self


class QQDisplay(Form):
    """A single bounded batch of existing dashboard identities."""

    targets: list[Origin] = Field(min_length=1, max_length=4)


class People(View):
    q: Short = ""
    page: int = Field(1, ge=1, le=1_000_000)
    size: int = Field(24, ge=1, le=100)
    persona_id: Short = ""


class Filters(People, Window):
    q: Annotated[str, Field(max_length=500)] = ""
    semantic: bool = False
    platform_id: Short = ""
    adapter_id: Short = ""
    bot_id: Short = ""
    user_id: Short = ""
    group_id: Short = ""
    conversation_id: Short = ""
    source_session_id: Short = ""
    kind: Kind | None = None
    scope: Scope | None = None
    visibility: Literal["default", "private", "group", "public", "custom"] | None = None
    state: (
        Literal["active", "fading", "dormant", "archived", "superseded", "expired"]
        | None
    ) = None
    min_importance: Ratio = 0
    pinned: bool | None = None
    ids: list[RecordID] | None = Field(default=None, max_length=100)
    sort: Literal["updated_at", "created_at", "event_at", "importance"] = "updated_at"
    order: Literal["desc", "asc"] = "desc"


class Person(Form):
    identity: Origin


class PersonView(Person, View):
    """Read a profile without changing the identity or opening a lab query."""


class Profile(Person):
    profile_version: Annotated[str, Field(pattern="^[0-9a-f]{64}$")] | None = None
    name: Annotated[str, Field(max_length=80)] = ""
    aliases: list[Annotated[str, Field(max_length=80)]] = Field(
        default_factory=list, max_length=20
    )
    binding: Annotated[str, Field(max_length=80)] = ""
    confirm: bool


class Graph(View):
    q: Short = ""
    persona_id: Short = ""
    user_id: Short = ""
    group_id: Short = ""
    kind: NodeKind | None = None
    focus: Annotated[str, Field(max_length=2700)] = ""
    limit: int = Field(90, ge=10, le=250)


class Lab(Window, Person):
    text: Annotated[str, Field(min_length=1, max_length=768)]
    budget: int | None = Field(None, ge=0, le=8000)
    mode: Literal["auto", "keyword", "dense", "hybrid", "deep"] = "keyword"
    rerank: bool = False
    recent: list[Short] = Field(default_factory=list, max_length=4)
    allow_models: bool = False


class Lifecycle(View):
    days: int = Field(30, ge=0, le=3650)


class Usage(Window, View):
    persona_id: Short = ""
    model: Short = ""
    task: Literal["", "recall", "extract", "embedding", "rerank", "deep", "tool"] = ""


class RebindPersona(Form):
    source: Short
    target: Short
    source_version: Short
    target_version: Short
    keep_separate: bool = False
    confirm: bool


class Configure(Form):
    values: dict[str, Any]
    version: Short
    confirm: bool


class PromptPreview(Form):
    field: Short
    values: dict[str, Any]


class Operation(Form):
    action: Literal[
        "backup",
        "restore",
        "remove_backup",
        "reindex",
        "maintain",
        "summarize",
        "check",
        "retry",
        "retry_failed",
        "ignore_failed",
    ]
    name: Short = ""
    id: RecordID | None = None
    confirm: bool = False


class RoleFacts(Form):
    persona_id: Short = ""
    caller: Short = ""
    kind: Literal["", "event", "work", "diary"] = ""
    q: Short = ""
    after: Short = ""
    limit: Annotated[int, Field(ge=1, le=100)] = 20


class RoleFactAction(Form):
    receipt: Short
    revision: RecordID
    updated_at: float
    action: Literal["archive", "restore", "delete", "restrict"]
    confirm: bool


FORMS: dict[str, type[Form]] = {
    "role_facts": RoleFacts,
    "role_fact_action": RoleFactAction,
    "overview": View,
    "memories": Filters,
    "detail": Item,
    "save": Save,
    "batch": Batch,
    "purge": Purge,
    "purge_options": PurgeOptions,
    "export": Filters,
    "import": Import,
    "people": People,
    "personas": Form,
    "rebind_persona": RebindPersona,
    "qq_display": QQDisplay,
    "person": PersonView,
    "profile": Profile,
    "graph": Graph,
    "lab": Lab,
    "lifecycle": Lifecycle,
    "usage": Usage,
    "settings": View,
    "preview_prompt": PromptPreview,
    "configure": Configure,
    "maintenance": Operation,
    "diagnostics": View,
}
