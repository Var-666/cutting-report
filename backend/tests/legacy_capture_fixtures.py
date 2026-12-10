"""Known P2 supervisor bytes, not the current supervisor or a new accepted hash."""
from pathlib import Path
from shutil import copyfile

# backend/app/docker_runtime.py at 1260646f885984deecee092247a67fae8482b580.
# SHA-256 bc7d3b1aaaaab508608c01916d1bf8cb5b9079b7bb7d2d98ddd2cad8990a6a3d.
P2_FIXTURES = Path(__file__).parent / 'fixtures/p2'


def install_p2_sources(target: Path, names) -> None:
    application = Path(__file__).resolve().parents[1] / 'app'
    for name in names:
        fixture = P2_FIXTURES / f'{name}.py.fixture'
        source = fixture if fixture.is_file() else application / f'{name}.py'
        copyfile(source, target / f'{name}.py')
