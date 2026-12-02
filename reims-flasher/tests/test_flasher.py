"""Tests for raw USB flashing, capacity safety, verification, and worker CLI."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from reims_flasher import worker
from reims_flasher.core.flasher import RESULT_MARKER, FlashError, ImageFlasher, parse_worker_result
from reims_flasher.core.models import FlashStage, UsbDrive


def test_flash_direct_writes_and_verifies_target_file(tmp_path: Path) -> None:
    iso_path = tmp_path / "source.iso"
    payload = b"REIMS-BOOT-SECTOR-" * 2048
    iso_path.write_bytes(payload)

    target_dev = tmp_path / "usb_block.img"
    target_dev.write_bytes(b"\x00" * (len(payload) + 4096))

    drive = UsbDrive(
        device_path=str(target_dev),
        raw_device_path=str(target_dev),
        model="Test USB",
        size_bytes=target_dev.stat().st_size,
        is_removable=True,
    )

    stages: list[FlashStage] = []
    result = ImageFlasher().flash_direct(
        iso_path=iso_path,
        drive=drive,
        verify=True,
        progress_cb=lambda p: stages.append(p.stage),
        target_override=target_dev,
    )

    assert result.success is True
    assert result.verified is True
    assert result.bytes_written == len(payload)
    assert result.sha256 == hashlib.sha256(payload).hexdigest()
    assert target_dev.read_bytes()[: len(payload)] == payload
    assert FlashStage.WRITING in stages
    assert FlashStage.VERIFYING_WRITE in stages
    assert FlashStage.DONE in stages


def test_flash_rejects_non_removable_drive(tmp_path: Path) -> None:
    iso = tmp_path / "a.iso"
    iso.write_bytes(b"1234")
    internal = UsbDrive(
        device_path="/dev/disk0",
        raw_device_path="/dev/rdisk0",
        model="Internal NVMe",
        size_bytes=100_000,
        is_removable=False,
    )
    with pytest.raises(FlashError, match="non-removable"):
        ImageFlasher().flash_direct(iso, internal)


def test_flash_rejects_oversized_iso(tmp_path: Path) -> None:
    iso = tmp_path / "big.iso"
    iso.write_bytes(b"x" * 2048)
    small_usb = UsbDrive(
        device_path="/dev/disk9",
        raw_device_path="/dev/rdisk9",
        model="Small USB",
        size_bytes=1024,
        is_removable=True,
    )
    with pytest.raises(FlashError, match="larger than target drive"):
        ImageFlasher().flash_direct(iso, small_usb)


def test_worker_cli_writes_result_json(tmp_path: Path) -> None:
    iso_path = tmp_path / "cli.iso"
    iso_path.write_bytes(b"WORKER-TEST-DATA" * 64)
    target_dev = tmp_path / "target.img"
    target_dev.write_bytes(b"\x00" * 4096)
    result_file = tmp_path / "result.json"

    rc = worker.main(
        [
            "--iso",
            str(iso_path),
            "--device",
            str(target_dev),
            "--raw-device",
            str(target_dev),
            "--size",
            "4096",
            "--verify",
            "--result-file",
            str(result_file),
            "--target-override",
            str(target_dev),
        ]
    )
    assert rc == 0
    data = json.loads(result_file.read_text(encoding="utf-8"))
    assert data["success"] is True
    assert data["verified"] is True
    assert data["bytes_written"] == iso_path.stat().st_size


def test_main_dispatches_worker_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from reims_flasher import main as flasher_main

    iso_path = tmp_path / "cli.iso"
    iso_path.write_bytes(b"FROZEN-WORKER" * 16)
    target_dev = tmp_path / "target.img"
    target_dev.write_bytes(b"\x00" * 4096)
    result_file = tmp_path / "result.json"

    monkeypatch.setattr(
        "sys.argv",
        [
            "Reims USB Flasher",
            "--worker",
            "--iso",
            str(iso_path),
            "--device",
            str(target_dev),
            "--raw-device",
            str(target_dev),
            "--size",
            "4096",
            "--result-file",
            str(result_file),
            "--target-override",
            str(target_dev),
        ],
    )
    assert flasher_main.main() == 0
    data = json.loads(result_file.read_text(encoding="utf-8"))
    assert data["success"] is True
    assert data["bytes_written"] == iso_path.stat().st_size


def test_elevated_worker_uses_worker_flag_when_frozen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iso_path = tmp_path / "a.iso"
    iso_path.write_bytes(b"1234")
    drive = UsbDrive(
        device_path="/dev/disk9",
        raw_device_path="/dev/rdisk9",
        model="Test USB",
        size_bytes=100_000,
        is_removable=True,
    )
    captured_cmds: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> object:
        captured_cmds.append(cmd)
        # Extract --result-file from osascript command string
        osa_script = cmd[2]
        import re

        # The path is shlex-quoted by the flasher. On POSIX it appears bare; on
        # Windows `shlex.quote` wraps it in single quotes, which the old
        # [^\s"]+ class captured literally, producing an invalid path. Strip
        # surrounding quotes before using it.
        m = re.search(r"--result-file\s+(\"[^\"]+\"|'[^']+'|\S+)", osa_script)
        assert m is not None
        result_path = m.group(1).strip("'\"")
        # The file must not be pre-created by the unprivileged parent: the elevated
        # worker creates it (a user-owned 0600 file in /tmp is not writable there).
        assert not Path(result_path).exists()
        Path(result_path).write_text(
            json.dumps({"success": True, "bytes_written": 4, "sha256": "abcd", "verified": False}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr("sys.frozen", True, raising=False)
    monkeypatch.setattr("sys.executable", "/Applications/Reims USB Flasher.app/Contents/MacOS/Reims USB Flasher")
    monkeypatch.setattr("subprocess.run", fake_run)

    res = ImageFlasher(system_name="darwin")._run_elevated_worker(iso_path, drive, verify=False)
    assert res.success is True
    assert len(captured_cmds) == 1
    assert "--worker" in captured_cmds[0][2]
    assert "-m reims_flasher.worker" not in captured_cmds[0][2]


def _drive() -> UsbDrive:
    return UsbDrive(
        device_path="/dev/sdb",
        raw_device_path="/dev/sdb",
        model="Test USB",
        size_bytes=100_000,
        is_removable=True,
    )


def test_worker_reports_result_on_stdout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    iso_path = tmp_path / "cli.iso"
    iso_path.write_bytes(b"WORKER-STDOUT-DATA" * 32)
    target_dev = tmp_path / "target.img"
    target_dev.write_bytes(b"\x00" * 4096)

    rc = worker.main(
        [
            "--iso",
            str(iso_path),
            "--device",
            str(target_dev),
            "--raw-device",
            str(target_dev),
            "--size",
            "4096",
            "--verify",
            "--target-override",
            str(target_dev),
        ]
    )

    assert rc == 0
    data = parse_worker_result(capsys.readouterr().out)
    assert data is not None
    assert data["success"] is True
    assert data["bytes_written"] == iso_path.stat().st_size


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="needs POSIX permissions enforced against a non-root user",
)
def test_worker_survives_unwritable_result_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A result file the worker cannot write must not turn a good flash into a crash."""
    iso_path = tmp_path / "cli.iso"
    iso_path.write_bytes(b"WORKER-UNWRITABLE" * 32)
    target_dev = tmp_path / "target.img"
    target_dev.write_bytes(b"\x00" * 4096)
    locked_dir = tmp_path / "locked"
    locked_dir.mkdir(mode=0o500)

    rc = worker.main(
        [
            "--iso",
            str(iso_path),
            "--device",
            str(target_dev),
            "--raw-device",
            str(target_dev),
            "--size",
            "4096",
            "--result-file",
            str(locked_dir / "result.json"),
            "--target-override",
            str(target_dev),
        ]
    )

    assert rc == 0
    out = capsys.readouterr()
    data = parse_worker_result(out.out)
    assert data is not None and data["success"] is True
    assert "could not write" in out.err


