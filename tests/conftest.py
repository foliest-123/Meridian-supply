import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "src"))


@pytest.fixture(autouse=True)
def isolate_settings_file(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_SETTINGS_FILE", str(tmp_path / "settings.env"))
    for setting_name in ["DESK_PROVIDER", "DESK_MODEL", "DESK_API_KEY", "DESK_BASE_URL", "AWS_DEFAULT_REGION"]:
        monkeypatch.delenv(setting_name, raising=False)


import json


@pytest.fixture
def good_order():
    with open(os.path.join(os.path.dirname(__file__), "fixtures", "order.json")) as fixture_file:
        return json.load(fixture_file)

