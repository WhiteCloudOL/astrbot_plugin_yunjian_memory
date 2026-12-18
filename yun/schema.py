"""Ordered, transactional schema upgrades for authoritative local data."""

import sqlite3

VERSION = 8
ORIGIN = """
    platform_id TEXT NOT NULL, adapter_id TEXT NOT NULL, bot_id TEXT NOT NULL,
    persona_id TEXT NOT NULL, user_id TEXT NOT NULL, group_id TEXT NOT NULL DEFAULT '',
    conversation_id TEXT NOT NULL DEFAULT '', source_session_id TEXT NOT NULL DEFAULT '',
    owner_id TEXT NOT NULL
"""
BASE = f"""
CREATE TABLE memories(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT NOT NULL UNIQUE, family TEXT NOT NULL, {ORIGIN},
    scope TEXT NOT NULL, visibility TEXT NOT NULL, audience TEXT NOT NULL,
    text TEXT NOT NULL, kind TEXT NOT NULL, subject TEXT NOT NULL DEFAULT 'self',
    attribute TEXT NOT NULL DEFAULT '', value TEXT NOT NULL DEFAULT '',
    polarity INTEGER NOT NULL DEFAULT 1 CHECK(polarity IN (-1,1)),
    plan_status TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'active',
    pinned INTEGER NOT NULL DEFAULT 0, importance REAL NOT NULL CHECK(importance BETWEEN 0 AND 1),
    confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1),
    event_at REAL NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
    valid_from REAL NOT NULL, valid_to REAL,
    reinforced_at REAL NOT NULL, stability REAL NOT NULL DEFAULT 1,
    reinforcements INTEGER NOT NULL DEFAULT 0, last_round TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL, supersedes INTEGER REFERENCES memories(id) ON DELETE SET NULL,
    revision INTEGER NOT NULL DEFAULT 1, dedup_key TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '', recalled_at REAL,
    manual_archive INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX memory_access ON memories(audience, state, event_at DESC);
CREATE INDEX memory_slot ON memories(audience, owner_id, subject, attribute, valid_from DESC);
CREATE INDEX memory_hash ON memories(audience, owner_id, dedup_key, valid_from DESC);
CREATE INDEX memory_family ON memories(family, valid_from DESC);
CREATE INDEX memory_owner ON memories(owner_id, persona_id, updated_at DESC);
CREATE INDEX memory_user ON memories(user_id, updated_at DESC);
CREATE INDEX memory_bot ON memories(platform_id,adapter_id,bot_id,persona_id,scope);
CREATE INDEX memory_persona ON memories(persona_id, updated_at DESC);
CREATE INDEX memory_thread ON memories(source_session_id,conversation_id);
CREATE INDEX memory_updated ON memories(updated_at DESC);
CREATE INDEX memory_created ON memories(created_at DESC);
CREATE INDEX memory_state ON memories(state, updated_at DESC);
CREATE INDEX memory_plan ON memories(audience,plan_status,event_at DESC);
CREATE INDEX memory_expiry ON memories(valid_to) WHERE valid_to IS NOT NULL;
CREATE TABLE entities(
    memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    name TEXT NOT NULL, kind TEXT NOT NULL, relation TEXT NOT NULL,
    PRIMARY KEY(memory_id, name, kind, relation)
);
CREATE INDEX entity_lookup ON entities(name, memory_id);
CREATE TABLE connections(
    first_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    second_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    reason TEXT NOT NULL, PRIMARY KEY(first_id,second_id)
);
CREATE INDEX related_reverse ON connections(second_id);
CREATE INDEX memory_prior ON memories(supersedes);
CREATE TABLE jobs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, thread TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL, updated_at REAL NOT NULL, ready_at REAL NOT NULL,
    error TEXT NOT NULL DEFAULT '', ticket TEXT NOT NULL DEFAULT ''
);
CREATE INDEX jobs_available ON jobs(state,ready_at);
CREATE INDEX jobs_thread ON jobs(thread,state);
CREATE TABLE evidence(
    id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT NOT NULL UNIQUE, {ORIGIN},
    message_id TEXT NOT NULL, text TEXT NOT NULL, sender TEXT NOT NULL, at REAL NOT NULL,
    role TEXT NOT NULL, reply_to TEXT NOT NULL DEFAULT '', thread TEXT NOT NULL,
    job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL,
    processed INTEGER NOT NULL DEFAULT 0, provider TEXT NOT NULL DEFAULT '',
    UNIQUE(thread,message_id,role)
);
CREATE INDEX evidence_queue ON evidence(thread,processed,job_id,at);
CREATE INDEX evidence_owner ON evidence(owner_id,persona_id,at);
CREATE INDEX evidence_job ON evidence(job_id);
CREATE INDEX evidence_age ON evidence(at);
CREATE TABLE memory_evidence(
    memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    evidence_id INTEGER NOT NULL REFERENCES evidence(id) ON DELETE CASCADE,
    PRIMARY KEY(memory_id,evidence_id)
);
CREATE TABLE profiles(
    owner_id TEXT NOT NULL, persona_id TEXT NOT NULL, name TEXT NOT NULL DEFAULT '',
    aliases TEXT NOT NULL DEFAULT '[]', binding TEXT NOT NULL DEFAULT '',
    platform_id TEXT NOT NULL, adapter_id TEXT NOT NULL, bot_id TEXT NOT NULL, user_id TEXT NOT NULL,
    PRIMARY KEY(owner_id, persona_id)
);
CREATE INDEX profile_binding ON profiles(binding,persona_id);
CREATE TABLE pauses(owner_id TEXT PRIMARY KEY, at REAL NOT NULL);
CREATE TABLE erasures(kind TEXT NOT NULL, key TEXT NOT NULL, at REAL NOT NULL,
    PRIMARY KEY(kind,key));
"""
OPERATIONS = """
CREATE TABLE buffers(thread TEXT PRIMARY KEY, ready_at REAL NOT NULL);
CREATE INDEX buffers_ready ON buffers(ready_at);
CREATE TABLE usage(
    id INTEGER PRIMARY KEY, at REAL NOT NULL, persona_id TEXT NOT NULL, task TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '', input INTEGER NOT NULL DEFAULT 0,
    output INTEGER NOT NULL DEFAULT 0, estimated_input INTEGER NOT NULL DEFAULT 0,
    estimated_output INTEGER NOT NULL DEFAULT 0, injected INTEGER NOT NULL DEFAULT 0,
    cache_read INTEGER, cache_miss INTEGER, cache_hits INTEGER NOT NULL DEFAULT 0,
    cache_checks INTEGER NOT NULL DEFAULT 0, elapsed_ms REAL NOT NULL DEFAULT 0,
    success INTEGER NOT NULL DEFAULT 1, degraded INTEGER NOT NULL DEFAULT 0,
    calls INTEGER NOT NULL DEFAULT 0, hits INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX usage_time ON usage(at);
CREATE INDEX usage_task ON usage(task, at);
CREATE TABLE quotas(day TEXT PRIMARY KEY, calls INTEGER NOT NULL DEFAULT 0);
CREATE TABLE maintenance(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE decisions(
    token TEXT PRIMARY KEY, owner_id TEXT NOT NULL, thread TEXT NOT NULL,
    action TEXT NOT NULL, targets TEXT NOT NULL, expires REAL NOT NULL
);
CREATE INDEX decision_owner ON decisions(owner_id);
CREATE TABLE activity_days(
    owner_id TEXT NOT NULL, persona_id TEXT NOT NULL, day TEXT NOT NULL, count INTEGER NOT NULL,
    last_at REAL NOT NULL, PRIMARY KEY(owner_id,persona_id,day)
);
"""

