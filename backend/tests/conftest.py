from hashlib import sha256

import pytest


pytest_plugins = ["tests.postgres_fixtures", "tests.automation_fixtures", "tests.web_fixtures", "tests.welding_statistics_fixtures"]


def pytest_addoption(parser):
    parser.addoption('--test-shard', help='Run one deterministic test shard as INDEX/COUNT (one-based).')


def pytest_collection_modifyitems(config, items):
    selected = config.getoption('--test-shard')
    if selected is None:
        return
    try:
        index, count = map(int, selected.split('/'))
        if not 1 <= index <= count:
            raise ValueError
    except ValueError as exc:
        raise pytest.UsageError('--test-shard requires INDEX/COUNT with 1 <= INDEX <= COUNT') from exc

    kept, deselected = [], []
    for item in items:
        key = int.from_bytes(sha256(item.nodeid.encode()).digest()[:8], 'big')
        (kept if key % count == index - 1 else deselected).append(item)
    config.hook.pytest_deselected(items=deselected)
    items[:] = kept
