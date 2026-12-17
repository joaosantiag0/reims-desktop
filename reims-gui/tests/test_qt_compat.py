"""Testes unitários para a camada de compatibilidade Qt (qt_compat)."""
from __future__ import annotations

import unittest
from reims_gui.qt_compat import QT_BACKEND, Qt, QTimer, QtCore, QtGui, QtWidgets

_TEST_QAPP = None


class TestQtCompat(unittest.TestCase):
    """Verifica se o backend Qt ativo fornece todos os símbolos e enums necessários."""

    def test_backend_detected(self):
        self.assertIn(QT_BACKEND, ["PySide6", "PyQt6", "PyQt5", "MockQt"])

    def test_core_classes_exported(self):
        self.assertTrue(hasattr(QtCore, "QObject"))
        self.assertTrue(hasattr(QtWidgets, "QWidget"))
        self.assertTrue(hasattr(QtWidgets, "QMainWindow"))
        self.assertTrue(hasattr(QtWidgets, "QApplication"))

    def test_enum_compatibility(self):
        # Alignment flags
        self.assertTrue(hasattr(Qt, "AlignCenter"))
        self.assertTrue(hasattr(Qt, "AlignmentFlag"))
        self.assertTrue(hasattr(Qt.AlignmentFlag, "AlignCenter"))

        # Orientation flags
        self.assertTrue(hasattr(Qt, "Horizontal"))
        self.assertTrue(hasattr(Qt, "Orientation"))
        self.assertTrue(hasattr(Qt.Orientation, "Horizontal"))

        # Cursor flags
        self.assertTrue(hasattr(Qt, "PointingHandCursor"))
        self.assertTrue(hasattr(Qt, "CursorShape"))
        self.assertTrue(hasattr(Qt.CursorShape, "PointingHandCursor"))

    def test_apply_theme_keeps_combo_popup_dark_with_readable_text(self):
        if QT_BACKEND == "MockQt":
            self.skipTest("Sem QApplication real neste ambiente")
        global _TEST_QAPP
        _TEST_QAPP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        app = _TEST_QAPP
        from reims_gui.ui.theme import apply_theme

        old_palette = app.palette()
        old_qss = app.styleSheet()
        combo = None
        try:
            apply_theme(app)
            palette = app.palette()

            def color_role(name):
                role_enum = getattr(QtGui.QPalette, "ColorRole", None)
                if role_enum is not None and hasattr(role_enum, name):
                    return getattr(role_enum, name)
                return getattr(QtGui.QPalette, name)

            base = palette.color(color_role("Base"))
            text = palette.color(color_role("Text"))
            self.assertLess(base.lightness(), 80, "Base palette must be dark")
            self.assertGreater(text.lightness(), 200, "Text palette must be light")
            self.assertIn("QComboBox QAbstractItemView", app.styleSheet())

            combo = QtWidgets.QComboBox()
            combo.addItem("First")
            combo.addItem("Second")
            combo.show()
            combo.showPopup()
            app.processEvents()
            view = combo.view()
            view_base = view.palette().base().color()
            view_text = view.palette().text().color()
            self.assertLess(view_base.lightness(), 80, "Combo popup must be dark")
            self.assertGreater(view_text.lightness(), 200, "Combo popup text must be light")
            combo.hidePopup()
        finally:
            if combo is not None:
                combo.close()
            app.setPalette(old_palette)
            app.setStyleSheet(old_qss)


if __name__ == "__main__":
    unittest.main()
