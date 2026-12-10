from __future__ import annotations

from reims_gui.i18n.translator import t
from reims_gui.qt_compat import QtWidgets, Signal

QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QPushButton = QtWidgets.QPushButton
QWidget = QtWidgets.QWidget


class SetupBar(QWidget):
    """Banner that offers to download the upstream stack when it is missing.

    It is a banner, not a modal: the app must not open a dialog on launch by
    itself (that was removed on purpose), but the user still needs to see — and
    be able to fix — a machine running our fallback instead of reims-ctl.
    """

    install_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("setupBar")
        self._init_ui()
        self.setVisible(False)

    def _init_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(12)

        self.lbl_text = QLabel(t("setup.bar.text"))
        self.lbl_text.setWordWrap(True)
        self.lbl_text.setStyleSheet("color: #FDE68A; font-size: 12px; font-weight: 600;")
        layout.addWidget(self.lbl_text, 1)

        self.btn_install = QPushButton(t("setup.bar.action"))
        self.btn_install.setStyleSheet(
            "background-color: #F59E0B; color: #111827; border: none;"
            "border-radius: 6px; padding: 6px 14px; font-weight: 700; font-size: 12px;"
        )
        self.btn_install.clicked.connect(lambda: self.install_requested.emit())
        layout.addWidget(self.btn_install)

        self.setStyleSheet(
            "QWidget#setupBar { background-color: #3F2D0B; border: 1px solid #B45309;"
            " border-radius: 8px; }"
        )

    def update_state(self, needed: bool) -> None:
        self.setVisible(bool(needed))

    def retranslate(self) -> None:
        self.lbl_text.setText(t("setup.bar.text"))
        self.btn_install.setText(t("setup.bar.action"))
