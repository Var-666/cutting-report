CREATE TABLE business_configuration (
    singleton smallint PRIMARY KEY CHECK (singleton = 1),
    revision bigint NOT NULL CHECK (revision > 0),
    configuration jsonb NOT NULL CHECK (jsonb_typeof(configuration) = 'object'),
    initialized_by text NOT NULL CHECK (initialized_by IN ('install','legacy_import')),
    verified_at timestamptz,
    initialized_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by text NOT NULL CHECK (btrim(updated_by) <> '')
);
