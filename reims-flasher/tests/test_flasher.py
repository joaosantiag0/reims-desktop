"""Tests for raw USB flashing, capacity safety, verification, and worker CLI."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from reims_flasher import worker
from reims_flasher.core.flasher import RESULT_MARKER, FlashError, ImageFlasher, parse_worker_result
from reims_flasher.core.models import FlashProgress, FlashStage, UsbDrive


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
        assert cmd[0] == "osascript"
        # The shell command travels as an osascript argument, so nothing is
        # interpolated into the AppleScript source.
        assert cmd[-2] == "--"
        worker_args = shlex.split(cmd[-1])
        result_path = Path(worker_args[worker_args.index("--result-file") + 1])
        # The file must not be pre-created by the unprivileged parent: the elevated
        # worker creates it (a user-owned 0600 file in /tmp is not writable there).
        assert not result_path.exists()
        result_path.write_text(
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
    worker_args = shlex.split(captured_cmds[0][-1])
    assert "--worker" in worker_args
    assert "-m reims_flasher.worker" not in worker_args


def _drive() -> UsbDrive:
    return UsbDrive(
        device_path="/dev/sdb",
        raw_device_path="/dev/sdb",
        model="Test USB",
        size_bytes=100_000,
        is_removable=True,
    )


def _worker_argv(
    iso_path: Path, target_dev: Path, result_file: Path | None = None
) -> list[str]:
    argv = [
        "--iso",
        str(iso_path),
        "--device",
        str(target_dev),
        "--raw-device",
        str(target_dev),
        "--size",
        "4096",
        "--target-override",
        str(target_dev),
    ]
    if result_file is not None:
        argv += ["--result-file", str(result_file)]
    return argv


def test_worker_writes_result_file_when_stdout_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windowed builds run with sys.stdout/sys.stderr = None (PyInstaller console=False)."""
    iso_path = tmp_path / "cli.iso"
    iso_path.write_bytes(b"WORKER-NO-STDOUT" * 32)
    target_dev = tmp_path / "target.img"
    target_dev.write_bytes(b"\x00" * 4096)
    result_file = tmp_path / "result.json"

    monkeypatch.setattr("sys.stdout", None)
    monkeypatch.setattr("sys.stderr", None)

    rc = worker.main(_worker_argv(iso_path, target_dev, result_file))

    assert rc == 0
    data = json.loads(result_file.read_text(encoding="utf-8"))
    assert data["success"] is True


def test_worker_result_file_is_written_atomically(tmp_path: Path) -> None:
    """The parent must never observe a partially written JSON document."""
    iso_path = tmp_path / "cli.iso"
    iso_path.write_bytes(b"WORKER-ATOMIC" * 32)
    target_dev = tmp_path / "target.img"
    target_dev.write_bytes(b"\x00" * 4096)
    result_dir = tmp_path / "results"
    result_file = result_dir / "result.json"

    rc = worker.main(_worker_argv(iso_path, target_dev, result_file))

    assert rc == 0
    assert [p.name for p in result_dir.iterdir()] == ["result.json"]
    assert json.loads(result_file.read_text(encoding="utf-8"))["success"] is True


def test_worker_publishes_progress_file(tmp_path: Path) -> None:
    """The elevated parent has no live stdout, so progress travels through a file."""
    iso_path = tmp_path / "cli.iso"
    iso_path.write_bytes(b"WORKER-PROGRESS" * 32)
    target_dev = tmp_path / "target.img"
    target_dev.write_bytes(b"\x00" * 4096)
    progress_file = tmp_path / "progress.json"

    rc = worker.main(
        [*_worker_argv(iso_path, target_dev), "--progress-file", str(progress_file)]
    )

    assert rc == 0
    payload = json.loads(progress_file.read_text(encoding="utf-8"))
    assert payload["stage"] == FlashStage.DONE.value
    assert payload["bytes_done"] == iso_path.stat().st_size
    assert payload["bytes_total"] == iso_path.stat().st_size


