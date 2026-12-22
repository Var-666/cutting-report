-- Revision 0 is the existing local catalog. Later publications stamp only the affected files.
ALTER TABLE pdm_catalog_files ADD COLUMN catalog_revision bigint NOT NULL DEFAULT 0;
ALTER TABLE cutting_dispatches ADD COLUMN catalog_revision bigint NOT NULL DEFAULT 0;
ALTER TABLE email_deliveries ADD COLUMN archive_rebuild_count bigint NOT NULL DEFAULT 0;
