"""Every request to Immich has a maximum wait.

The generated client defaults to timeout=None, which tells httpx to wait forever.
No real Immich is needed.
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx

from immich_autotag.config import host_config
from immich_autotag.config.internal_config import IMMICH_HTTP_TIMEOUT_SECONDS
from immich_autotag.config.manager import ConfigManager
from immich_autotag.context import immich_client_wrapper
from immich_autotag.dry_run import dry_run_mode
from immich_autotag.dry_run.upstream_reader import UpstreamReader

EXPECTED = httpx.Timeout(IMMICH_HTTP_TIMEOUT_SECONDS)


def test_client_is_built_with_a_timeout(monkeypatch):
    config = SimpleNamespace(server=SimpleNamespace(api_key="invented-key"))
    manager = SimpleNamespace(get_config=lambda: config)
    monkeypatch.setattr(ConfigManager, "get_instance", lambda: manager)
    monkeypatch.setattr(
        host_config, "get_immich_base_url", lambda: "http://immich.invalid/api"
    )
    monkeypatch.setattr(dry_run_mode, "is_dry_run_active", lambda: False)
    monkeypatch.setattr(immich_client_wrapper, "_singleton", None)

    client = immich_client_wrapper.ImmichClientWrapper().get_client()

    assert client.get_httpx_client().timeout == EXPECTED


def test_dry_run_upstream_read_keeps_the_timeout():
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={})

    reader = UpstreamReader(
        inner=httpx.MockTransport(handler), base_path="/api", on_read=lambda: None
    )
    with httpx.Client(timeout=EXPECTED) as client:
        template = client.build_request("PUT", "http://immich.invalid/api/assets/1")

    reader.get_json(template, "/assets/1")

    assert sent[0].extensions["timeout"] == EXPECTED.as_dict()
