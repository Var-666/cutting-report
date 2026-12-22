CREATE TABLE access_roles (
    role_id text COLLATE "C" PRIMARY KEY,
    name text NOT NULL,
    permissions text[] NOT NULL,
    revision bigint NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX access_roles_name ON access_roles (lower(name));
ALTER TABLE users ADD COLUMN access_role_id text COLLATE "C" REFERENCES access_roles(role_id),
    ADD CONSTRAINT member_not_admin CHECK (access_role_id IS NULL OR role='worker');
CREATE INDEX users_access_role ON users (access_role_id) WHERE access_role_id IS NOT NULL;
CREATE TABLE access_audits (
    audit_id text COLLATE "C" PRIMARY KEY,
    actor_id text NOT NULL,
    actor_name text NOT NULL,
    action text NOT NULL,
    subject_id text NOT NULL,
    previous jsonb,
    updated jsonb,
    operated_at text NOT NULL
);
CREATE INDEX access_audits_time ON access_audits (operated_at DESC, audit_id DESC);