CAPTURE = """
ALTER TABLE evidence ADD COLUMN turn_id TEXT NOT NULL DEFAULT '';
CREATE INDEX evidence_waiting ON evidence(at,id) WHERE processed=0;
CREATE INDEX job_failure ON jobs(updated_at,id) WHERE state='failed';
CREATE TABLE failure_counts(category TEXT PRIMARY KEY, total INTEGER NOT NULL, last_at REAL NOT NULL);
UPDATE jobs SET error='LegacyFailure' WHERE (state='failed' OR error<>'') AND
    error NOT IN ('TimeoutError','OperationalError','IntegrityError','OSError',
                  'ValueError','RuntimeError','CancelledError','Interrupted');
INSERT INTO failure_counts SELECT error,count(*),max(updated_at)
    FROM jobs WHERE state='failed' GROUP BY error;
CREATE TABLE turn_links(
    uid TEXT PRIMARY KEY, history_id INTEGER NOT NULL, origin_hash TEXT NOT NULL
);
CREATE INDEX turn_history ON turn_links(history_id);
CREATE TABLE memory_sources(
    memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    uid TEXT NOT NULL, PRIMARY KEY(memory_id,uid)
);
CREATE INDEX source_claims ON memory_sources(uid,memory_id);
INSERT INTO memory_sources SELECT l.memory_id,e.uid FROM memory_evidence l
    JOIN evidence e ON l.evidence_id=e.id;
INSERT INTO memory_sources SELECT m.id,'legacy:'||m.uid FROM memories m
    WHERE NOT EXISTS(SELECT 1 FROM memory_sources s WHERE s.memory_id=m.id);
"""


