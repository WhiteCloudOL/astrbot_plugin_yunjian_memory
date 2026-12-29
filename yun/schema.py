"""Authoritative SQLite schema for a new memory store."""

import sqlite3

from .origin import onebot_address

VERSION = 10
ORIGIN = """
    platform_id TEXT NOT NULL, adapter_id TEXT NOT NULL, bot_id TEXT NOT NULL,
    persona_id TEXT NOT NULL, user_id TEXT NOT NULL, group_id TEXT NOT NULL DEFAULT '',
    conversation_id TEXT NOT NULL DEFAULT '', source_session_id TEXT NOT NULL DEFAULT '',
    owner_id TEXT NOT NULL
"""
SCHEMA = f"""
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
    manual_archive INTEGER NOT NULL DEFAULT 0, subject_name TEXT NOT NULL DEFAULT ''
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
    turn_id TEXT NOT NULL DEFAULT '', timezone TEXT NOT NULL DEFAULT '',
    summary_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL,
    clock_known INTEGER NOT NULL DEFAULT 0,
    CHECK(processed=0 OR text=''),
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
CREATE TABLE buffers(thread TEXT PRIMARY KEY, ready_at REAL NOT NULL);
CREATE INDEX buffers_ready ON buffers(ready_at);
CREATE TABLE usage(
    id INTEGER PRIMARY KEY, at REAL NOT NULL, persona_id TEXT NOT NULL, task TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '', input INTEGER NOT NULL DEFAULT 0,
    output INTEGER NOT NULL DEFAULT 0, estimated_input INTEGER NOT NULL DEFAULT 0,
    estimated_output INTEGER NOT NULL DEFAULT 0, injected INTEGER NOT NULL DEFAULT 0,
    cache_read INTEGER, cache_miss INTEGER, cache_write INTEGER, cache_hits INTEGER NOT NULL DEFAULT 0,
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
CREATE INDEX evidence_waiting ON evidence(at,id) WHERE processed=0;
CREATE INDEX job_failure ON jobs(updated_at,id) WHERE state='failed';
CREATE TABLE failure_counts(category TEXT PRIMARY KEY, total INTEGER NOT NULL, last_at REAL NOT NULL);
CREATE TABLE turn_links(
    uid TEXT PRIMARY KEY, history_id INTEGER NOT NULL, origin_hash TEXT NOT NULL
);
CREATE INDEX turn_history ON turn_links(history_id);
CREATE TABLE memory_sources(
    memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    uid TEXT NOT NULL, PRIMARY KEY(memory_id,uid)
);
CREATE INDEX source_claims ON memory_sources(uid,memory_id);
CREATE INDEX job_thread_queue ON jobs(thread) WHERE state='running';
CREATE INDEX pending_order ON evidence(thread,id,job_id) WHERE processed=0;
CREATE TABLE job_reports(
    job_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    total INTEGER NOT NULL DEFAULT 0, processed INTEGER NOT NULL DEFAULT 0,
    submitted INTEGER NOT NULL DEFAULT 0, selected INTEGER NOT NULL DEFAULT 0,
    filtered INTEGER NOT NULL DEFAULT 0, invalid INTEGER NOT NULL DEFAULT 0,
    added INTEGER NOT NULL DEFAULT 0, revised INTEGER NOT NULL DEFAULT 0,
    merged INTEGER NOT NULL DEFAULT 0, summaries INTEGER NOT NULL DEFAULT 0,
    limited INTEGER NOT NULL DEFAULT 0, first_at REAL, last_at REAL
);
CREATE INDEX summary_pending ON evidence(summary_id,thread) WHERE summary_id IS NOT NULL;
CREATE TABLE persona_bindings(
    slot TEXT PRIMARY KEY, name TEXT NOT NULL, host_key TEXT UNIQUE
);
CREATE INDEX evidence_persona ON evidence(persona_id, processed);
"""


