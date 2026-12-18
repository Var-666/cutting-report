from collections.abc import Iterator
from pathlib import Path

import pytest

from app.modules.welding.service import WeldingService
from app.runtime.application import build_runtime
from tests.site import isolated_site
from tests.welding_source import welding_source


@pytest.fixture
def welding(tmp_path: Path) -> Iterator[WeldingService]:
    with welding_source() as source, isolated_site(tmp_path, source) as site:
        runtime = build_runtime(site.deployment, role="worker")
        try:
            with runtime.configuration_runtime.operation():
                yield runtime.database_runtime.current_context.lines["welding"].service
        finally:
            runtime.close()
