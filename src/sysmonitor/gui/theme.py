from PySide6.QtGui import QColor, QPalette

BG, CARD, BORDER = "#0f1217", "#181d25", "#272e39"
TEXT, MUTED = "#e6e9ef", "#8b94a5"
CPU, MEMORY, GPU = "#4ea1ff", "#b48cff", "#4fd6a0"
IN, OUT = "#ffb454", "#ff7ab6"
OK, BAD = "#4fd6a0", "#ff5d5d"

def palette() -> QPalette:
    """Lets Fusion draw checkboxes, spin arrows and dialogs legibly on dark."""
    p = QPalette()
    role = QPalette.ColorRole
    for name, color in (
            (role.Window, BG), (role.Base, CARD), (role.Button, "#2b3442"),
            (role.WindowText, TEXT), (role.Text, TEXT), (role.ButtonText, TEXT),
            (role.Highlight, CPU), (role.HighlightedText, BG), (role.PlaceholderText, MUTED),
            (role.Light, "#6b778c"), (role.Mid, "#3a4454"), (role.Dark, "#07090c")):
        p.setColor(name, QColor(color))
    return p


STYLE = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-size: 10pt; }}
QFrame#card {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; }}
QFrame#card QLabel, QFrame#card QProgressBar {{ background: transparent; }}
QLabel#title {{ color: {MUTED}; font-weight: 600; }}
QLabel#value {{ font-size: 22pt; font-weight: 600; }}
QLabel#detail {{ color: {MUTED}; }}
QLabel#status {{ border-radius: 12px; padding: 4px 14px; font-weight: 600; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 8px 18px; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {CPU}; }}
QPushButton {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 6px; padding: 6px 16px; }}
QPushButton:hover {{ border-color: {CPU}; }}
QPushButton:disabled {{ color: {MUTED}; }}
QLineEdit, QListWidget, QTreeView {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 6px; padding: 4px; }}
QTreeView {{ gridline-color: transparent; selection-background-color: #27405f; selection-color: {TEXT}; }}
QHeaderView::section {{ background: {BG}; color: {MUTED}; border: none; padding: 6px; }}
QProgressBar {{ border: none; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid {MUTED}; border-radius: 3px; }}
QCheckBox::indicator:checked {{ background: {CPU}; border-color: {CPU}; }}
"""
