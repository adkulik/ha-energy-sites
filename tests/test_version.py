"""The version appears in two places, which must agree."""

import json
from pathlib import Path

from custom_components.energy_sites.const import VERSION

ROOT = Path(__file__).parent.parent


def test_version_matches_manifest() -> None:
    """The dashboard code is cached by version, so it must follow the manifest."""
    manifest = ROOT / "custom_components" / "energy_sites" / "manifest.json"
    assert json.loads(manifest.read_text())["version"] == VERSION
