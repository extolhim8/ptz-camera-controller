"""Dark broadcast-console look. Colours are kept in one place so a theme switch is easy."""

BG = "#15171c"
PANEL = "#1d2027"
RAISED = "#262a33"
BORDER = "#323744"
TEXT = "#e7e9ee"
MUTED = "#8b93a5"
HELP = "#a6aebf"          # explanations in Settings: muted, but easy to read
ACCENT = "#3d8bfd"
GOOD = "#2fbf71"
WARN = "#f0a020"
BAD = "#e5484d"

QSS = f"""
QWidget {{ color: {TEXT}; font-family: 'Segoe UI', 'Inter', sans-serif; font-size: 12px; }}
#Panel {{ background: {BG}; border: 1px solid {BORDER}; border-radius: 12px; }}
#Header {{ background: transparent; }}
#Title {{ font-weight: 600; font-size: 13px; }}
#Sub {{ color: {MUTED}; font-size: 11px; }}
#Section {{ background: {PANEL}; border-radius: 9px; }}
QLabel#Caption {{ color: {MUTED}; font-size: 11px; }}
QToolButton, QPushButton {{
    background: {RAISED}; border: 1px solid {BORDER}; border-radius: 7px; padding: 5px 8px;
}}
QToolButton:hover, QPushButton:hover {{ border-color: {ACCENT}; }}
QToolButton:pressed, QPushButton:pressed {{ background: {ACCENT}; }}
QToolButton:checked, QPushButton:checked {{ background: {ACCENT}; border-color: {ACCENT}; color: white; }}
QToolButton:disabled, QPushButton:disabled {{ color: #555b68; }}
QToolButton#Flat {{ background: transparent; border: none; padding: 2px 4px; font-size: 14px; }}
QToolButton#Flat:hover {{ background: {RAISED}; border-radius: 5px; }}
QPushButton#Stop {{ background: {BAD}; border: none; color: white; font-weight: 700; font-size: 13px; padding: 7px; }}
QPushButton#Stop:pressed {{ background: #ff6b6f; }}
QPushButton#Preset {{ text-align: left; padding: 6px 8px; }}
QPushButton#Preset[empty="true"] {{ color: {MUTED}; }}
QSlider::groove:horizontal {{ height: 4px; background: {BORDER}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {TEXT}; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
QMenu {{ background: {PANEL}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 5px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {ACCENT}; color: white; }}
QMenu::item:disabled {{ color: #555b68; background: transparent; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 6px; }}
QLabel#Notice {{ color: {WARN}; font-size: 11px; background: #2a2418; border-radius: 6px; padding: 5px 6px; }}
QLabel#Info {{ color: {MUTED}; font-size: 11px; }}
QTextBrowser {{ background: {BG}; border: none; }}
QScrollBar:vertical {{ background: {BG}; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {RAISED}; border-radius: 4px; min-height: 24px; }}
QScrollBar:horizontal {{ background: {BG}; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {RAISED}; border-radius: 4px; min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QDialog, QTabWidget::pane {{ background: {BG}; }}
QScrollArea {{ background: {BG}; border: none; }}
QWidget#SettingsPage {{ background: {BG}; }}
QTabBar::tab {{ background: {PANEL}; padding: 6px 12px; border-top-left-radius: 6px; border-top-right-radius: 6px; }}
QTabBar::tab:selected {{ background: {RAISED}; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {RAISED}; border: 1px solid {BORDER}; border-radius: 5px; padding: 3px 6px;
}}
QCheckBox::indicator {{ width: 16px; height: 16px; }}
QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {BORDER}; }}
/* Settings dialog */
QLabel#GroupTitle {{ color: {TEXT}; font-size: 14px; font-weight: 600; }}
QLabel#SettingLabel {{ color: {TEXT}; font-size: 13px; }}
QLabel#Help, QLabel#PageInfo {{ color: {HELP}; font-size: 12px; }}
QLabel#PageInfo {{ padding: 0 4px; }}
QLabel#Connection {{ color: {TEXT}; font-size: 12px; }}
QLabel#SafeNote {{ color: {TEXT}; font-size: 12px; background: #17291f; border: 1px solid #2a5a40;
    border-radius: 8px; padding: 9px 11px; }}
QTabWidget#SettingsTabs::pane {{ border: none; }}
QComboBox#SettingCombo {{ padding: 4px 24px 4px 8px; }}
QComboBox#SettingCombo:focus, QDoubleSpinBox#SettingNumber:focus {{ border-color: {ACCENT}; }}
QComboBox#SettingCombo::drop-down {{ border: none; width: 24px; }}
QComboBox#SettingCombo::down-arrow {{ image: none; width: 0; height: 0; }}
QComboBox#SettingCombo QLineEdit {{ background: transparent; border: none; padding: 0; }}
QComboBox#SettingCombo QAbstractItemView {{ background: {PANEL}; border: 1px solid {BORDER}; outline: none;
    selection-background-color: {ACCENT}; selection-color: white; padding: 3px; }}
QDoubleSpinBox#SettingNumber {{ padding: 3px 0; }}
QDoubleSpinBox#SettingNumber::up-button, QDoubleSpinBox#SettingNumber::down-button {{ width: 0; border: none; }}
QDoubleSpinBox#SettingNumber::up-arrow, QDoubleSpinBox#SettingNumber::down-arrow {{ image: none; width: 0; height: 0; }}
QToolButton#StepButton {{ padding: 0; font-size: 15px; }}
QToolButton#ResetButton {{ background: transparent; border: none; color: {ACCENT}; font-size: 17px; padding: 0; }}
QToolButton#ResetButton:hover {{ background: {RAISED}; border-radius: 6px; }}
"""
