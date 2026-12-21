CREATE TABLE app_state.project_issues (
    author_id TEXT COLLATE "C" NOT NULL REFERENCES app_state.users (user_id),
    author_name TEXT NOT NULL,
    issue_id UUID NOT NULL DEFAULT gen_random_uuid(),
    title TEXT NOT NULL CHECK (char_length(btrim(title)) BETWEEN 1 AND 160),
    notes TEXT NOT NULL DEFAULT '' CHECK (char_length(notes) <= 2000),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMPTZ,
    revision BIGINT NOT NULL DEFAULT 1,
    PRIMARY KEY (issue_id)
);
