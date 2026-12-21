"""White, grey, red and black theme for the desktop app."""

WHITE = "#FFFFFF"
PANEL = "#F3F4F6"
PANEL2 = "#E5E7EB"
BORDER = "#D1D5DB"
GREY = "#6B7280"
BLACK = "#111111"
RED = "#C8102E"
DARKRED = "#8B0A1F"
MEDIUM = "#4B5563"
LOW = "#9CA3AF"

QSS = f"""
* {{ font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif; font-size: 10pt; color: {BLACK}; }}
QMainWindow, QWidget#central, QStackedWidget, QScrollArea, QWidget#page {{ background: {WHITE}; }}
QWidget#topbar {{ background: {BLACK}; }}
QWidget#topbar QLabel {{ color: {WHITE}; }}
QLabel#logo {{ font-size: 15pt; font-weight: 700; }}
QLabel#projname {{ color: #C9CDD3; }}
QLineEdit#topsearch {{ background: #2A2A2A; color: {WHITE}; border: 1px solid #3A3A3A; border-radius: 6px;
    padding: 5px 10px; min-width: 220px; }}
QLineEdit#topsearch:focus {{ border-color: {RED}; }}
QPushButton#analyze {{ background: {RED}; color: {WHITE}; font-weight: 700; font-size: 11pt; border: 0;
    border-radius: 6px; padding: 8px 26px; }}
QPushButton#analyze:hover {{ background: #A50D26; }}
QPushButton#analyze:disabled {{ background: #5A1A24; color: #C9CDD3; }}
QWidget#sidebar {{ background: {PANEL}; border-right: 1px solid {BORDER}; }}
QPushButton#nav {{ text-align: left; padding: 10px 16px; border: 0; border-left: 4px solid transparent;
    background: transparent; color: {MEDIUM}; font-size: 10.5pt; }}
QPushButton#nav:hover {{ background: {PANEL2}; color: {BLACK}; }}
QPushButton#nav:checked {{ background: {WHITE}; color: {BLACK}; border-left: 4px solid {RED}; font-weight: 600; }}
QPushButton#nav:disabled {{ color: {LOW}; }}
QLabel#h1 {{ font-size: 16pt; font-weight: 700; }}
QLabel#h2 {{ font-size: 11.5pt; font-weight: 600; }}
QLabel#muted {{ color: {GREY}; }}
QLabel#drop {{ border: 2px dashed {BORDER}; border-radius: 10px; color: {GREY}; padding: 22px; background: {PANEL}; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 8px; margin-top: 14px; padding: 14px 12px 10px 12px; background: {WHITE}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; font-weight: 600; }}
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {{ background: {WHITE}; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 8px; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {{ border: 1px solid {RED}; }}
QPushButton {{ background: {WHITE}; border: 1px solid {BORDER}; border-radius: 6px; padding: 6px 14px; }}
QPushButton:hover {{ border-color: {GREY}; background: {PANEL}; }}
QPushButton#primary {{ background: {BLACK}; color: {WHITE}; border: 0; font-weight: 600; padding: 8px 20px; }}
QPushButton#primary:hover {{ background: #333333; }}
QPushButton#primary:disabled {{ background: {LOW}; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: 0; }}
QProgressBar {{ border: 1px solid {BORDER}; border-radius: 5px; background: {PANEL}; height: 14px; text-align: center; font-size: 8.5pt; }}
QProgressBar::chunk {{ background: {RED}; border-radius: 4px; }}
QTableWidget, QListWidget {{ border: 1px solid {BORDER}; border-radius: 6px; gridline-color: {PANEL2};
    selection-background-color: #FBE7EA; selection-color: {BLACK}; alternate-background-color: #FAFAFB; }}
QHeaderView::section {{ background: {PANEL}; border: 0; border-bottom: 1px solid {BORDER}; padding: 6px; font-weight: 600; color: {MEDIUM}; }}
QStatusBar {{ background: {PANEL}; border-top: 1px solid {BORDER}; color: {MEDIUM}; }}
QToolTip {{ background: {BLACK}; color: {WHITE}; border: 0; padding: 4px 8px; }}
QScrollBar:vertical {{ background: {PANEL}; width: 10px; }}
QScrollBar::handle:vertical {{ background: {LOW}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
"""
