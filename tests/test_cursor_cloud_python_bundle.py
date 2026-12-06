"""Cloud install must use the Astral CPython 3.13.18 bundle.

The image interpreter embeds SQLite below the private-authority floor.
"""

from __future__ import annotations

import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_cloud_install_pins_the_sqlite_floor_bundle() -> None:
    script = (ROOT / "scripts" / "cursor" / "cloud-install.sh").read_text(
        encoding="utf-8"
    )
    assert 'PYTHON_BUNDLE="3.13.18"' in script
    assert "sqlite3.sqlite_version_info >= (3, 51, 3)" in script
    assert "python3 -m venv" not in script
    assert "python3.12-venv" not in script
    assert '"$UV_BIN" venv --python "${PYTHON_BUNDLE}" --seed .venv' in script
    assert "uv_supports_bundle" in script
    assert 'python find --system --managed-python "${PYTHON_BUNDLE}"' in script
    assert "gbrain-linux-x64" in script
    assert "publish_on_default_path uvx" in script
    assert "code-review-graph --version" in script


def test_cloud_install_is_valid_bash() -> None:
    result = subprocess.run(
        ["bash", "-n", "scripts/cursor/cloud-install.sh"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
