#!/usr/bin/env python3
"""Main entry point for Reims Control Center."""

import argparse
import logging
import sys

from reims_gui.qt_compat import Qt, QtWidgets
QApplication = QtWidgets.QApplication

from reims_gui.core import prefs
from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.core.single_instance import SingleInstance, activate_existing_window
from reims_gui.i18n.translator import Translator, normalize_language_tag
from reims_gui.ui.main_window import MainWindow
from reims_gui.ui.theme import DARK_THEME_QSS

logger = logging.getLogger(__name__)


def main():
    parser = argparse.ArgumentParser(description="Reims Desktop GUI for reims-desktop-ctl")
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Run in mock/demo mode without requiring reims-desktop-ctl or real KVM/Vulkan hardware",
    )
    parser.add_argument(
        "--lang",
        type=str,
        default=None,
        help="Force initial language (pt_BR, en_US, es_ES)",
    )
    parser.add_argument(
        "--binary",
        type=str,
        default=None,
        help="Custom path to reims-desktop-ctl binary",
    )
    parser.add_argument(
        "--open-last-vm",
        action="store_true",
        help="Automatically start the last used VM at launch, without asking",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    # High-DPI attributes are handled automatically in Qt 6
    app = QApplication(sys.argv)
    app.setApplicationName("Reims Desktop")
    app.setOrganizationName("Reims Desktop")
    app.setStyleSheet(DARK_THEME_QSS)

    # Initialize translator: an explicit --lang wins, then the language the
    # user picked in Settings, and finally the OS language (Translator default).
    preferred = args.lang or prefs.get_language()
    normalized = normalize_language_tag(preferred) if preferred else None
    if normalized:
        Translator.get_instance().set_language(normalized)

    client = ReimsCtlClient(binary_path=args.binary, mock=args.mock)

    # Exactly one Control window: a second launch (desktop icon clicked twice,
    # or run from a terminal while it is open) brings the existing window to
    # the front and exits instead of duplicating it.
    instance = SingleInstance()
    if not instance.acquire():
        logger.info("Reims Desktop Control já está aberto; ativando a janela existente.")
        activated = activate_existing_window()
        if not activated:
            # Sem wmctrl/xdotool não há como trazer a janela à frente; avisa
            # em vez de sair em silêncio (parece que "nada abriu").
            print(
                "Reims Desktop Control já está em execução.",
                file=sys.stderr,
            )
        return 0

    window = MainWindow(client=client, open_last_vm=args.open_last_vm)
    window.show()

    try:
        return app.exec()
    finally:
        instance.release()


if __name__ == "__main__":
    main()
