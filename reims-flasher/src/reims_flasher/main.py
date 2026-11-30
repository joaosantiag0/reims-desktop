"""Application entrypoint for Reims USB Flasher."""
from __future__ import annotations

import logging
import sys

from reims_flasher.qt_compat import QT_BACKEND, QtWidgets
from reims_flasher.ui.main_window import FlasherMainWindow


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--worker":
        from reims_flasher.worker import main as worker_main

        return int(worker_main(sys.argv[2:]))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    if QT_BACKEND == "MockQt":
        logging.getLogger(__name__).error("No Qt backend available to launch GUI.")
        return 1

    app = QtWidgets.QApplication(sys.argv)
    window = FlasherMainWindow()
    window.show()
    return int(app.exec())


if __name__ == "__main__":
    sys.exit(main())
