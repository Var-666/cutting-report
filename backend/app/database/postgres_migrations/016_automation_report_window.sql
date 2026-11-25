ALTER TABLE report_schedules
    ADD COLUMN query_window jsonb,
    ADD COLUMN message_body text NOT NULL DEFAULT '';

ALTER TABLE scheduled_report_runs
    ADD COLUMN query_start text COLLATE "C",
    ADD COLUMN query_end text COLLATE "C",
    ADD COLUMN message_body text NOT NULL DEFAULT '';
