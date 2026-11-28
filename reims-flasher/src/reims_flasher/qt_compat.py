"""Qt compatibility layer supporting PySide6, PyQt6, PyQt5, and MockQt."""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("reims_flasher.qt_compat")

QT_BACKEND: str | None = None

try:
    from PySide6 import QtCore, QtGui, QtWidgets  # type: ignore
    from PySide6.QtCore import Qt, QThread, QTimer, Signal, Slot  # type: ignore

    QT_BACKEND = "PySide6"
except ImportError:
    pass

if not QT_BACKEND:
    try:
        from PyQt6 import QtCore, QtGui, QtWidgets  # type: ignore
        from PyQt6.QtCore import (  # type: ignore
            QThread,
            QTimer,
            Qt,
            pyqtSignal as Signal,
            pyqtSlot as Slot,
        )

        QT_BACKEND = "PyQt6"
    except ImportError:
        pass

if not QT_BACKEND:
    try:
        from PyQt5 import QtCore, QtGui, QtWidgets  # type: ignore
        from PyQt5.QtCore import (  # type: ignore
            QThread,
            QTimer,
            Qt,
            pyqtSignal as Signal,
            pyqtSlot as Slot,
        )

        QT_BACKEND = "PyQt5"
    except ImportError:
        pass

if not QT_BACKEND:
    logger.warning("No Qt backend found. Activating MockQt stub mode.")
    QT_BACKEND = "MockQt"

    class _MockMeta(type):
        def __getattr__(cls, name: str) -> Any:
            return _MockQtObject()

    class _MockStr(str):
        def __call__(self, *args: Any, **kwargs: Any) -> str:
            return str(self)

    class _MockQtObject(metaclass=_MockMeta):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.text = _MockStr("")
            self.val = 0
            self._enabled = True
            self._checked = False

        def __mro_entries__(self, bases: Any) -> tuple[type, ...]:
            return (_MockQtObject,)

        def setEnabled(self, enabled: bool) -> None:
            self._enabled = bool(enabled)

        def isEnabled(self) -> bool:
            return self._enabled

        def setChecked(self, checked: bool) -> None:
            self._checked = bool(checked)

        def isChecked(self) -> bool:
            return self._checked

        def setValue(self, val: int) -> None:
            self.val = val

        def value(self) -> int:
            return self.val

        def currentRow(self) -> int:
            return 0

        def currentIndex(self) -> int:
            return 0

        def findData(self, *args: Any, **kwargs: Any) -> int:
            return 0

        def __ge__(self, other: Any) -> bool:
            return False

        def __lt__(self, other: Any) -> bool:
            return False

        def setText(self, text: str) -> None:
            self.text = _MockStr(text)

        def toPlainText(self) -> str:
            return str(self.text)

        def append(self, text: str) -> None:
            self.text = _MockStr((str(self.text) + "\n" + str(text)).strip())

        def connect(self, *args: Any, **kwargs: Any) -> Any:
            return self

        def emit(self, *args: Any, **kwargs: Any) -> Any:
            return self

        def __getattr__(self, name: str) -> Any:
            return _MockQtObject()

        def __call__(self, *args: Any, **kwargs: Any) -> Any:
            return _MockQtObject()

    class _MockSignal:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._callbacks: list[Any] = []

        def connect(self, cb: Any) -> None:
            self._callbacks.append(cb)

        def emit(self, *args: Any, **kwargs: Any) -> None:
            for cb in list(self._callbacks):
                cb(*args, **kwargs)

    Signal = _MockSignal  # type: ignore
    Slot = lambda *a, **kw: (lambda f: f)  # type: ignore
    Qt = _MockQtObject()  # type: ignore
    QTimer = _MockQtObject  # type: ignore
    QThread = _MockQtObject  # type: ignore
    QtCore = _MockQtObject()  # type: ignore
    QtGui = _MockQtObject()  # type: ignore
    QtWidgets = _MockQtObject()  # type: ignore