def install_windows(conn: sqlite3.Connection) -> None:
    """Keep transient speaker hints separate from durable, ID-only dependencies."""
    # Preserve only opaque dependencies after the raw evidence retention period.
    # This also runs against old snapshots before the live deletion barrier.
    if not conn.execute(
        "SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='onebot_links'"
    ).fetchone():
        conn.execute(
            "CREATE TABLE onebot_links(uid TEXT PRIMARY KEY,address TEXT NOT NULL) WITHOUT ROWID"
        )
        rows = conn.execute(
            "SELECT uid,adapter_id,bot_id,group_id,user_id,"
            "CASE role WHEN 'assistant' THEN reply_to ELSE message_id END "
            "FROM evidence WHERE platform_id='aiocqhttp'"
        )
        conn.executemany(
            "INSERT INTO onebot_links VALUES(?,?)",
            (
                (uid, address)
                for uid, *parts in rows
                if (address := onebot_address(*parts))
            ),
        )
        conn.execute("CREATE INDEX onebot_source ON onebot_links(address)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS job_review("
        "job_id INTEGER NOT NULL REFERENCES job_reports(job_id) ON DELETE CASCADE,"
        "reason TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY(job_id,reason)) WITHOUT ROWID"
    )
    if "subject_name" not in {
        r[1] for r in conn.execute("PRAGMA table_info(memories)")
    }:
        conn.execute(
            "ALTER TABLE memories ADD COLUMN subject_name TEXT NOT NULL DEFAULT ''"
        )
    if "link_revision" not in {
        r[1] for r in conn.execute("PRAGMA table_info(profiles)")
    }:
        conn.execute(
            "ALTER TABLE profiles ADD COLUMN link_revision TEXT NOT NULL DEFAULT ''"
        )
        conn.execute(
            "UPDATE profiles SET link_revision=lower(hex(randomblob(16))) WHERE binding<>''"
        )
    conn.execute("""CREATE TRIGGER IF NOT EXISTS profile_link_insert AFTER INSERT ON profiles
        WHEN new.binding<>'' AND new.link_revision='' BEGIN UPDATE profiles SET link_revision=lower(hex(randomblob(16)))
        WHERE owner_id=new.owner_id AND persona_id=new.persona_id; END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS profile_link_update AFTER UPDATE OF binding ON profiles
        WHEN new.binding<>old.binding BEGIN UPDATE profiles SET link_revision=lower(hex(randomblob(16)))
        WHERE owner_id=new.owner_id AND persona_id=new.persona_id; END""")
    if "clock_known" not in {r[1] for r in conn.execute("PRAGMA table_info(evidence)")}:
        conn.execute(
            "ALTER TABLE evidence ADD COLUMN clock_known INTEGER NOT NULL DEFAULT 0"
        )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS window_inputs("
        "evidence_id INTEGER PRIMARY KEY REFERENCES evidence(id) ON DELETE CASCADE,"
        "bucket TEXT NOT NULL,label TEXT NOT NULL DEFAULT '',mention TEXT NOT NULL DEFAULT '')"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS window_order ON window_inputs(bucket,evidence_id)"
    )
    conn.execute(
        "CREATE VIEW IF NOT EXISTS pending_window AS "
        "SELECT e.*,w.bucket,w.label,w.mention FROM window_inputs w "
        "JOIN evidence e ON e.id=w.evidence_id WHERE e.processed=0"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS event_participants("
        "memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,"
        "owner_id TEXT NOT NULL,user_id TEXT NOT NULL,PRIMARY KEY(memory_id,owner_id))"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS event_owner ON event_participants(owner_id,memory_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS event_user ON event_participants(user_id,memory_id)"
    )
    # Older edits recorded an admin source but not the original attribution.
    # Only trace intact, same-owner predecessor chains. A nickname, similar
    # text or a shared family after a merge cannot establish authorship.
    edits = conn.execute(
        "WITH RECURSIVE edits AS ("
        " SELECT e.id,e.supersedes,p.source FROM memories e JOIN memories p ON p.id=e.supersedes "
        " WHERE e.source='admin' AND e.id>p.id AND e.family=p.family "
        " AND e.owner_id=p.owner_id AND e.persona_id=p.persona_id),"
        " origins(id,parent,source) AS ("
        " SELECT id,supersedes,CASE WHEN source IN ('window','admin_window')"
        " THEN 'admin_window' ELSE 'admin_summary' END FROM edits "
        " WHERE source IN ('window','summary','admin_window','admin_summary') "
        " UNION ALL SELECT e.id,e.supersedes,o.source FROM origins o JOIN edits e ON e.supersedes=o.id)"
        " SELECT id,parent,source FROM origins ORDER BY id"
    ).fetchall()
    if edits:
        conn.executemany(
            "INSERT OR IGNORE INTO memory_sources SELECT ?,uid FROM memory_sources WHERE memory_id=?",
            ((mid, parent) for mid, parent, _ in edits),
        )
        conn.executemany(
            "UPDATE memories SET source=?,revision=revision+1 WHERE id=?",
            ((kind, mid) for mid, _, kind in edits),
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS memory_group ON memories(group_id,updated_at DESC,id DESC)"
    )
    # A location inside the approved summary, never a second copy of user text.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS event_speakers("
        "memory_id INTEGER NOT NULL, owner_id TEXT NOT NULL, "
        "pos INTEGER NOT NULL CHECK(pos>=0), width INTEGER NOT NULL CHECK(width>0), "
        "said_at REAL NOT NULL, PRIMARY KEY(memory_id,owner_id), "
        "FOREIGN KEY(memory_id,owner_id) REFERENCES event_participants(memory_id,owner_id) "
        "ON DELETE CASCADE) WITHOUT ROWID"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS memory_topics("
        "token BLOB NOT NULL, memory_id INTEGER NOT NULL, uid TEXT NOT NULL, "
        "PRIMARY KEY(token,memory_id,uid), "
        "FOREIGN KEY(memory_id,uid) REFERENCES memory_sources(memory_id,uid) "
        "ON DELETE CASCADE) WITHOUT ROWID"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS topic_source ON memory_topics(memory_id,uid)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS memory_targets("
        "memory_id INTEGER PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,"
        "precision TEXT NOT NULL CHECK(precision IN ('day','minute')),zone TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS plan_origin ON memories("
        "audience,owner_id,persona_id,group_id,source_session_id,valid_from DESC,id DESC) "
        "WHERE plan_status<>'' AND state NOT IN ('superseded','expired','deleted')"
    )


def create(conn: sqlite3.Connection) -> None:
    """Install an empty store within the caller's transaction."""
    for statement in SCHEMA.split(";"):
        if statement.strip():
            conn.execute(statement)
    conn.execute(f"PRAGMA user_version={VERSION}")
