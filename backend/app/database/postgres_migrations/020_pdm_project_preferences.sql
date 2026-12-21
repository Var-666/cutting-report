CREATE TABLE app_state.pdm_project_preferences (
    user_id TEXT COLLATE "C" NOT NULL REFERENCES app_state.users (user_id) ON DELETE CASCADE,
    source_identity TEXT COLLATE "C" NOT NULL,
    project_ids TEXT[] NOT NULL CHECK (cardinality(project_ids) BETWEEN 1 AND 1800),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, source_identity)
);
