ALTER TABLE scheduled_report_runs ADD COLUMN report_scope jsonb;
ALTER TABLE alarm_reports ADD COLUMN source_name text COLLATE "C";

-- Failed reports have already released their incident links. Use the original
-- membership for all statuses and leave untraceable history unassigned.
WITH origins AS (
    SELECT r.report_id, min(e.source_name) AS source_name
    FROM alarm_reports r
    CROSS JOIN LATERAL json_array_elements_text(r.incident_ids_json::json) AS member(id)
    LEFT JOIN alarm_source_events e ON e.incident_id = member.id
    GROUP BY r.report_id
    HAVING count(DISTINCT e.source_name) = 1 AND bool_and(e.source_name IS NOT NULL)
)
UPDATE alarm_reports r SET source_name = origins.source_name
FROM origins WHERE r.report_id = origins.report_id;
