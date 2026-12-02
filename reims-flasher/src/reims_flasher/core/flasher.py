"""Cross-platform raw USB image flasher, unmounter, and verifier."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional

from reims_flasher.core.models import FlashProgress, FlashResult, FlashStage, UsbDrive

logger = logging.getLogger(__name__)

WRITE_CHUNK_SIZE = 4 * 1024 * 1024  # 4 MiB

# Line prefix the privileged worker uses to report its JSON result on stdout. The
# elevated process (pkexec/osascript) inherits stdout, so this channel works even
# when it cannot write the result file (different mount/sandbox, fs.protected_*).
RESULT_MARKER = "@@REIMS_FLASHER_RESULT@@"

# pkexec exit codes: 126 = not authorized, 127 = auth dialog dismissed/not available.
PKEXEC_AUTH_EXIT_CODES = (126, 127)


def parse_worker_result(stdout: Optional[str]) -> Optional[dict]:
    """Extract the worker JSON payload emitted after `RESULT_MARKER` on stdout."""
    if not stdout:
        return None
    for line in reversed(stdout.splitlines()):
        idx = line.find(RESULT_MARKER)
        if idx < 0:
            continue
        try:
            payload = json.loads(line[idx + len(RESULT_MARKER) :])
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    return None


class FlashError(RuntimeError):
    """Raised when flashing or verification fails."""


class ImageFlasher:
    """Writes ISO images to removable USB drives and verifies integrity."""

    def __init__(self, system_name: Optional[str] = None) -> None:
        self.system_name = (system_name or platform.system()).lower()

    @staticmethod
    def validate_flash_inputs(iso_path: Path, drive: UsbDrive) -> int:
        """Validate ISO file and target USB drive before any destructive operation."""
        if not drive.is_removable:
            raise FlashError(f"Refusing to write to non-removable drive: {drive.device_path}")
        if not iso_path.exists() or not iso_path.is_file():
            raise FlashError(f"ISO file does not exist: {iso_path}")
        iso_size = iso_path.stat().st_size
        if iso_size <= 0:
            raise FlashError(f"ISO file is empty: {iso_path}")
        if drive.size_bytes > 0 and iso_size > drive.size_bytes:
            raise FlashError(
                f"ISO ({iso_size} bytes) is larger than target drive ({drive.size_bytes} bytes)"
            )
        return iso_size

    def unmount_drive(self, drive: UsbDrive) -> None:
        """Unmount all volumes/partitions on the target drive."""
        if drive.is_mock or os.environ.get("REIMS_FLASHER_MOCK") == "1":
            return

        if self.system_name == "darwin":
            subprocess.run(
                ["diskutil", "unmountDisk", drive.device_path],
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            )
        elif self.system_name == "linux":
            for mp in drive.mount_points:
                subprocess.run(["umount", mp], check=False, capture_output=True, timeout=15)
        elif self.system_name == "windows":
            # Clear read-only and clean partition table via diskpart so Windows
            # dismounts all volumes and releases sector locks on \\.\PhysicalDriveN.
            disk_num = drive.device_path.replace("\\\\.\\PhysicalDrive", "")
            if disk_num.isdigit():
                script = f"select disk {disk_num}\nattributes disk clear readonly\nclean\n"
                with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as tf:
                    tf.write(script)
                    script_path = tf.name
                try:
                    subprocess.run(
                        ["diskpart", "/s", script_path],
                        check=False,
                        capture_output=True,
                        timeout=30,
                    )
                finally:
                    Path(script_path).unlink(missing_ok=True)

    def eject_drive(self, drive: UsbDrive) -> None:
        """Safely eject the USB drive after flashing."""
        if drive.is_mock or os.environ.get("REIMS_FLASHER_MOCK") == "1":
            return

        if self.system_name == "darwin":
            subprocess.run(
                ["diskutil", "eject", drive.device_path],
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            )
        elif self.system_name == "linux":
            subprocess.run(
                ["eject", drive.device_path],
                check=False,
                capture_output=True,
                timeout=15,
            )

    def flash_direct(
        self,
        iso_path: Path,
        drive: UsbDrive,
        verify: bool = True,
        progress_cb: Optional[Callable[[FlashProgress], None]] = None,
        target_override: Optional[Path] = None,
    ) -> FlashResult:
        """Write ISO directly to `target_override` or `drive.raw_device_path` and verify."""
        iso_size = self.validate_flash_inputs(iso_path, drive)

        if progress_cb:
            progress_cb(
                FlashProgress(
                    stage=FlashStage.UNMOUNTING,
                    bytes_done=0,
                    bytes_total=iso_size,
                    message=drive.device_path,
                )
            )
        if target_override is None:
            self.unmount_drive(drive)

        if drive.is_mock and target_override is None:
            # Pure mock simulation
            if progress_cb:
                progress_cb(FlashProgress(FlashStage.WRITING, iso_size, iso_size, 100_000_000.0))
                if verify:
                    progress_cb(FlashProgress(FlashStage.VERIFYING_WRITE, iso_size, iso_size))
                progress_cb(FlashProgress(FlashStage.DONE, iso_size, iso_size))
            return FlashResult(
                success=True,
                device_path=drive.device_path,
                iso_path=str(iso_path),
                bytes_written=iso_size,
                sha256="mock-sha256",
                verified=verify,
            )

        dest_path = str(target_override) if target_override is not None else drive.raw_device_path
        src_hasher = hashlib.sha256()
        bytes_written = 0
        start_t = time.monotonic()

        dst_mode = "wb" if (target_override is not None and not Path(dest_path).exists()) else "r+b"
        try:
            with open(iso_path, "rb") as src_f, open(dest_path, dst_mode, buffering=0) as dst_f:
                while True:
                    chunk = src_f.read(WRITE_CHUNK_SIZE)
                    if not chunk:
                        break
                    src_hasher.update(chunk)
                    write_buf = chunk
                    remainder = len(write_buf) % 512
                    if remainder:
                        write_buf = write_buf + b"\x00" * (512 - remainder)
                    view = memoryview(write_buf)
                    while view:
                        written = dst_f.write(view)
                        if written is None or written <= 0:
                            raise FlashError(f"Short write to {dest_path}")
                        view = view[written:]
                    bytes_written += len(chunk)
                    elapsed = max(0.001, time.monotonic() - start_t)
                    if progress_cb:
                        progress_cb(
                            FlashProgress(
                                stage=FlashStage.WRITING,
                                bytes_done=bytes_written,
                                bytes_total=iso_size,
                                speed_bps=bytes_written / elapsed,
                            )
                        )
                dst_f.flush()
                os.fsync(dst_f.fileno())
        except PermissionError as exc:
            raise FlashError(f"Permission denied writing to {dest_path}: {exc}") from exc
        except OSError as exc:
            raise FlashError(f"I/O error writing to {dest_path}: {exc}") from exc

        src_digest = src_hasher.hexdigest()

        if verify:
            verify_hasher = hashlib.sha256()
            bytes_read = 0
            try:
                with open(dest_path, "rb", buffering=0) as ver_f:
                    while bytes_read < iso_size:
                        to_read = min(WRITE_CHUNK_SIZE, iso_size - bytes_read)
                        chunk = ver_f.read(to_read)
                        if not chunk:
                            raise FlashError("Unexpected EOF while verifying target drive")
                        verify_hasher.update(chunk)
                        bytes_read += len(chunk)
                        if progress_cb:
                            progress_cb(
                                FlashProgress(
                                    stage=FlashStage.VERIFYING_WRITE,
                                    bytes_done=bytes_read,
                                    bytes_total=iso_size,
                                )
                            )
            except OSError as exc:
                raise FlashError(f"I/O error verifying {dest_path}: {exc}") from exc

            if verify_hasher.hexdigest() != src_digest:
                raise FlashError(
                    f"Verification failed: target SHA-256 ({verify_hasher.hexdigest()}) "
                    f"!= source SHA-256 ({src_digest})"
                )

        if progress_cb:
            progress_cb(
                FlashProgress(stage=FlashStage.DONE, bytes_done=iso_size, bytes_total=iso_size)
            )

        return FlashResult(
            success=True,
            device_path=drive.device_path,
            iso_path=str(iso_path),
            bytes_written=bytes_written,
            sha256=src_digest,
            verified=verify,
        )

    def flash_with_elevation(
        self,
        iso_path: Path,
        drive: UsbDrive,
        verify: bool = True,
        progress_cb: Optional[Callable[[FlashProgress], None]] = None,
    ) -> FlashResult:
        """Flash using OS-native privilege elevation when direct write needs admin/root."""
        if drive.is_mock or os.environ.get("REIMS_FLASHER_MOCK") == "1":
            return self.flash_direct(iso_path, drive, verify=verify, progress_cb=progress_cb)

        try:
            return self.flash_direct(iso_path, drive, verify=verify, progress_cb=progress_cb)
        except FlashError as exc:
            if "Permission denied" not in str(exc):
                raise

        return self._run_elevated_worker(iso_path, drive, verify=verify)

    def _run_elevated_worker(
        self,
        iso_path: Path,
        drive: UsbDrive,
        verify: bool,
    ) -> FlashResult:
        """Invoke `python -m reims_flasher.worker` with OS-native privilege elevation."""
        # The worker runs as root/admin, i.e. in a different security context. A result
        # file pre-created here (0600, owned by the user, inside the sticky /tmp) may be
        # impossible for it to open: modern systemd sets fs.protected_regular=2, which
        # returns EACCES even for root on O_CREAT opens of another user's file in a
        # world-writable sticky directory. So hand the worker a private directory and
        # let it create the file itself, and prefer stdout (captured from the elevated
        # process) over the file.
        result_dir = Path(tempfile.mkdtemp(prefix="reims-flasher-"))
        result_file = result_dir / "result.json"

        if getattr(sys, "frozen", False):
            base_cmd = [sys.executable, "--worker"]
        else:
            base_cmd = [sys.executable, "-m", "reims_flasher.worker"]

        worker_args = [
            *base_cmd,
            "--iso",
            str(iso_path),
            "--device",
            drive.device_path,
            "--raw-device",
            drive.raw_device_path,
            "--size",
            str(drive.size_bytes),
            "--result-file",
            str(result_file),
        ]
        if verify:
            worker_args.append("--verify")

        stdout: Optional[str] = None
        stderr: Optional[str] = None
        try:
            if self.system_name == "darwin":
                quoted_cmd = " ".join(shlex.quote(a) for a in worker_args)
                osa_script = f'do shell script "{quoted_cmd}" with administrator privileges'
                completed = subprocess.run(
                    ["osascript", "-e", osa_script], check=False, capture_output=True, text=True
                )
                stdout, stderr = completed.stdout, completed.stderr
                if completed.returncode != 0 and "User canceled" in (stderr or ""):
                    raise FlashError(
                        "Administrator authorization was cancelled; the drive was not modified."
                    )
            elif self.system_name == "linux":
                completed = subprocess.run(
                    ["pkexec", *worker_args], check=False, capture_output=True, text=True
                )
                stdout, stderr = completed.stdout, completed.stderr
                if completed.returncode in PKEXEC_AUTH_EXIT_CODES and not (
                    parse_worker_result(stdout) or self._read_result_file(result_file)
                ):
                    raise FlashError(
                        "Administrator authorization was denied or cancelled; "
                        "the drive was not modified."
                    )
            elif self.system_name == "windows":
                import ctypes

                params = subprocess.list2cmdline(worker_args[1:])
                rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)  # type: ignore[attr-defined]
                if rc <= 32:
                    raise FlashError(f"UAC elevation failed (ShellExecuteW code {rc})")
                # Wait for worker result file to be populated (stdout is not usable here)
                deadline = time.monotonic() + 1800
                while time.monotonic() < deadline:
                    if result_file.exists() and result_file.stat().st_size > 0:
                        break
                    time.sleep(0.5)
            else:
                raise FlashError(f"Privilege elevation not supported on {self.system_name}")

            data = parse_worker_result(stdout)
            if data is None:
                data = self._read_result_file(result_file)
            if data is None:
                detail = (stderr or "").strip() or (stdout or "").strip()
                message = "Elevated flash worker did not produce a result"
                if detail:
                    message = f"{message}: {detail}"
                raise FlashError(message)
            if not data.get("success"):
                raise FlashError(data.get("error") or "Unknown elevated worker error")
            return FlashResult(
                success=True,
                device_path=str(data.get("device_path", drive.device_path)),
                iso_path=str(iso_path),
                bytes_written=int(data.get("bytes_written", 0)),
                sha256=str(data.get("sha256", "")),
                verified=bool(data.get("verified", verify)),
            )
        finally:
            shutil.rmtree(result_dir, ignore_errors=True)

    @staticmethod
    def _read_result_file(result_file: Path) -> Optional[dict]:
        """Read the result JSON written by the elevated worker, if any."""
        try:
            if not result_file.exists() or result_file.stat().st_size == 0:
                return None
            payload = json.loads(result_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return payload if isinstance(payload, dict) else None
