"""
GOStream Dark Theme Stylesheet (Jellyfin-Inspired UI)
"""

DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #101014;
    color: #EAECEF;
    font-family: "Segoe UI", "Inter", Arial, sans-serif;
    font-size: 13px;
}

QFrame#Sidebar {
    background-color: #16171D;
    border-right: 1px solid #252732;
}

QFrame#TopBar {
    background-color: #16171D;
    border-bottom: 1px solid #252732;
}

QFrame#Card {
    background-color: #1A1C24;
    border: 1px solid #262936;
    border-radius: 10px;
}

QFrame#Card:hover {
    background-color: #212430;
    border: 1px solid #7C5CFF;
}

QFrame#Panel {
    background-color: #161820;
    border: 1px solid #252836;
    border-radius: 10px;
}

QLabel#AppTitle {
    font-size: 20px;
    font-weight: 700;
    color: #FFFFFF;
}

QLabel#SectionTitle {
    font-size: 16px;
    font-weight: 700;
    color: #FFFFFF;
}

QLabel#MutedText {
    color: #8E95A5;
    font-size: 12px;
}

QLabel#BadgeVideo {
    background-color: #2A214A;
    color: #B49BFF;
    border: 1px solid #5B3FD1;
    border-radius: 4px;
    padding: 2px 6px;
    font-size: 10px;
    font-weight: 700;
}

QLabel#BadgeAudio {
    background-color: #15333E;
    color: #5CE1E6;
    border: 1px solid #237A8C;
    border-radius: 4px;
    padding: 2px 6px;
    font-size: 10px;
    font-weight: 700;
}

QPushButton {
    background-color: #232634;
    color: #EAECEF;
    border: 1px solid #32364A;
    border-radius: 7px;
    padding: 7px 14px;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #2C3042;
    border-color: #7C5CFF;
}

QPushButton:pressed {
    background-color: #1C1F2B;
}

QPushButton:disabled {
    background-color: #191B24;
    color: #5C6170;
    border-color: #232633;
}

QPushButton#PrimaryBtn {
    background-color: #7C5CFF;
    color: #FFFFFF;
    border: none;
}

QPushButton#PrimaryBtn:hover {
    background-color: #8E72FF;
}

QPushButton#PrimaryBtn:pressed {
    background-color: #6747E6;
}

QPushButton#DangerBtn {
    background-color: #D94350;
    color: #FFFFFF;
    border: none;
}

QPushButton#DangerBtn:hover {
    background-color: #E85663;
}

QPushButton#SuccessBtn {
    background-color: #1F9D68;
    color: #FFFFFF;
    border: none;
}

QPushButton#SuccessBtn:hover {
    background-color: #27B479;
}

QPushButton#NavBtn {
    background-color: transparent;
    border: none;
    border-radius: 8px;
    text-align: left;
    padding: 10px 14px;
    color: #A7AEBE;
    font-size: 13px;
    font-weight: 600;
}

QPushButton#NavBtn:hover {
    background-color: #212430;
    color: #FFFFFF;
}

QPushButton#NavBtn[active="true"] {
    background-color: #292344;
    color: #FFFFFF;
    border-left: 3px solid #7C5CFF;
}

QLineEdit, QSpinBox, QComboBox {
    background-color: #12141B;
    color: #FFFFFF;
    border: 1px solid #2C3040;
    border-radius: 7px;
    padding: 6px 10px;
}

QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
    border: 1px solid #7C5CFF;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}

QComboBox QAbstractItemView {
    background-color: #191C26;
    color: #FFFFFF;
    selection-background-color: #7C5CFF;
    border: 1px solid #32364A;
}

QTableWidget {
    background-color: #13151C;
    alternate-background-color: #181B24;
    gridline-color: #252836;
    border: 1px solid #252836;
    border-radius: 8px;
    selection-background-color: #362B66;
    selection-color: #FFFFFF;
}

QHeaderView::section {
    background-color: #1C1F2B;
    color: #C4C9D6;
    padding: 7px 10px;
    border: none;
    border-bottom: 1px solid #2C3040;
    font-weight: 700;
}

QPlainTextEdit {
    background-color: #0D0F14;
    color: #B6F0C8;
    border: 1px solid #252836;
    border-radius: 8px;
    font-family: "Consolas", "Cascadia Code", monospace;
    font-size: 12px;
    padding: 8px;
}

QSlider::groove:horizontal {
    border: none;
    height: 6px;
    background: #2C3042;
    border-radius: 3px;
}

QSlider::sub-page:horizontal {
    background: #7C5CFF;
    border-radius: 3px;
}

QSlider::handle:horizontal {
    background: #FFFFFF;
    border: 2px solid #7C5CFF;
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 8px;
}

QProgressBar {
    background-color: #1E212D;
    border: 1px solid #2C3042;
    border-radius: 6px;
    text-align: center;
    color: #FFFFFF;
    font-weight: 600;
    height: 20px;
}

QProgressBar::chunk {
    background-color: #7C5CFF;
    border-radius: 5px;
}

QScrollArea {
    border: none;
    background-color: transparent;
}

QScrollBar:vertical {
    background: #12141B;
    width: 10px;
    margin: 0px;
}

QScrollBar::handle:vertical {
    background: #2F3346;
    min-height: 28px;
    border-radius: 5px;
}

QScrollBar::handle:vertical:hover {
    background: #474D69;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""
