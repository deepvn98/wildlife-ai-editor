"""A new machine has no personal ambience_overrides.json: the shipped classification must be used, so ambience is still placed. A machine's own file wins."""
import json

from app.sfx import config
from app.sfx.ambience import load_overrides


def test_a_machine_without_its_own_file_uses_the_shipped_classification(tmp_path):
    path = config.ambience_overrides_file(tmp_path)
    assert path == config.DEFAULT_AMBIENCE_OVERRIDES and path.is_file()
    overrides, warnings = load_overrides(path)
    assert not warnings and len(overrides) >= 30
    assert any(k.lower().endswith("wind grass.mp3") for k in overrides)


def test_the_machines_own_file_wins(tmp_path):
    own = tmp_path / "ambience_overrides.json"
    own.write_text(json.dumps({"overrides": {}}), encoding="utf-8")
    assert config.ambience_overrides_file(tmp_path) == own
