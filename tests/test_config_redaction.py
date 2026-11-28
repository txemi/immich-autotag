"""The configuration dump and the config log never carry the API key, and the
total asset count comes from the account's own statistics."""

import types

import yaml

from immich_autotag.config import manager as manager_module
from immich_autotag.config.redact import REDACTED, redact_secrets

KEY = "abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG"

CONFIG = {
    "server": {"host": "immich.example", "port": 2283, "api_key": KEY},
    "rules": [{"name": "r", "nested": {"api_key": KEY}}],
    "plain": "api_key",
}


class FakeConfig:
    """Stands in for UserConfig: only model_dump is used by the dump and the log."""

    def model_dump(self, mode="python"):
        return {
            "server": dict(CONFIG["server"]),
            "rules": [dict(r) for r in CONFIG["rules"]],
            "plain": CONFIG["plain"],
        }


def test_redact_hides_every_api_key_and_keeps_the_rest():
    out = redact_secrets(FakeConfig().model_dump())
    assert out["server"] == {"host": "immich.example", "port": 2283, "api_key": REDACTED}
    assert out["rules"][0]["nested"]["api_key"] == REDACTED
    assert out["plain"] == "api_key"  # a value equal to the field name is not a secret
    assert KEY not in repr(out)


def test_redact_keeps_an_empty_key_visible_and_does_not_touch_its_input():
    data = {"server": {"api_key": ""}, "other": {"api_key": None}}
    assert redact_secrets(data) == data
    original = FakeConfig().model_dump()
    redact_secrets(original)
    assert original["server"]["api_key"] == KEY


def _fake_run_output(path):
    run_dir = types.SimpleNamespace(get_user_config_dump_path=lambda: path)
    return types.SimpleNamespace(get_run_output_dir=lambda: run_dir)


def test_dump_to_yaml_writes_no_key(tmp_path, monkeypatch):
    from immich_autotag.run_output import manager as run_output_manager

    path = tmp_path / "user_config_dump.yaml"
    monkeypatch.setattr(
        run_output_manager.RunOutputManager,
        "current",
        staticmethod(lambda: _fake_run_output(path)),
    )
    fake_self = types.SimpleNamespace(_config=FakeConfig())
    manager_module.ConfigManager.dump_to_yaml(fake_self)
    text = path.read_text(encoding="utf-8")
    assert KEY not in text
    assert yaml.safe_load(text)["server"]["api_key"] == REDACTED


def test_print_config_logs_no_key(monkeypatch):
    from immich_autotag.logging import utils as log_utils

    logged = []
    monkeypatch.setattr(log_utils, "log", lambda msg, level=None: logged.append(msg))
    fake_self = types.SimpleNamespace(_config=FakeConfig())
    manager_module.ConfigManager.print_config(fake_self)
    assert logged and all(KEY not in m for m in logged)
    assert REDACTED in logged[-1]


def test_total_assets_comes_from_the_account_statistics(monkeypatch):
    from immich_client.client import AuthenticatedClient

    from immich_autotag.api.logging_proxy.server import get_server_statistics as mod

    calls = []

    def fake_stats(*, client):
        calls.append(client)
        return types.SimpleNamespace(images=7, videos=3, total=10)

    monkeypatch.setattr(mod, "proxy_get_asset_statistics", fake_stats)
    monkeypatch.setattr(mod, "log", lambda *a, **k: None)
    client = AuthenticatedClient(base_url="http://immich.invalid", token="t")
    assert mod.fetch_total_assets(client) == 10
    assert calls == [client]
    # the server-wide statistics (permission server.statistics) are no longer used
    assert not hasattr(mod, "proxy_get_server_statistics")
