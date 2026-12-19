"""The shipped blueprints are valid for Home Assistant's blueprint loader."""

from __future__ import annotations

from pathlib import Path

import pytest
from homeassistant.components.blueprint import models
from homeassistant.components.blueprint.schemas import BLUEPRINT_SCHEMA
from homeassistant.util.yaml import load_yaml_dict

FILES = sorted((Path(__file__).parent.parent / "blueprints" / "automation" / "yuvomi").glob("*.yaml"))


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_blueprint_is_valid(path):
    bp = models.Blueprint(load_yaml_dict(str(path)), expected_domain="automation", schema=BLUEPRINT_SCHEMA)
    assert bp.name and bp.inputs