def test_elevated_worker_succeeds_when_result_file_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Linux regression: root cannot write a user-owned 0600 file in sticky /tmp.

    With `fs.protected_regular=2` (systemd >= 254) the elevated worker got
    `PermissionError` while writing the result file and crashed *after* the flash
    succeeded, so the GUI reported "Erro na Gravação". The result must travel over
    stdout, and the result file must be created by the worker, not by the parent.
    """
    iso_path = tmp_path / "a.iso"
    iso_path.write_bytes(b"1234")
    payload = json.dumps({"success": True, "bytes_written": 4, "sha256": "abcd", "verified": True})
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> object:
        calls.append(cmd)
        assert cmd[0] == "pkexec"
        assert kwargs.get("check") is False
        result_arg = cmd[cmd.index("--result-file") + 1]
        assert not Path(result_arg).exists(), "parent must not pre-create the result file"
        assert Path(result_arg).parent.is_dir()
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{RESULT_MARKER}{payload}\n", stderr="")

    monkeypatch.setattr("subprocess.run", fake_run)

    res = ImageFlasher(system_name="linux")._run_elevated_worker(iso_path, _drive(), verify=True)

    assert res.success is True
    assert res.bytes_written == 4
    assert res.sha256 == "abcd"
    assert res.verified is True
    assert len(calls) == 1
    result_arg = calls[0][calls[0].index("--result-file") + 1]
    assert not Path(result_arg).parent.exists(), "temporary result directory must be cleaned up"


def test_elevated_worker_surfaces_flash_failure_from_stdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed flash must report its real error, not a missing-result error."""
    iso_path = tmp_path / "a.iso"
    iso_path.write_bytes(b"1234")
    payload = json.dumps({"success": False, "error": "Verification failed: mismatch"})

    def fake_run(cmd: list[str], **kwargs: object) -> object:
        return subprocess.CompletedProcess(cmd, 1, stdout=f"{RESULT_MARKER}{payload}\n", stderr="")

    monkeypatch.setattr("subprocess.run", fake_run)

    with pytest.raises(FlashError, match="Verification failed"):
        ImageFlasher(system_name="linux")._run_elevated_worker(iso_path, _drive(), verify=True)


