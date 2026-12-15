"""Known P2 sources matching the deployed hashes, independent of current settings."""
from pathlib import Path
from shutil import copyfile

# backend/app/config.py and docker_runtime.py at 1260646f885984deecee092247a67fae8482b580.
P2_FIXTURES = Path(__file__).parent / 'fixtures/p2'


def install_p2_sources(target: Path, names) -> None:
    application = Path(__file__).resolve().parents[1] / 'app'
    for name in names:
        fixture = P2_FIXTURES / f'{name}.py.fixture'
        source = fixture if fixture.is_file() else application / f'{name}.py'
        copyfile(source, target / f'{name}.py')
