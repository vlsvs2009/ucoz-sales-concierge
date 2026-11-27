"""pytest setup: the offline tests run the product code in LLM_MOCK mode, so no API key is needed."""
import os
import tempfile

# db.py and agent.py read these at import time, so set them before any test imports the harness.
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="concierge-pytest-"))
os.environ["LLM_MOCK"] = "1"

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def site():
    from evals import harness
    return harness.build_site()
