CREATE TABLE pdm_catalog_snapshots (
    snapshot_id TEXT COLLATE "C" PRIMARY KEY,
    revision BIGINT NOT NULL UNIQUE CHECK (revision > 0),
    payload_hash TEXT NOT NULL
);

CREATE TABLE pdm_catalog_projects (
    project_id TEXT COLLATE "C" PRIMARY KEY,
    project_name TEXT NOT NULL,
    ship_no TEXT,
    payload JSONB NOT NULL
);

CREATE TABLE pdm_catalog_directories (
    project_id TEXT COLLATE "C" NOT NULL REFERENCES pdm_catalog_projects(project_id),
    catalog_id TEXT COLLATE "C" NOT NULL,
    parent_id TEXT COLLATE "C",
    title TEXT NOT NULL,
    sort_sn DOUBLE PRECISION,
    payload JSONB NOT NULL,
    PRIMARY KEY (project_id, catalog_id)
);

CREATE TABLE pdm_catalog_files (
    document_id TEXT COLLATE "C" PRIMARY KEY,
    project_id TEXT COLLATE "C" NOT NULL,
    catalog_id TEXT COLLATE "C" NOT NULL,
    document_no TEXT NOT NULL,
    version_id TEXT COLLATE "C" NOT NULL,
    payload JSONB NOT NULL,
    FOREIGN KEY (project_id, catalog_id) REFERENCES pdm_catalog_directories(project_id, catalog_id)
);

CREATE INDEX idx_pdm_catalog_files_directory ON pdm_catalog_files(project_id, catalog_id, document_no, document_id);