def test_elevated_worker_reports_denied_pkexec_authorization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iso_path = tmp_path / "a.iso"
    iso_path.write_bytes(b"1234")

    def fake_run(cmd: list[str], **kwargs: object) -> object:
        return subprocess.CompletedProcess(cmd, 126, stdout="", stderr="")

    monkeypatch.setattr("subprocess.run", fake_run)

    with pytest.raises(FlashError, match="authorization"):
        ImageFlasher(system_name="linux")._run_elevated_worker(iso_path, _drive(), verify=False)


def test_flash_direct_opens_raw_device_with_r_plus_b(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Raw devices (e.g. Windows \\\\.\\PhysicalDriveN) must be opened with 'r+b', not 'wb'."""
    iso_path = tmp_path / "source.iso"
    payload = b"WIN-RAW-DRIVE-TEST" * 64
    iso_path.write_bytes(payload)

    backing_file = tmp_path / "physical_drive_2.img"
    backing_file.write_bytes(b"\x00" * (len(payload) + 1024))

    raw_path = r"\\.\PhysicalDrive2"
    drive = UsbDrive(
        device_path=raw_path,
        raw_device_path=raw_path,
        model="Windows USB",
        size_bytes=backing_file.stat().st_size,
        is_removable=True,
        is_mock=False,
    )

    real_open = open
    opened_modes: list[tuple[str, str]] = []

    def fake_open(file: object, mode: str = "r", *args: object, **kwargs: object) -> object:
        if str(file) == raw_path:
            opened_modes.append((str(file), mode))
            if mode == "wb":
                raise OSError(22, "Invalid argument", raw_path)
            return real_open(backing_file, mode, *args, **kwargs)
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr("builtins.open", fake_open)
    monkeypatch.setattr("subprocess.run", lambda *a, **kw: None)

    result = ImageFlasher(system_name="windows").flash_direct(
        iso_path=iso_path,
        drive=drive,
        verify=True,
    )

    assert result.success is True
    assert result.verified is True
    assert (raw_path, "r+b") in opened_modes


def test_flash_direct_uses_unbuffered_io_and_pads_to_512_byte_sectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows raw device writes must use buffering=0 and 512-byte sector alignment."""
    iso_path = tmp_path / "unaligned.iso"
    payload = b"SECTOR-TEST-" * 100  # 1200 bytes (not a multiple of 512)
    iso_path.write_bytes(payload)

    backing_file = tmp_path / "physical_drive_2.img"
    backing_file.write_bytes(b"\xff" * 4096)

    raw_path = r"\\.\PhysicalDrive2"
    drive = UsbDrive(
        device_path=raw_path,
        raw_device_path=raw_path,
        model="Windows USB",
        size_bytes=backing_file.stat().st_size,
        is_removable=True,
        is_mock=False,
    )

    real_open = open
    buffering_args: list[object] = []

    def fake_open(file: object, mode: str = "r", *args: object, **kwargs: object) -> object:
        if str(file) == raw_path:
            buffering_args.append(kwargs.get("buffering"))
            return real_open(backing_file, mode, *args, **kwargs)
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr("builtins.open", fake_open)
    monkeypatch.setattr("subprocess.run", lambda *a, **kw: None)

    result = ImageFlasher(system_name="windows").flash_direct(
        iso_path=iso_path,
        drive=drive,
        verify=True,
    )

    assert result.success is True
    assert result.verified is True
    assert result.bytes_written == len(payload)
    assert buffering_args == [0, 0]
    written = backing_file.read_bytes()
    assert written[: len(payload)] == payload
    # Padded up to next 512-byte boundary (1536 bytes)
    assert written[len(payload) : 1536] == b"\x00" * (1536 - len(payload))
    assert backing_file.read_bytes()[: len(payload)] == payload
