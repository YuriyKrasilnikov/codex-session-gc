# Copyright (c) 2026
"""Versioned local registry. All derived indexes can be recreated with REINDEX."""

SCHEMA_VERSION = 1
SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE registry_config (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    schema_version INTEGER NOT NULL, service_roots TEXT NOT NULL
) STRICT;
CREATE TABLE grants (
    actor TEXT PRIMARY KEY, project TEXT NOT NULL, revision TEXT NOT NULL,
    rights TEXT NOT NULL, roots TEXT NOT NULL, sessions TEXT NOT NULL,
    current_session TEXT, current_actor TEXT
) STRICT;
CREATE TABLE batches (
    group_id TEXT PRIMARY KEY, project TEXT NOT NULL, label TEXT NOT NULL,
    done INTEGER NOT NULL, remaining INTEGER NOT NULL
) STRICT;
CREATE TABLE versions (
    version_id TEXT PRIMARY KEY, resource_id TEXT NOT NULL,
    device TEXT NOT NULL, inode TEXT NOT NULL, owner TEXT NOT NULL, pending TEXT,
    revision TEXT NOT NULL, removed INTEGER NOT NULL DEFAULT 0, ambiguous INTEGER NOT NULL,
    reserved INTEGER NOT NULL DEFAULT 0
) STRICT;
CREATE INDEX by_resource ON versions(resource_id);
CREATE INDEX physical ON versions(device,inode);
CREATE TABLE claims (
    seq INTEGER PRIMARY KEY, project TEXT NOT NULL, version_id TEXT NOT NULL
    REFERENCES versions, path TEXT NOT NULL, group_id TEXT NOT NULL REFERENCES batches,
    task TEXT NOT NULL, producer TEXT NOT NULL, purpose TEXT NOT NULL, tags TEXT NOT NULL,
    review_at TEXT, session TEXT, participant TEXT, call TEXT
) STRICT;
CREATE INDEX by_version ON claims(version_id,project);
CREATE INDEX by_group ON claims(group_id,seq);
CREATE INDEX by_address ON claims(path,project);
CREATE INDEX by_due ON claims(project,review_at);
CREATE TABLE decisions (
    project TEXT NOT NULL, version_id TEXT NOT NULL REFERENCES versions,
    keep INTEGER NOT NULL DEFAULT 0, candidate INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(project,version_id)
) STRICT;
CREATE INDEX by_hold ON decisions(version_id,keep);
CREATE TABLE uses (
    project TEXT NOT NULL, version_id TEXT NOT NULL REFERENCES versions,
    task TEXT NOT NULL, PRIMARY KEY(project,version_id,task)
) STRICT;
CREATE INDEX consumers ON uses(version_id);
CREATE TABLE links (
    project TEXT NOT NULL, version_id TEXT NOT NULL REFERENCES versions,
    target TEXT NOT NULL REFERENCES versions, kind TEXT NOT NULL, reproduction TEXT,
    PRIMARY KEY(project,version_id,target,kind)
) STRICT;
CREATE INDEX by_source ON links(version_id,kind);
CREATE INDEX by_target ON links(target,kind);
CREATE TABLE facts (
    seq INTEGER PRIMARY KEY, event_key TEXT NOT NULL UNIQUE, project TEXT NOT NULL,
    actor TEXT NOT NULL, version_id TEXT NOT NULL REFERENCES versions, observed_at TEXT NOT NULL,
    detail TEXT NOT NULL
) STRICT;
CREATE INDEX by_fact ON facts(project,version_id,seq);
CREATE TABLE replies (
    project TEXT NOT NULL, request_key TEXT NOT NULL, fingerprint TEXT NOT NULL,
    result TEXT NOT NULL, PRIMARY KEY(project,request_key)
) STRICT;
CREATE TABLE registry_pages (
    token TEXT PRIMARY KEY, project TEXT NOT NULL, actor TEXT NOT NULL, revision TEXT NOT NULL,
    query TEXT NOT NULL, position INTEGER NOT NULL,
    UNIQUE(project,actor,revision,query,position)
) STRICT;
CREATE INDEX registry_page_project ON registry_pages(project);
CREATE TRIGGER invalidate_pages AFTER UPDATE ON versions BEGIN
    DELETE FROM registry_pages WHERE project IN (
        SELECT project FROM claims WHERE version_id=NEW.version_id
    );
END;
"""