def test_worker_progress_errors_are_not_fatal(tmp_path: Path) -> None:
    iso_path = tmp_path / "cli.iso"
    iso_path.write_bytes(b"WORKER-PROGRESS-LOCKED" * 16)
    target_dev = tmp_path / "target.img"
    target_dev.write_bytes(b"\x00" * 4096)
    # Um arquivo no lugar do diretório faz a escrita falhar em qualquer SO
    # (permissões de diretório não bloqueiam nada no Windows).
    blocked_parent = tmp_path / "not-a-dir"
    blocked_parent.write_text("", encoding="utf-8")

    rc = worker.main(
        [
            *_worker_argv(iso_path, target_dev),
            "--progress-file",
            str(blocked_parent / "progress.json"),
        ]
    )

    assert rc == 0
    assert not (blocked_parent / "progress.json").exists()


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


def test_elevated_worker_reports_cancelled_macos_authorization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iso_path = tmp_path / "a.iso"
    iso_path.write_bytes(b"1234")

    def fake_run(cmd: list[str], **kwargs: object) -> object:
        return subprocess.CompletedProcess(
            cmd, 1, stdout="", stderr="execution error: User canceled. (-128)"
        )

    monkeypatch.setattr("subprocess.run", fake_run)

    with pytest.raises(FlashError, match="cancelled"):
        ImageFlasher(system_name="darwin")._run_elevated_worker(iso_path, _drive(), verify=False)


