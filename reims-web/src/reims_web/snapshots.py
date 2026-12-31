"""Compatibility wrapper for the shared snapshot/backup manager.

The implementation lives in :mod:`reims_gui.core.snapshots` so both the Qt GUI
and Reims Web use the same snapshot and backup logic.
"""
from __future__ import annotations

import shutil  # noqa: F401 - kept for callers/tests patching shutil.which

from reims_gui.core.snapshots import *  # noqa: F401,F403
from reims_gui.core.snapshots import (  # noqa: F401
    SnapshotManager,
    _find_qemu_img,
    _parse_qemu_img_snapshots,
    _qmp_hmp_command,
    _validate_identifier,
)
