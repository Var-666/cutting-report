"""Check imports in a fresh process, outside the application's test fixtures."""

import subprocess
import sys
from pathlib import Path


def test_energy_calculation_and_shared_analysis_load_without_cutting() -> None:
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys

from app.modules.energy import periods, tasks
from app.modules.reports.analysis import insights, llm
from app.modules.alarms import analysis
from app.modules.profile_cutting import analysis as profile_analysis
from app.modules.welding import service

loaded = [name for name in sys.modules if name.startswith('app.modules.cutting.')]
if loaded:
    raise RuntimeError(f'Unexpected cutting dependencies: {loaded}')
""",
        ],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
    )
