"""Modern dark styling for Reims Desktop Control Center."""

DARK_THEME_QSS = """
QMainWindow, QDialog {
    background-color: #0B0D14;
    color: #F1F5F9;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
}

QWidget {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    color: #F1F5F9;
}

QWidget#contentRoot, QWidget#contentArea, QWidget#vmColumn,
QWidget#vmScrollContent, QWidget#wizardPage {
    background-color: transparent;
}

/* Header & Hero */
#appHeader {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #171426, stop:0.48 #111524, stop:1 #0D1320);
    border-bottom: 1px solid #262A3A;
}

#brandTitle {
    font-size: 19px;
    font-weight: 800;
    color: #FFFFFF;
    letter-spacing: 0.2px;
}

#brandSubtitle {
    font-size: 11px;
    color: #94A3B8;
}

#brandLogo {
    background-color: rgba(139, 92, 246, 0.12);
    border: 1px solid #3B3563;
    border-radius: 12px;
    padding: 1px;
}

#statChip {
    background-color: rgba(18, 20, 32, 0.82);
    border: 1px solid #292D40;
    border-radius: 11px;
    padding: 5px 12px;
    font-size: 11px;
    font-weight: 600;
    color: #CBD5E1;
}

#sectionTitle {
    font-size: 15px;
    font-weight: 700;
    color: #F8FAFC;
}

#sectionBadge {
    background-color: rgba(139, 92, 246, 0.15);
    color: #C4B5FD;
    border: 1px solid rgba(139, 92, 246, 0.35);
    border-radius: 10px;
    padding: 2px 9px;
    font-size: 11px;
    font-weight: 600;
}

/* Doctor Bar */
#doctorBar {
    background-color: #121522;
    border: 1px solid #262A3A;
    border-radius: 12px;
}

/* Resource Monitor Bar (CPU/RAM charts) */
#resourceBar {
    background-color: #121522;
    border: 1px solid #262A3A;
    border-radius: 12px;
}

.doctor-item {
    font-size: 12px;
    font-weight: 500;
    color: #94A3B8;
}

.doctor-item-ok {
    color: #22C55E;
    font-size: 12px;
    font-weight: 600;
}

.doctor-item-warn {
    color: #EF4444;
    font-size: 12px;
    font-weight: 600;
}

/* VM Card */
#vmCard {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #171A29, stop:1 #121522);
    border: 1px solid #262A3A;
    border-radius: 14px;
    padding: 0px;
}

#vmCard:hover {
    border-color: #7C3AED;
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #1B1D33, stop:1 #141728);
}

#vmCardTitle {
    font-size: 15px;
    font-weight: 700;
    color: #FFFFFF;
}

#vmCardMeta {
    font-size: 11px;
    color: #94A3B8;
}

#specGrid {
    background-color: #0E101B;
    border: 1px solid #24283A;
    border-radius: 10px;
    padding: 6px 8px;
}

.spec-label {
    font-size: 10px;
    color: #7C86A2;
    font-weight: 600;
}

.spec-value {
    font-size: 13px;
    font-weight: 700;
    color: #F8FAFC;
}

/* Empty state */
#emptyState {
    background-color: #121522;
    border: 1px dashed #30364D;
    border-radius: 16px;
}

#emptyTitle {
    font-size: 18px;
    font-weight: 700;
    color: #E2E8F0;
    background: transparent;
}

#emptyDesc {
    font-size: 13px;
    color: #94A3B8;
    max-width: 460px;
    background: transparent;
}

/* Status Badges */
.badge-running {
    background-color: rgba(34, 197, 94, 0.15);
    color: #22C55E;
    border: 1px solid rgba(34, 197, 94, 0.4);
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}

.badge-stopped {
    background-color: rgba(148, 163, 184, 0.15);
    color: #94A3B8;
    border: 1px solid rgba(148, 163, 184, 0.3);
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}

/* Buttons */
QPushButton {
    background-color: #1B1E2D;
    color: #F8FAFC;
    border: 1px solid #2E3448;
    border-radius: 8px;
    padding: 8px 14px;
    font-size: 12px;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #252A3D;
    border-color: #4A5270;
}

QPushButton:pressed {
    background-color: #151824;
}

QPushButton:disabled {
    color: #64748B;
    background-color: #141722;
    border-color: #222638;
}

QPushButton#primaryBtn {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #7C3AED, stop:0.5 #4F46E5, stop:1 #2563EB);
    color: #FFFFFF;
    border: 1px solid #6366F1;
}

QPushButton#primaryBtn:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #8B5CF6, stop:0.5 #6366F1, stop:1 #3B82F6);
    border-color: #818CF8;
}

QPushButton#secondaryBtn {
    background-color: rgba(139, 92, 246, 0.12);
    color: #DDD6FE;
    border: 1px solid rgba(139, 92, 246, 0.35);
}

QPushButton#secondaryBtn:hover {
    background-color: rgba(139, 92, 246, 0.22);
    border-color: rgba(139, 92, 246, 0.6);
}

QPushButton#ghostBtn {
    background-color: transparent;
    color: #A5B4FC;
    border: 1px solid transparent;
    padding: 5px 8px;
}

QPushButton#ghostBtn:hover {
    background-color: rgba(139, 92, 246, 0.12);
    border-color: rgba(139, 92, 246, 0.25);
}

QPushButton#dangerBtn {
    background-color: rgba(239, 68, 68, 0.15);
    color: #F87171;
    border: 1px solid rgba(239, 68, 68, 0.35);
}

QPushButton#dangerBtn:hover {
    background-color: #EF4444;
    color: #FFFFFF;
}

/* Inputs, Combos, SpinBoxes */
QLineEdit, QComboBox, QSpinBox {
    background-color: #0E101B;
    color: #F8FAFC;
    border: 1px solid #2E3448;
    border-radius: 8px;
    padding: 7px 10px;
    font-size: 12px;
    selection-background-color: #4F46E5;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border-color: #8B5CF6;
}

QComboBox::drop-down {
    border: none;
    width: 22px;
}

QComboBox::down-arrow {
    image: none;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid #94A3B8;
    margin-right: 8px;
}

QSpinBox::up-button, QSpinBox::down-button {
    background-color: #1B1E2D;
    border: none;
    width: 16px;
}

QSlider::groove:horizontal {
    border: 1px solid #2E3448;
    height: 6px;
    background: #0E101B;
    border-radius: 3px;
}

QSlider::sub-page:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #7C3AED, stop:1 #2563EB);
    border-radius: 3px;
}

QSlider::handle:horizontal {
    background: #FFFFFF;
    border: 2px solid #7C3AED;
    width: 14px;
    margin-top: -5px;
    margin-bottom: -5px;
    border-radius: 7px;
}

QScrollArea {
    border: none;
    background-color: transparent;
}

QScrollArea#vmScrollArea {
    background-color: transparent;
}

/* Tabs */
QTabWidget::pane {
    border: 1px solid #262A3A;
    border-radius: 8px;
    background-color: #121522;
}

QTabBar::tab {
    background-color: #0E101B;
    color: #94A3B8;
    border: 1px solid #262A3A;
    border-bottom: none;
    padding: 8px 16px;
    margin-right: 2px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    font-size: 12px;
    font-weight: 600;
}

QTabBar::tab:selected {
    background-color: #121522;
    color: #F8FAFC;
    border-color: #7C3AED;
}

QTabBar::tab:hover:!selected {
    background-color: #1B1E2D;
}

/* Group Boxes */
QGroupBox {
    background-color: #121522;
    border: 1px solid #262A3A;
    border-radius: 10px;
    margin-top: 14px;
    padding: 10px;
    font-size: 12px;
    font-weight: 600;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 4px;
    color: #94A3B8;
}

/* Lists */
QListWidget, QListView {
    background-color: #0E101B;
    color: #F8FAFC;
    border: 1px solid #2E3448;
    border-radius: 10px;
    padding: 4px;
}

QListWidget::item {
    padding: 6px 8px;
    border-radius: 6px;
}

QListWidget::item:selected {
    background-color: rgba(139, 92, 246, 0.18);
    color: #FFFFFF;
}

QListWidget::item:hover {
    background-color: #1B1E2D;
}

/* Checkboxes & Radios */
QCheckBox, QRadioButton {
    color: #E2E8F0;
    spacing: 8px;
}

QCheckBox::indicator, QRadioButton::indicator {
    width: 16px;
    height: 16px;
}

/* Text Editors */
QTextEdit, QPlainTextEdit {
    background-color: #0E101B;
    color: #F8FAFC;
    border: 1px solid #2E3448;
    border-radius: 8px;
    font-size: 12px;
}

/* Combo Box Popup */
QComboBox QAbstractItemView {
    background-color: #0E101B;
    color: #F8FAFC;
    border: 1px solid #2E3448;
    border-radius: 8px;
    outline: 0;
    padding: 4px;
    selection-background-color: #4F46E5;
    selection-color: #FFFFFF;
}

QComboBox QAbstractItemView::item {
    background-color: #0E101B;
    color: #F8FAFC;
    min-height: 24px;
    padding: 4px 8px;
}

QComboBox QAbstractItemView::item:selected,
QComboBox QAbstractItemView::item:hover {
    background-color: #4F46E5;
    color: #FFFFFF;
}

/* USB Panel & dashboard cards */
#usbPanel {
    background-color: #121522;
    border: 1px solid #262A3A;
    border-radius: 14px;
}

#panelTitle {
    font-size: 14px;
    font-weight: 700;
    color: #FFFFFF;
    background: transparent;
}

#panelDesc {
    font-size: 11px;
    color: #94A3B8;
    background: transparent;
}

#usbList {
    background-color: #0E101B;
    border: 1px solid #24283A;
    border-radius: 10px;
    padding: 4px;
    font-size: 11px;
}

/* Wizard */
#wizardSidebar {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #1A1430, stop:0.45 #13162A, stop:1 #0E111E);
    border-right: 1px solid #262A3A;
}

#wizardBrand {
    color: #A78BFA;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1px;
    background: transparent;
}

#wizardSidebarTitle {
    color: #FFFFFF;
    font-size: 18px;
    font-weight: 800;
    background: transparent;
}

#wizardSidebarSubtitle {
    color: #94A3B8;
    font-size: 11px;
    background: transparent;
}

#wizardStepActive {
    background-color: rgba(139, 92, 246, 0.20);
    border: 1px solid rgba(139, 92, 246, 0.55);
    border-radius: 9px;
    padding: 8px 10px;
    color: #FFFFFF;
    font-size: 12px;
    font-weight: 700;
}

#wizardStepDone {
    background-color: rgba(34, 197, 94, 0.08);
    border: 1px solid rgba(34, 197, 94, 0.20);
    border-radius: 9px;
    padding: 8px 10px;
    color: #86EFAC;
    font-size: 12px;
    font-weight: 600;
}

#wizardStepIdle {
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 8px 10px;
    color: #7C86A2;
    font-size: 12px;
    font-weight: 500;
}

#wizardHostCard {
    background-color: rgba(14, 16, 27, 0.75);
    border: 1px solid #2B3046;
    border-radius: 10px;
    padding: 10px;
    color: #94A3B8;
    font-size: 10px;
}

#wizardPageTitle {
    color: #FFFFFF;
    font-size: 20px;
    font-weight: 800;
    background: transparent;
}

#wizardPageSubtitle {
    color: #94A3B8;
    font-size: 12px;
    background: transparent;
}

#wizardCard {
    background-color: #121522;
    border: 1px solid #262A3A;
    border-radius: 12px;
}

#wizardCardTitle {
    color: #F8FAFC;
    font-size: 13px;
    font-weight: 700;
    background: transparent;
}

#wizardFieldLabel {
    color: #CBD5E1;
    font-size: 12px;
    font-weight: 600;
    background: transparent;
}

#wizardHint {
    color: #94A3B8;
    font-size: 11px;
    background: transparent;
}

#wizardError {
    color: #F87171;
    font-size: 12px;
    font-weight: 600;
    background: transparent;
}

#wizardMaxBadge {
    color: #A5B4FC;
    font-size: 11px;
    font-weight: 600;
    background: transparent;
}

#wizardReview {
    color: #E2E8F0;
    font-size: 12px;
    background: transparent;
}

#wizardFooter {
    background-color: transparent;
    border-top: 1px solid #222638;
    padding-top: 4px;
}

#wizardStepCounter {
    color: #94A3B8;
    font-size: 11px;
    font-weight: 600;
    background: transparent;
}

/* VM Settings dialog */
QWidget#settingsPage {
    background-color: transparent;
}

QScrollArea#settingsScroll {
    background-color: transparent;
    border: none;
}

#vmSettingsHeader {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #1A1430, stop:0.55 #12172A, stop:1 #0D1320);
    border-bottom: 1px solid #262A3A;
}

#settingsIconBadge {
    background-color: rgba(139, 92, 246, 0.16);
    border: 1px solid rgba(139, 92, 246, 0.45);
    border-radius: 12px;
    color: #C4B5FD;
    font-size: 18px;
}

#vmSettingsTitle {
    color: #FFFFFF;
    font-size: 18px;
    font-weight: 800;
    background: transparent;
}

#vmSettingsSubtitle {
    color: #94A3B8;
    font-size: 11px;
    background: transparent;
}

#settingsVmBadge {
    background-color: rgba(139, 92, 246, 0.15);
    color: #C4B5FD;
    border: 1px solid rgba(139, 92, 246, 0.38);
    border-radius: 10px;
    padding: 4px 10px;
    font-size: 11px;
    font-weight: 600;
}

QTabWidget#vmSettingsTabs::pane {
    background-color: transparent;
    border: none;
    border-top: 1px solid #222638;
    border-radius: 0;
}

QTabWidget#vmSettingsTabs QTabBar::tab {
    background-color: transparent;
    color: #94A3B8;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    padding: 9px 14px;
    font-size: 12px;
    font-weight: 600;
}

QTabWidget#vmSettingsTabs QTabBar::tab:selected {
    color: #FFFFFF;
    background-color: rgba(139, 92, 246, 0.10);
    border-bottom: 2px solid #8B5CF6;
}

QTabWidget#vmSettingsTabs QTabBar::tab:hover:!selected {
    color: #E2E8F0;
    background-color: rgba(255, 255, 255, 0.04);
}

#settingsCard {
    background-color: #121522;
    border: 1px solid #262A3A;
    border-radius: 12px;
}

#folderShareCard {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #171A2C, stop:1 #141728);
    border: 1px solid rgba(139, 92, 246, 0.42);
    border-radius: 12px;
}

#settingsCardTitle {
    color: #F8FAFC;
    font-size: 13px;
    font-weight: 700;
    background: transparent;
}

#settingsHint {
    color: #94A3B8;
    font-size: 11px;
    background: transparent;
}

#settingsStatusOk {
    color: #34D399;
    font-size: 11px;
    font-weight: 600;
    background: transparent;
}

#settingsStatusWarn {
    color: #F59E0B;
    font-size: 11px;
    font-weight: 600;
    background: transparent;
}

#settingsStatusMuted {
    color: #64748B;
    font-size: 11px;
    background: transparent;
}

#vmSettingsFooter {
    background-color: #0E111C;
    border-top: 1px solid #222638;
}

/* Scrollbars */
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background: #2E3448;
    border-radius: 5px;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: #4A5270;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}

QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 0;
}

QScrollBar::handle:horizontal {
    background: #2E3448;
    border-radius: 5px;
    min-width: 24px;
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}

/* Tooltips */
QToolTip {
    background-color: #171A29;
    color: #F8FAFC;
    border: 1px solid #3A4058;
    padding: 5px;
    font-size: 12px;
}
"""