ACCOUNTING = """
ALTER TABLE usage ADD COLUMN cache_write INTEGER;
CREATE INDEX job_thread_queue ON jobs(thread) WHERE state='running';
CREATE INDEX pending_order ON evidence(thread,id,job_id) WHERE processed=0;
"""


REPORTS = """
CREATE TABLE job_reports(
    job_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    total INTEGER NOT NULL DEFAULT 0, processed INTEGER NOT NULL DEFAULT 0,
    submitted INTEGER NOT NULL DEFAULT 0, selected INTEGER NOT NULL DEFAULT 0,
    filtered INTEGER NOT NULL DEFAULT 0, invalid INTEGER NOT NULL DEFAULT 0,
    added INTEGER NOT NULL DEFAULT 0, revised INTEGER NOT NULL DEFAULT 0,
    merged INTEGER NOT NULL DEFAULT 0, summaries INTEGER NOT NULL DEFAULT 0
);
ALTER TABLE evidence ADD COLUMN summary_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL;
CREATE INDEX summary_pending ON evidence(summary_id,thread) WHERE summary_id IS NOT NULL;
"""


WINDOWS = """
ALTER TABLE evidence ADD COLUMN timezone TEXT NOT NULL DEFAULT '';
ALTER TABLE job_reports ADD COLUMN limited INTEGER NOT NULL DEFAULT 0;
ALTER TABLE job_reports ADD COLUMN first_at REAL;
ALTER TABLE job_reports ADD COLUMN last_at REAL;
"""


CAPTURE_SCOPE = """
ALTER TABLE evidence ADD COLUMN capture_scope TEXT NOT NULL DEFAULT ''
    CHECK(capture_scope IN ('','session','persona_user','user'));
UPDATE evidence SET capture_scope='session' WHERE processed=0;
"""


PERSONA_BINDINGS = """
CREATE TABLE persona_bindings(
    slot TEXT PRIMARY KEY, name TEXT NOT NULL, host_key TEXT UNIQUE
);
CREATE INDEX evidence_persona ON evidence(persona_id, processed);
"""


def migrate(conn: sqlite3.Connection, previous: int) -> None:
    """Apply missing steps inside the caller's transaction.

    Args:
        conn: An exclusive writer, with foreign keys enabled.
        previous: Last committed schema revision.
    """
    for number, script in enumerate(
        (
            BASE,
            OPERATIONS,
            CAPTURE,
            ACCOUNTING,
            REPORTS,
            WINDOWS,
            CAPTURE_SCOPE,
            PERSONA_BINDINGS,
        ),
        1,
    ):
        if previous >= number:
            continue
        for sql in script.split(";"):
            if sql.strip():
                conn.execute(sql)
        conn.execute(f"PRAGMA user_version={number}")
