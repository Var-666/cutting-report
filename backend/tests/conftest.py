from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.site import Site, isolated_site


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    with isolated_site(tmp_path) as instance:
        yield instance