def apply_theme(app) -> None:
    """Apply the dark stylesheet and a matching Qt palette.

    The palette is essential for popup windows such as QComboBox dropdowns:
    their top-level container does not inherit the widget stylesheet's
    background, so without a dark Window/Base palette they render white while
    the text stays light (white-on-white dropdowns).
    """
    if app is None:
        return
    try:
        app.setStyleSheet(DARK_THEME_QSS)
    except Exception:
        pass

    try:
        from reims_gui.qt_compat import QT_BACKEND, QtGui
    except Exception:
        return
    if QT_BACKEND == "MockQt":
        return

    palette = app.palette()
    colors = {
        "Window": "#121522",
        "WindowText": "#F1F5F9",
        "Base": "#0E101B",
        "AlternateBase": "#141728",
        "Text": "#F8FAFC",
        "Button": "#1B1E2D",
        "ButtonText": "#F8FAFC",
        "BrightText": "#FFFFFF",
        "Highlight": "#4F46E5",
        "HighlightedText": "#FFFFFF",
        "ToolTipBase": "#171A29",
        "ToolTipText": "#F8FAFC",
        "PlaceholderText": "#64748B",
    }
    role_enum = getattr(QtGui.QPalette, "ColorRole", None)
    for name, value in colors.items():
        try:
            role = getattr(role_enum, name) if role_enum is not None and hasattr(role_enum, name) else getattr(QtGui.QPalette, name)
            palette.setColor(role, QtGui.QColor(value))
        except Exception:
            continue
    try:
        app.setPalette(palette)
    except Exception:
        pass
