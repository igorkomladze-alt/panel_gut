from __future__ import annotations

import os
import tempfile
from pathlib import Path

# Isolate pytest runs from live mac-backend/data (vpspanel.db and tunnels.json) BEFORE app.main is imported (N13).
_TEST_DATA_DIR = Path(tempfile.mkdtemp(prefix="vpspanel-pytest-data-"))
os.environ["VPSPANEL_DB_PATH"] = str(_TEST_DATA_DIR / "vpspanel.db")
