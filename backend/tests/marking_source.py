"""Local HTTP stand-in for the two read-only SmartCutAPI feeds."""
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlsplit
from uuid import UUID


@dataclass
class MarkingSource:
    url: str = ''
    calls: list[tuple[str, dict]] = field(default_factory=list)
    tasks: list[dict] = field(default_factory=list)
    buckets: list[dict] = field(default_factory=list)
    code: int = 0


@contextmanager
def marking_source(day: date) -> Iterator[MarkingSource]:
    source = MarkingSource()
    for i in range(4):
        source.tasks.append(dict(
            Guid=str(UUID(int=i + 1)), Nc_name=f'/private/TEST01  T1 T1-ZP{i}.txt',
            Startcut_time=f'{day}T{8+i:02}:10:00.1234567', Finishcut_time=f'{day}T{8+i:02}:40:00.1234567',
            Marking_length=10000.0 + i * 1000, Rapidmove_length=900.0,
        ))
    source.buckets.append(dict(Create_time=f'{day}T13:31:02', Running_seconds=1120,
                               Idle_seconds=120, Error_seconds=370, Marking_seconds=540))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            url = urlsplit(self.path)
            params = parse_qs(url.query)
            source.calls.append((url.path, params))
            if url.path == '/SmartCutAPI/GetStatisticNCNew':
                rows = source.tasks
            elif url.path == '/SmartCutAPI/GetStatisticTimeNew':
                rows = source.buckets
            else:
                self.send_error(404)
                return
            start, end = params['startTime'][0], params['endTime'][0]
            data = [row for row in rows if start <= (row.get('Startcut_time') or row['Create_time']).replace('T', ' ') <= end]
            body = json.dumps(dict(Code=source.code, Message=None, Data=data)).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        source.url = f'http://127.0.0.1:{server.server_port}/SmartCutAPI/'
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield source
        finally:
            server.shutdown()
            thread.join()
