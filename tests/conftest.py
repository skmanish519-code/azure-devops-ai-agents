from importlib.resources import files
from pathlib import Path

import pytest

SAMPLES = Path(str(files("devops_agents") / "samples"))


@pytest.fixture
def samples() -> Path:
    return SAMPLES
