"""The integration guide bundled in the plugin's skill must be the guide in this package."""

from pathlib import Path

import pytest

GUIDE = Path(__file__).resolve().parents[1] / "INTEGRATION.md"
BUNDLED = Path(__file__).resolve().parents[2] / "plugins" / "memgate" / "skills" / "integrate-memgate" / "INTEGRATION.md"


@pytest.mark.skipif(not BUNDLED.exists(), reason="not in a repo checkout with the plugin")
def test_the_skill_bundles_the_current_guide():
    assert BUNDLED.read_text() == GUIDE.read_text(), "copy memgate/INTEGRATION.md into the plugin's skill folder"


def test_the_package_version_matches_pyproject():
    import tomllib
    import memgate
    pyproject = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text())
    assert memgate.__version__ == pyproject["project"]["version"]


def test_the_licence_is_one_text_in_three_places():
    """MIT at the repo root, and the same file in each package so its sdist and wheel carry it (memgate/ and
    benchmark/ are built on their own; benchmark/ is split out at publication)."""
    root = Path(__file__).resolve().parents[2]
    text = (root / "LICENSE").read_text()
    assert text.startswith("MIT License") and "Copyright (c) 2026 Gus Ellerm" in text
    for copy in (root / "memgate" / "LICENSE", root / "benchmark" / "LICENSE"):
        assert copy.read_text() == text, f"copy LICENSE to {copy.parent.name}/"
    import tomllib
    pyproject = tomllib.loads((root / "memgate" / "pyproject.toml").read_text())
    assert pyproject["project"]["license"] == "MIT"
