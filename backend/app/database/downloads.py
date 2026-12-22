from __future__ import annotations

import json

from app.database.postgres import PostgresRepository


class DownloadRepository(PostgresRepository):

    def save(self, item):
        with self.connect() as connection:
            connection.execute("""
                INSERT INTO cutting_downloads VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT(download_id) DO UPDATE SET
                    status=excluded.status, updated_at=excluded.updated_at, payload=excluded.payload
            """, (item["download_id"], item["document_id"], item["status"], item["created_at"],
                  item["updated_at"], json.dumps(item, ensure_ascii=False)))

    def get(self, download_id):
        with self.connect() as connection:
            row = connection.execute("SELECT payload FROM cutting_downloads WHERE download_id=%s", (download_id,)).fetchone()
        return json.loads(row['payload']) if row else None

    def find_latest(self, document_id, version_id, relative_path, source_identity):
        """Match the source and catalog revision even when two versions share a timestamp."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT payload FROM cutting_downloads
                WHERE document_id=%s AND status='downloaded'
                ORDER BY created_at DESC, download_id DESC
                """,
                (document_id,),
            ).fetchall()
        for row in rows:
            item = json.loads(row['payload'])
            if (
                item.get("source_identity") == source_identity
                and not item.get("file_deleted_at")
                and str(item.get("version_id") or "") == str(version_id or "")
                and str(item.get("relative_path") or "") == str(relative_path or "")
            ):
                return item
        return None

    def list_cleanup_candidates(self, cutoff):
        """Return completed files older than the retention cutoff.

        Cleanup metadata stays inside payload so the existing state schema and
        its status constraint remain compatible with already deployed databases.
        """
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT payload FROM cutting_downloads
                WHERE status='downloaded' AND updated_at <= %s
                  AND payload NOT LIKE '%%"file_deleted_at"%%'
                ORDER BY updated_at, download_id
                """,
                (cutoff,),
            ).fetchall()
        return [
            item
            for row in rows
            if not (item := json.loads(row['payload'])).get("file_deleted_at")
        ]

    def recover_interrupted(self, now):
        # Called once at application startup (the deployment uses one worker).
        with self.connect() as connection:
            rows = connection.execute("SELECT payload FROM cutting_downloads WHERE status='downloading'").fetchall()
            for row in rows:
                item = json.loads(row['payload'])
                item.update(status="failed", updated_at=now, error="服务重启中断下载，请重新下载；此前完成文件不受影响")
                connection.execute("UPDATE cutting_downloads SET status=%s, updated_at=%s, payload=%s WHERE download_id=%s",
                                   (item["status"], now, json.dumps(item, ensure_ascii=False), item["download_id"]))
