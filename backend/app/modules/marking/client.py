from datetime import date, datetime, timedelta
from typing import Annotated, TypeVar
from urllib.parse import quote, urlencode
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, Field, NonNegativeInt, field_validator

from app.modules.marking.contracts import MarkingTask

SHANGHAI = ZoneInfo('Asia/Shanghai')
Length = Annotated[float, Field(ge=0, allow_inf_nan=False, strict=True)]


class MarkingUnavailable(ConnectionError):
    """The vendor did not provide a complete, usable response."""


class VendorTask(BaseModel):
    guid: UUID
    nc_name: str
    startcut_time: datetime
    finishcut_time: datetime | None
    marking_length: Length
    rapidmove_length: Length | None = None

    @field_validator('startcut_time', 'finishcut_time', mode='before')
    @classmethod
    def timestamp(cls, value: object) -> datetime | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError('任务时间无效')
        stamp = datetime.fromisoformat(value)
        return local_time(stamp) if stamp.year > 1 else None

    def completed(self) -> MarkingTask | None:
        end = self.finishcut_time
        if end is None:
            return None
        if end < self.startcut_time:
            raise MarkingUnavailable('划线任务结束时间早于开始时间')
        name = self.nc_name.replace('\\', '/').rsplit('/', 1)[-1]
        name = name.rsplit('.', 1)[0]
        parts = name.split(maxsplit=2)
        ship, section, program = parts if len(parts) == 3 else ('—', '—', name or '—')
        return MarkingTask(
            ship=ship, section=section, program=program,
            started_at=self.startcut_time, finished_at=end,
            length=self.marking_length / 1000,
            travel=None if self.rapidmove_length is None else self.rapidmove_length / 1000,
            seconds=(end - self.startcut_time).total_seconds(),
        )


def local_time(stamp: datetime) -> datetime:
    return stamp.astimezone(SHANGHAI).replace(tzinfo=None) if stamp.tzinfo else stamp


class TimeBucket(BaseModel):
    create_time: datetime
    running_seconds: NonNegativeInt
    idle_seconds: NonNegativeInt
    error_seconds: NonNegativeInt
    marking_seconds: NonNegativeInt

    @field_validator('create_time', mode='before')
    @classmethod
    def timestamp(cls, value: object) -> datetime:
        if not isinstance(value, str):
            raise ValueError('设备工时日期无效')
        return local_time(datetime.fromisoformat(value))


Row = TypeVar('Row', bound=BaseModel)


def read_rows(client: httpx.Client, method: str, start: date, end: date, model: type[Row]) -> list[Row]:
    query = urlencode({'startTime': f'{start} 00:00:00', 'endTime': f'{end} 23:59:59'}, quote_via=quote)
    try:
        response = client.get(f'{method}?{query}')
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError
        envelope = {k.lower(): v for k, v in body.items()}
        data = envelope.get('data')
        if type(envelope.get('code')) is not int or envelope['code'] != 0 or not isinstance(data, list):
            raise ValueError
        rows = []
        for row in data:
            if not isinstance(row, dict):
                raise ValueError
            rows.append(model.model_validate({k.lower(): v for k, v in row.items()}))
        return rows
    except httpx.HTTPStatusError as exc:
        raise MarkingUnavailable(f'划线机 {method} HTTP {exc.response.status_code}') from None
    except httpx.HTTPError as exc:
        raise MarkingUnavailable(f'划线机 {method} 连接异常 {type(exc).__name__}') from None
    except ValueError:
        raise MarkingUnavailable(f'划线机 {method} 返回数据无效') from None


def collect(base_url: str, start: date, end: date) -> dict:
    # Include overnight starts, then assign each completed GUID to its finish date.
    with httpx.Client(base_url=base_url, timeout=10, trust_env=False, follow_redirects=False) as client:
        tasks = read_rows(client, 'GetStatisticNCNew', start - timedelta(days=1), end, VendorTask)
        buckets = read_rows(client, 'GetStatisticTimeNew', start, end, TimeBucket)
    completed = {}
    for row in tasks:
        task = row.completed()
        if task and start <= task.finished_at.date() <= end:
            completed[str(row.guid)] = task.model_dump(mode='json')
    return {
        'tasks': completed,
        'buckets': {b.create_time.isoformat(): b.model_dump(mode='json') for b in buckets
                    if start <= b.create_time.date() <= end},
    }
