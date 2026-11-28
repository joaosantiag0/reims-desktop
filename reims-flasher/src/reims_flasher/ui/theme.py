"""Dark theme stylesheet matching Reims Desktop Control Center."""
from __future__ import annotations

DARK_THEME_QSS = """
QMainWindow, QDialog {
    background-color: #121418;
    color: #F1F5F9;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
}

QWidget {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    color: #F1F5F9;
}

#appHeader {
    background-color: #1A1D24;
    border-bottom: 1px solid #2B303B;
    padding: 12px 18px;
}

#brandTitle {
    font-size: 16px;
    font-weight: 700;
    color: #FFFFFF;
}

#brandSubtitle {
    font-size: 11px;
    color: #94A3B8;
}

#stepCard {
    background-color: #1A1D24;
    border: 1px solid #2B303B;
    border-radius: 10px;
    padding: 14px;
}

#stepTitle {
    font-size: 14px;
    font-weight: 700;
    color: #FFFFFF;
}

#mutedNote {
    font-size: 11px;
    color: #94A3B8;
}

#shaLabel {
    font-family: monospace;
    font-size: 11px;
    color: #60A5FA;
}

QPushButton {
    background-color: #262B36;
    border: 1px solid #374151;
    border-radius: 6px;
    padding: 7px 14px;
    color: #F1F5F9;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #323846;
    border-color: #3B82F6;
}

QPushButton:disabled {
    background-color: #1E222B;
    color: #64748B;
    border-color: #2B303B;
}

#primaryBtn {
    background-color: #2563EB;
    border: 1px solid #3B82F6;
    color: #FFFFFF;
    padding: 9px 18px;
    font-size: 13px;
}

#primaryBtn:hover {
    background-color: #1D4ED8;
}

#primaryBtn:disabled {
    background-color: #1E293B;
    border-color: #334155;
    color: #64748B;
}

QComboBox, QListWidget {
    background-color: #121418;
    border: 1px solid #2B303B;
    border-radius: 6px;
    padding: 6px;
    color: #F1F5F9;
}

QProgressBar {
    background-color: #121418;
    border: 1px solid #2B303B;
    border-radius: 6px;
    text-align: center;
    height: 20px;
    color: #FFFFFF;
}

QProgressBar::chunk {
    background-color: #3B82F6;
    border-radius: 5px;
}
"""
