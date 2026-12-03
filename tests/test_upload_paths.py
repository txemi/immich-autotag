"""upload-paths: planning, duplicate skipping, execute mode. Fakes only, no server."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from immich_autotag.upload_paths import core
from immich_autotag.upload_paths.cli import main


class FakeServer:
    def __init__(self, known_sha1: set[str] | None = None, dup_on_upload: bool = False):
        self.known = known_sha1 or set()
        self.unsupported: set[str] = set()
        self.dup_on_upload = dup_on_upload
        self.check_batches: list[dict[str, str]] = []
        self.uploads: list[Path] = []

    def check(self, checksums: dict[str, str]):
        self.check_batches.append(dict(checksums))
        out = {}
        for k, v in checksums.items():
            if v in self.known:
                out[k] = core.CheckHit(asset_id="existing-id")
            elif v in self.unsupported:
                out[k] = core.CheckHit(rejected_reason="unsupported-format")
        return out

    def upload(self, path: Path, sha1_hex: str):
        self.uploads.append(path)
        return core.UploadOutcome(
            asset_id=f"new-{path.name}", duplicate=self.dup_on_upload
        )


def _make(tmp_path: Path, name: str, data: bytes) -> str:
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


def test_parse_list_ignores_comments_and_blanks():
    text = "# header\n\n/inv/a.jpg\n  /inv/b.jpg  \n   # x\n"
    assert core.parse_path_list(text) == ["/inv/a.jpg", "/inv/b.jpg"]


def test_sha1_streamed_matches_hashlib(tmp_path):
    data = b"x" * (core.CHUNK_SIZE * 2 + 5)
    p = _make(tmp_path, "big.bin", data)
    assert core.sha1_of_file(Path(p)) == hashlib.sha1(data).hexdigest()


def test_dry_run_uploads_nothing(tmp_path):
    a = _make(tmp_path, "a.jpg", b"aaa")
    b = _make(tmp_path, "b.jpg", b"bbb")
    srv = FakeServer({hashlib.sha1(b"bbb").hexdigest()})
    entries = core.run_upload([a, b], srv.check, srv.upload, execute=False)
    assert srv.uploads == []
    assert [e.action for e in entries] == [
        core.ACTION_WOULD_UPLOAD,
        core.ACTION_SKIP_DUPLICATE,
    ]
    assert entries[1].asset_id == "existing-id"


def test_missing_file_counted(tmp_path):
    a = _make(tmp_path, "a.jpg", b"aaa")
    srv = FakeServer()
    entries = core.run_upload(
        [a, str(tmp_path / "nope.jpg")], srv.check, srv.upload, execute=True
    )
    s = core.summarize(entries)
    assert s["missing"] == 1 and s["uploaded"] == 1 and s["total"] == 2


def test_execute_uploads_once_per_non_duplicate(tmp_path):
    a = _make(tmp_path, "a.jpg", b"aaa")
    b = _make(tmp_path, "b.jpg", b"bbb")
    c = _make(tmp_path, "c.jpg", b"ccc")
    srv = FakeServer({hashlib.sha1(b"bbb").hexdigest()})
    entries = core.run_upload([a, b, c], srv.check, srv.upload, execute=True)
    assert [p.name for p in srv.uploads] == ["a.jpg", "c.jpg"]
    s = core.summarize(entries)
    assert (s["uploaded"], s["skipped_duplicate"], s["errors"]) == (2, 1, 0)


def test_server_duplicate_counts_as_skipped(tmp_path):
    a = _make(tmp_path, "a.jpg", b"aaa")
    srv = FakeServer(dup_on_upload=True)
    s = core.summarize(core.run_upload([a], srv.check, srv.upload, execute=True))
    assert s["skipped_duplicate"] == 1 and s["uploaded"] == 0 and s["errors"] == 0


def test_check_is_batched(tmp_path):
    paths = [_make(tmp_path, f"f{i}.jpg", bytes([i]) * 3) for i in range(5)]
    srv = FakeServer()
    core.run_upload(paths, srv.check, srv.upload, execute=False, batch_size=2)
    assert [len(b) for b in srv.check_batches] == [2, 2, 1]


def test_upload_error_is_one_attempt(tmp_path):
    a = _make(tmp_path, "a.jpg", b"aaa")
    calls = []

    def boom(path, sha1_hex):
        calls.append(path)
        raise RuntimeError("secret detail")

    srv = FakeServer()
    entries = core.run_upload([a], srv.check, boom, execute=True)
    assert len(calls) == 1
    assert entries[0].action == core.ACTION_ERROR
    assert "secret detail" not in (entries[0].error or "")


def test_cli_dry_run_writes_report(tmp_path, capsys):
    a = _make(tmp_path, "a.jpg", b"aaa")
    lst = tmp_path / "paths.txt"
    lst.write_text(f"# c\n{a}\n\n{tmp_path}/gone.jpg\n")
    report = tmp_path / "r.json"
    srv = FakeServer()
    rc = main(
        ["--list", str(lst), "--report", str(report)],
        server_calls=core.ServerCalls(check=srv.check, upload=srv.upload),
    )
    data = json.loads(report.read_text())
    assert rc == 1 and srv.uploads == []  # one file is missing
    assert data["mode"] == "dry-run"
    assert data["summary"]["would_upload"] == 1 and data["summary"]["missing"] == 1
    assert {"path", "sha1", "action", "asset_id", "error"} <= set(data["files"][0])


def test_unsupported_format_is_rejected_never_uploaded(tmp_path):
    a = _make(tmp_path, "a.xyz", b"aaa")
    srv = FakeServer()
    srv.unsupported.add(hashlib.sha1(b"aaa").hexdigest())
    entries = core.run_upload([a], srv.check, srv.upload, execute=True)
    assert srv.uploads == []
    assert entries[0].action == core.ACTION_REJECTED
    assert "unsupported-format" in entries[0].error
    assert core.summarize(entries)["rejected"] == 1


def test_in_list_dedupe(tmp_path):
    a = _make(tmp_path, "a.jpg", b"same")
    b = _make(tmp_path, "b.jpg", b"same")
    srv = FakeServer()
    entries = core.run_upload([a, b], srv.check, srv.upload, execute=True)
    assert [e.action for e in entries] == [
        core.ACTION_UPLOADED,
        core.ACTION_SKIP_IN_LIST,
    ]
    assert [p.name for p in srv.uploads] == ["a.jpg"]
    assert sum(len(x) for x in srv.check_batches) == 1
    assert core.summarize(entries)["skipped_duplicate_in_list"] == 1


def _run_cli(tmp_path, lines, extra=()):
    lst = tmp_path / "paths.txt"
    lst.write_text("\n".join(lines) + "\n")
    srv = FakeServer()
    rc = main(
        ["--list", str(lst), "--report", str(tmp_path / "r.json"), *extra],
        server_calls=core.ServerCalls(check=srv.check, upload=srv.upload),
    )
    return rc, srv


def test_exit_code_zero_when_clean(tmp_path):
    a = _make(tmp_path, "a.jpg", b"aaa")
    rc, _ = _run_cli(tmp_path, [a])
    assert rc == 0


def test_exit_code_one_on_rejected(tmp_path, monkeypatch):
    a = _make(tmp_path, "a.xyz", b"aaa")
    lst = tmp_path / "p.txt"
    lst.write_text(a + "\n")
    srv = FakeServer()
    srv.unsupported.add(hashlib.sha1(b"aaa").hexdigest())
    rc = main(
        ["--list", str(lst), "--report", str(tmp_path / "r.json")],
        core.ServerCalls(check=srv.check, upload=srv.upload),
    )
    assert rc == 1


def test_unreadable_list_exits_2(tmp_path, capsys):
    srv = FakeServer()
    rc = main(
        ["--list", str(tmp_path / "nope.txt")],
        core.ServerCalls(check=srv.check, upload=srv.upload),
    )
    assert rc == 2
    assert "cannot read" in capsys.readouterr().out


def test_execute_refused_when_repo_dry_run_active(tmp_path, monkeypatch, capsys):
    from immich_autotag.upload_paths import cli

    monkeypatch.setattr(cli, "is_dry_run_active", lambda: True)
    a = _make(tmp_path, "a.jpg", b"aaa")
    rc, srv = _run_cli(tmp_path, [a], ["--execute"])
    assert rc == 2 and srv.uploads == []
    assert "refusing" in capsys.readouterr().out


def test_proxy_check_mapping(monkeypatch):
    from immich_client.models.asset_reject_reason import AssetRejectReason
    from immich_client.models.asset_upload_action import AssetUploadAction
    from immich_client.types import UNSET

    from immich_autotag.api.immich_proxy.assets import upload_assets as ua

    def res(i, action, reason=UNSET, asset_id=UNSET):
        return SimpleNamespace(id=i, action=action, reason=reason, asset_id=asset_id)

    fake = SimpleNamespace(
        results=[
            res("0", AssetUploadAction.ACCEPT),
            res("1", AssetUploadAction.REJECT, AssetRejectReason.DUPLICATE, "abc"),
            res("2", AssetUploadAction.REJECT, AssetRejectReason.UNSUPPORTED_FORMAT),
        ]
    )
    monkeypatch.setattr(ua._check_bulk_upload, "sync", lambda **kw: fake)
    r = ua.proxy_check_bulk_upload(None, {"0": "a", "1": "b", "2": "c"})
    assert [(x.already_exists, x.rejected_reason) for x in r] == [
        (False, None),
        (True, None),
        (False, "unsupported-format"),
    ]
    assert r[1].existing_asset_id == "abc"
