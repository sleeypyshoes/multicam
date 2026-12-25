import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

# Nothing a test starts writes in the real shared folder: the PIN and the devices of this computer are there
os.environ["GORILLAGEAR_STUDIO_DIR"] = tempfile.mkdtemp(prefix="studio-")


@pytest.fixture(autouse=True)
def _window_files_in_tmp(tmp_path, monkeypatch):
    """Keep the desktop window's files (running.json, window.json) out of the real ~/.multicam."""
    from multicam import window

    home = tmp_path / "home"
    for name, rel in (("HOME", ""), ("PROFILE_DIR", "window"), ("WEBVIEW_DIR", "webview"),
                      ("PLACEMENT_FILE", "window.json"), ("RUNNING_FILE", "running.json")):
        monkeypatch.setattr(window, name, home / rel if rel else home)
