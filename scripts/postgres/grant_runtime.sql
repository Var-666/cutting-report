-- Run as cutting_migrator after schema initialization, before P5 runtime cutover.
BEGIN;
GRANT USAGE ON SCHEMA app_state TO cutting_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON
  app_state.admin_role_audits,
  app_state.alarm_incidents,
  app_state.alarm_reports,
  app_state.alarm_source_events,
  app_state.alarm_sync_state,
  app_state.analysis_generations,
  app_state.analysis_source_versions,
  app_state.auth_sessions,
  app_state.sso_requests,
  app_state.background_schedules,
  app_state.background_tasks,
  app_state.cutting_dispatches,
  app_state.cutting_downloads,
  app_state.cutting_file_dispatch_status,
  app_state.database_monitors,
  app_state.database_monitor_incidents,
  app_state.email_deliveries,
  app_state.email_delivery_resolutions,
  app_state.energy_daily_snapshots,
  app_state.energy_history_queue,
  app_state.leadership_month_snapshots,
  app_state.llm_usage_calls,
  app_state.llm_usage_totals,
  app_state.llm_usage_tracking,
  app_state.llm_waiters,
  app_state.process_leases,
  app_state.pdm_catalog_snapshots,
  app_state.pdm_catalog_projects,
  app_state.pdm_catalog_directories,
  app_state.pdm_catalog_files,
  app_state.query_tasks,
  app_state.report_analyses,
  app_state.report_definitions,
  app_state.report_jobs,
  app_state.report_schedules,
  app_state.report_snapshots,
  app_state.report_templates,
  app_state.reports,
  app_state.retention_file_deletions,
  app_state.scheduled_report_runs,
  app_state.users,
  app_state.workshop_confirmation_audits,
  app_state.workshop_confirmations,
  app_state.workshop_report_items,
  app_state.workshop_reports
TO cutting_app;
GRANT SELECT ON app_state._postgres_schema_migrations,
    app_state._sqlite_imports, app_state._sqlite_schema_versions,
    app_state.workshop_source_correction_audits TO cutting_app;
GRANT USAGE, SELECT ON SEQUENCE app_state.llm_usage_calls_id_seq,
    app_state.report_analyses_insertion_order_seq,
    app_state.report_snapshots_insertion_order_seq TO cutting_app;
DO $$
BEGIN
    -- Legacy 016/017 installations still require these grants before cutover.
    IF to_regclass('app_state.system_incidents') IS NOT NULL THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON app_state.system_incidents, app_state.operations_samples TO cutting_app;
    END IF;
    IF to_regclass('app_state.access_roles') IS NOT NULL THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON app_state.access_roles TO cutting_app;
        GRANT SELECT, INSERT ON app_state.access_audits TO cutting_app;
    END IF;
    IF to_regclass('app_state.project_issues') IS NOT NULL THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON app_state.project_issues TO cutting_app;
    END IF;
    IF to_regclass('app_state.pdm_project_preferences') IS NOT NULL THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON app_state.pdm_project_preferences TO cutting_app;
    END IF;
    IF to_regclass('app_state.business_configuration') IS NOT NULL THEN
        GRANT SELECT, UPDATE (configuration, revision, updated_at, updated_by)
            ON app_state.business_configuration TO cutting_app;
    END IF;
END
$$;
COMMIT;