def test_elevated_worker_macos_keeps_iso_path_out_of_the_applescript_literal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ISO name with quotes/backslashes must not break or inject AppleScript."""
    iso_path = tmp_path / 'my "quoted" \'iso\' (1).iso'
    payload = json.dumps({"success": True, "bytes_written": 4, "sha256": "abcd", "verified": True})
    captured_cmds: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> object:
        captured_cmds.append(cmd)
        assert kwargs.get("check") is False
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{RESULT_MARKER}{payload}\n", stderr="")

    monkeypatch.setattr("subprocess.run", fake_run)

    res = ImageFlasher(system_name="darwin")._run_elevated_worker(iso_path, _drive(), verify=True)

    assert res.success is True
    cmd = captured_cmds[0]
    script = cmd[2]
    # The path must not appear in the AppleScript source, only in the argv passed to
    # `on run`; otherwise a quote in the filename terminates the string literal.
    assert "quoted" not in script
    assert cmd[-2] == "--"
    worker_args = shlex.split(cmd[-1])
    assert worker_args[worker_args.index("--iso") + 1] == str(iso_path.resolve())


def test_elevated_worker_uses_absolute_iso_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`do shell script` runs with cwd `/`, so a relative ISO path must be resolved."""
    monkeypatch.chdir(tmp_path)
    payload = json.dumps({"success": True, "bytes_written": 4})
    captured_args: list[str] = []

    def fake_run(cmd: list[str], **kwargs: object) -> object:
        captured_args.extend(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{RESULT_MARKER}{payload}\n", stderr="")

    monkeypatch.setattr("subprocess.run", fake_run)

    ImageFlasher(system_name="linux")._run_elevated_worker(
        Path("relative.iso"), _drive(), verify=False
    )

    iso_arg = captured_args[captured_args.index("--iso") + 1]
    assert Path(iso_arg).is_absolute()
    assert Path(iso_arg) == (tmp_path / "relative.iso").resolve()


def test_elevated_worker_falls_back_to_the_result_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Platforms without readable stdout (Windows) report through the result file."""
    iso_path = tmp_path / "a.iso"
    iso_path.write_bytes(b"1234")
    payload = json.dumps({"success": True, "bytes_written": 4, "sha256": "abcd", "verified": True})

    def fake_run(cmd: list[str], **kwargs: object) -> object:
        result_arg = Path(cmd[cmd.index("--result-file") + 1])
        result_arg.write_text(payload, encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr("subprocess.run", fake_run)

    res = ImageFlasher(system_name="linux")._run_elevated_worker(iso_path, _drive(), verify=True)

    assert res.success is True
    assert res.bytes_written == 4
    assert res.verified is True


def test_elevated_worker_windows_reads_the_result_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ShellExecuteW has no stdout: the worker must publish the result file."""
    iso_path = tmp_path / "a.iso"
    iso_path.write_bytes(b"1234")
    payload = json.dumps({"success": True, "bytes_written": 4, "sha256": "abcd", "verified": False})
    calls: list[tuple[object, ...]] = []

    def fake_shell_execute(*args: object) -> int:
        calls.append(args)
        params = str(args[3])
        match = re.search(r"--result-file\s+(\"[^\"]+\"|\S+)", params)
        assert match is not None
        Path(match.group(1).strip('"')).write_text(payload, encoding="utf-8")
        return 42  # > 32 means success for ShellExecuteW

    shell32 = types.SimpleNamespace(ShellExecuteW=fake_shell_execute)
    monkeypatch.setattr("ctypes.windll", types.SimpleNamespace(shell32=shell32), raising=False)
    monkeypatch.setattr("sys.executable", r"C:\Reims\Reims USB Flasher.exe")

    res = ImageFlasher(system_name="windows")._run_elevated_worker(iso_path, _drive(), verify=False)

    assert res.success is True
    assert len(calls) == 1
    assert calls[0][1] == "runas"


def test_elevated_worker_reports_missing_result_with_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iso_path = tmp_path / "a.iso"
    iso_path.write_bytes(b"1234")

    def fake_run(cmd: list[str], **kwargs: object) -> object:
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")

    monkeypatch.setattr("subprocess.run", fake_run)

    with pytest.raises(FlashError, match="exit code 1") as excinfo:
        ImageFlasher(system_name="linux")._run_elevated_worker(iso_path, _drive(), verify=False)
    assert "boom" in str(excinfo.value)


def test_elevated_worker_tolerates_incomplete_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `null`/missing field must not raise TypeError out of the parser."""
    iso_path = tmp_path / "a.iso"
    iso_path.write_bytes(b"1234")
    payload = json.dumps({"success": True, "bytes_written": None, "sha256": None})

    def fake_run(cmd: list[str], **kwargs: object) -> object:
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{RESULT_MARKER}{payload}\n", stderr="")

    monkeypatch.setattr("subprocess.run", fake_run)

    res = ImageFlasher(system_name="linux")._run_elevated_worker(iso_path, _drive(), verify=False)

    assert res.success is True
    assert res.bytes_written == 0
    assert res.sha256 == ""


def test_elevated_worker_forwards_progress_from_the_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Elevated flashes must report progress instead of freezing at "unmounting 0%"."""
    iso_path = tmp_path / "a.iso"
    iso_path.write_bytes(b"1234")
    payload = json.dumps({"success": True, "bytes_written": 4, "sha256": "abcd", "verified": True})
    events: list[FlashProgress] = []

    def wait_until_published(stage: FlashStage) -> None:
        """Hold the fake worker at a stage until the parent has relayed it.

        The relay polls every PROGRESS_POLL_SECONDS, so a fixed sleep lets a loaded
        CI runner skip a stage entirely and fail the assertion for the wrong reason.
        """
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if any(event.stage is stage for event in list(events)):
                return
            time.sleep(0.01)

    def fake_run(cmd: list[str], **kwargs: object) -> object:
        progress_arg = Path(cmd[cmd.index("--progress-file") + 1])
        progress_arg.write_text(
            json.dumps({"stage": "unmounting", "bytes_done": 0, "bytes_total": 4}),
            encoding="utf-8",
        )
        wait_until_published(FlashStage.UNMOUNTING)
        progress_arg.write_text(
            json.dumps({"stage": "writing", "bytes_done": 2, "bytes_total": 4, "speed_bps": 12.0}),
            encoding="utf-8",
        )
        wait_until_published(FlashStage.WRITING)
        progress_arg.write_text(
            json.dumps({"stage": "done", "bytes_done": 4, "bytes_total": 4}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{RESULT_MARKER}{payload}\n", stderr="")

    monkeypatch.setattr("subprocess.run", fake_run)

    res = ImageFlasher(system_name="linux")._run_elevated_worker(
        iso_path, _drive(), verify=True, progress_cb=events.append
    )

    assert res.success is True
    stages = [event.stage for event in events]
    assert FlashStage.WRITING in stages
    assert stages[-1] is FlashStage.DONE
    assert events[-1].percent == 100


def test_elevated_progress_flushes_the_final_stage_of_a_fast_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker that exits right after publishing DONE must still relay it.

    The poller can be stopped mid-wait, so the parent flushes the progress file
    once more after the elevated run returns; otherwise the bar stops below 100%.
    """
    iso_path = tmp_path / "a.iso"
    iso_path.write_bytes(b"1234")
    payload = json.dumps({"success": True, "bytes_written": 4, "sha256": "abcd", "verified": True})
    events: list[FlashProgress] = []

    def fake_run(cmd: list[str], **kwargs: object) -> object:
        progress_arg = Path(cmd[cmd.index("--progress-file") + 1])
        progress_arg.write_text(
            json.dumps({"stage": "done", "bytes_done": 4, "bytes_total": 4}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{RESULT_MARKER}{payload}\n", stderr="")

    monkeypatch.setattr("subprocess.run", fake_run)

    res = ImageFlasher(system_name="linux")._run_elevated_worker(
        iso_path, _drive(), verify=True, progress_cb=events.append
    )

    assert res.success is True
    assert [event.stage for event in events] == [FlashStage.DONE]
    assert events[-1].percent == 100


def test_read_progress_file_ignores_partial_or_unknown_payloads(tmp_path: Path) -> None:
    progress_file = tmp_path / "progress.json"

    assert ImageFlasher._read_progress_file(progress_file) is None

    progress_file.write_text('{"stage": "writing"', encoding="utf-8")  # half-written
    assert ImageFlasher._read_progress_file(progress_file) is None

    progress_file.write_text(json.dumps({"stage": "teleporting"}), encoding="utf-8")
    assert ImageFlasher._read_progress_file(progress_file) is None

    progress_file.write_text(
        json.dumps({"stage": "writing", "bytes_done": None, "bytes_total": "8"}),
        encoding="utf-8",
    )
    progress = ImageFlasher._read_progress_file(progress_file)
    assert progress is not None
    assert progress.stage is FlashStage.WRITING
    assert progress.bytes_done == 0
    assert progress.bytes_total == 8


def test_flash_direct_reports_syncing_between_write_and_verification(tmp_path: Path) -> None:
    """Device writes are buffered: 100% only means "handed to the kernel"."""
    iso_path = tmp_path / "source.iso"
    iso_path.write_bytes(b"SYNC-STAGE" * 512)
    target_dev = tmp_path / "target.img"
    target_dev.write_bytes(b"\x00" * 16_384)
    drive = UsbDrive(
        device_path=str(target_dev),
        raw_device_path=str(target_dev),
        model="Test USB",
        size_bytes=target_dev.stat().st_size,
        is_removable=True,
    )
    events: list[FlashProgress] = []

    ImageFlasher().flash_direct(
        iso_path=iso_path,
        drive=drive,
        verify=True,
        progress_cb=events.append,
        target_override=target_dev,
    )

    stages = [event.stage for event in events]
    assert FlashStage.SYNCING in stages
    assert stages.index(FlashStage.WRITING) < stages.index(FlashStage.SYNCING)
    assert stages.index(FlashStage.SYNCING) < stages.index(FlashStage.VERIFYING_WRITE)
    assert stages[-1] is FlashStage.DONE

    syncing = events[stages.index(FlashStage.SYNCING)]
    assert syncing.bytes_done == iso_path.stat().st_size
    assert syncing.bytes_total == iso_path.stat().st_size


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
