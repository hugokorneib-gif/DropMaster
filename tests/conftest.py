"""Configuration pytest : base et clé isolées dans un dossier temporaire."""
from __future__ import annotations

import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="dropmaster-tests-")
os.environ["DROPMASTER_DATA"] = _TMP
os.environ["DROPMASTER_DB"] = os.path.join(_TMP, "test.db")
