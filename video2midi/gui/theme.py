"""Obsidian Swiss + Iris-Slate design tokens, typography, vector icons, and QSS."""

from __future__ import annotations

import sys
from functools import lru_cache

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QProxyStyle, QStyle, QStyleFactory

APP_NAME = 'video2pianonotes'
TAGLINE = 'From falling light to notation-ready MIDI.'

# Locked color & surface tokens (Obsidian Swiss + Iris-Slate)
BG_CHROME = '#0A0A0B'
BG_CANVAS = '#050506'
BG_PANEL = '#101012'
BG_FOOTER = '#0C0C0E'
BG_ACTIVE_ROW = '#1A1A1E'
BG_HOVER = '#16161A'
BG_TILE = '#121215'
BG_BUTTON = '#141418'

BORDER_HAIRLINE = '#202024'
BORDER_FIELD = '#28282E'
BORDER_BUTTON = '#2A2A32'
TRACK_UNFILLED = '#242429'

INK_PRIMARY = '#F4F4F5'
INK_SECONDARY = '#A1A1AA'
INK_MUTED = '#7A7A84'
INK_DISABLED = '#52525B'

ACCENT = '#A393D1'
ACCENT_LIGHT = '#B5A6E0'

PIN_LOCKED = '#22C55E'
PIN_INVALID = '#FF5964'

LOGO_SVG = """<svg viewBox="0 0 32 32" fill="none" xmlns="http://www.w3.org/2000/svg">
  <path d="M5.5 7.5L16.5 16L5.5 24.5V7.5Z" fill="#F4F4F5"/>
  <rect x="19" y="7" width="3.6" height="12.5" rx="0.6" fill="#A393D1"/>
  <rect x="24.2" y="12.5" width="3.6" height="12.5" rx="0.6" fill="#B5A6E0"/>
  <rect x="19" y="21.8" width="3.6" height="3.2" rx="0.5" fill="#7A7A84"/>
</svg>"""

_ICON_TEMPLATES = {
    'chevron-right': (
        '<svg viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M6 3.75L10.25 8L6 12.25" stroke="{c}" stroke-width="1.45" '
        'stroke-linecap="round" stroke-linejoin="round"/></svg>'
    ),
    'chevron-down': (
        '<svg viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M3.75 6L8 10.25L12.25 6" stroke="{c}" stroke-width="1.45" '
        'stroke-linecap="round" stroke-linejoin="round"/></svg>'
    ),
    'undo': (
        '<svg viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M5.25 4.25L2.5 7L5.25 9.75" stroke="{c}" stroke-width="1.45" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M2.75 7H9.5C11.57 7 13.25 8.57 13.25 10.5C13.25 12.43 11.57 14 9.5 14H7.5" '
        'stroke="{c}" stroke-width="1.45" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    ),
    'redo': (
        '<svg viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M10.75 4.25L13.5 7L10.75 9.75" stroke="{c}" stroke-width="1.45" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M13.25 7H6.5C4.43 7 2.75 8.57 2.75 10.5C2.75 12.43 4.43 14 6.5 14H8.5" '
        'stroke="{c}" stroke-width="1.45" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    ),
    'panel-right': (
        '<svg viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<rect x="2.25" y="2.75" width="11.5" height="10.5" rx="1.5" stroke="{c}" stroke-width="1.4"/>'
        '<line x1="9.75" y1="2.75" x2="9.75" y2="13.25" stroke="{c}" stroke-width="1.4"/></svg>'
    ),
    'export': (
        '<svg viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M8 10.25V2.75" stroke="{c}" stroke-width="1.45" stroke-linecap="round"/>'
        '<path d="M5.25 5.25L8 2.5L10.75 5.25" stroke="{c}" stroke-width="1.45" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M2.75 10.5V12.25C2.75 12.8 3.2 13.25 3.75 13.25H12.25C12.8 13.25 13.25 12.8 13.25 12.25V10.5" '
        'stroke="{c}" stroke-width="1.45" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    ),
    'wand': (
        '<svg viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M2.75 13.25L10.5 5.5" stroke="{c}" stroke-width="1.45" stroke-linecap="round"/>'
        '<path d="M10.75 2.25V4.25M9.75 3.25H11.75" stroke="{c}" stroke-width="1.35" stroke-linecap="round"/>'
        '<path d="M13 6.25V7.75M12.25 7H13.75" stroke="{c}" stroke-width="1.3" stroke-linecap="round"/>'
        '<path d="M6.25 2.75V4.05M5.6 3.4H6.9" stroke="{c}" stroke-width="1.25" stroke-linecap="round"/></svg>'
    ),
    'eyedropper': (
        '<svg viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M12.85 3.15C13.45 3.75 13.45 4.72 12.85 5.32L11.2 6.97L9.03 4.8L10.68 3.15C11.28 2.55 12.25 2.55 12.85 3.15Z" '
        'stroke="{c}" stroke-width="1.4" stroke-linejoin="round"/>'
        '<path d="M8.5 4.25L11.75 7.5" stroke="{c}" stroke-width="1.4" stroke-linecap="round"/>'
        '<path d="M9.75 6.25L4.4 11.6L2.75 13.25L4.4 11.6L3.4 10.6L8.75 5.25" '
        'stroke="{c}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    ),
    'play': (
        '<svg viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M4.25 3.25L12.75 8L4.25 12.75V3.25Z" fill="{c}"/></svg>'
    ),
    'pause': (
        '<svg viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<rect x="4" y="3.25" width="2.6" height="9.5" rx="0.5" fill="{c}"/>'
        '<rect x="9.4" y="3.25" width="2.6" height="9.5" rx="0.5" fill="{c}"/></svg>'
    ),
    'folder': (
        '<svg viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M2.25 4.25C2.25 3.7 2.7 3.25 3.25 3.25H6.15L7.45 4.75H12.75C13.3 4.75 13.75 5.2 13.75 5.75V11.75'
        'C13.75 12.3 13.3 12.75 12.75 12.75H3.25C2.7 12.75 2.25 12.3 2.25 11.75V4.25Z" '
        'stroke="{c}" stroke-width="1.4" stroke-linejoin="round"/></svg>'
    ),
    'upload': (
        '<svg viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M8 10.25V3" stroke="{c}" stroke-width="1.4" stroke-linecap="round"/>'
        '<path d="M5.5 5.5L8 3L10.5 5.5" stroke="{c}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M3 10.5V12C3 12.55 3.45 13 4 13H12C12.55 13 13 12.55 13 12V10.5" '
        'stroke="{c}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    ),
    'more': (
        '<svg viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<circle cx="3.75" cy="8" r="1.15" fill="{c}"/>'
        '<circle cx="8" cy="8" r="1.15" fill="{c}"/>'
        '<circle cx="12.25" cy="8" r="1.15" fill="{c}"/></svg>'
    ),
    'close': (
        '<svg viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M4.25 4.25L11.75 11.75M11.75 4.25L4.25 11.75" stroke="{c}" stroke-width="1.45" '
        'stroke-linecap="round"/></svg>'
    ),
}


@lru_cache(maxsize=1)
def ui_font_family() -> str:
    families = set(QFontDatabase.families())
    for candidate in ('Inter', 'Segoe UI Variable Text', 'Segoe UI'):
        if candidate in families:
            return candidate
    return QApplication.font().family() if QApplication.instance() else 'Segoe UI'


@lru_cache(maxsize=1)
def mono_font_family() -> str:
    families = set(QFontDatabase.families())
    for candidate in ('JetBrains Mono', 'Cascadia Mono', 'Consolas'):
        if candidate in families:
            return candidate
    return 'Consolas'


def ui_font(px: int | float = 12, weight: QFont.Weight = QFont.Normal) -> QFont:
    font = QFont(ui_font_family())
    font.setPixelSize(max(1, int(round(px))))
    font.setWeight(weight)
    return font


def mono_font(px: int | float = 11, weight: QFont.Weight = QFont.Normal) -> QFont:
    font = QFont(mono_font_family())
    font.setPixelSize(max(1, int(round(px))))
    font.setWeight(weight)
    font.setStyleHint(QFont.Monospace)
    return font


def render_svg_pixmap(svg_text: str, size: int, dpr: float = 2.0) -> QPixmap:
    pixel_size = max(1, int(round(size * dpr)))
    pixmap = QPixmap(pixel_size, pixel_size)
    pixmap.fill(Qt.transparent)
    renderer = QSvgRenderer(QByteArray(svg_text.encode('utf-8')))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    renderer.render(painter, QRectF(0, 0, pixel_size, pixel_size))
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def logo_pixmap(size: int = 20, with_tile: bool = False, dpr: float = 2.0) -> QPixmap:
    if not with_tile:
        return render_svg_pixmap(LOGO_SVG, size, dpr=dpr)
    pixel_size = max(1, int(round(size * dpr)))
    pixmap = QPixmap(pixel_size, pixel_size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    radius = max(3.0, pixel_size * 0.21)
    rect = QRectF(dpr * 0.5, dpr * 0.5, pixel_size - dpr, pixel_size - dpr)
    painter.setBrush(QColor(BG_TILE))
    painter.setPen(QColor('#26262C'))
    painter.drawRoundedRect(rect, radius, radius)
    pad = pixel_size * 0.19
    renderer = QSvgRenderer(QByteArray(LOGO_SVG.encode('utf-8')))
    renderer.render(painter, QRectF(pad, pad, pixel_size - 2 * pad, pixel_size - 2 * pad))
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


@lru_cache(maxsize=1)
def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 64):
        icon.addPixmap(logo_pixmap(size, with_tile=True, dpr=2.0))
    return icon


def svg_icon(
    name: str,
    color: str = INK_SECONDARY,
    size: int = 16,
    disabled_color: str = INK_DISABLED,
    active_color: str | None = None,
) -> QIcon:
    template = _ICON_TEMPLATES[name]
    icon = QIcon()
    icon.addPixmap(render_svg_pixmap(template.format(c=color), size), QIcon.Normal, QIcon.Off)
    if disabled_color:
        icon.addPixmap(render_svg_pixmap(template.format(c=disabled_color), size), QIcon.Disabled, QIcon.Off)
    if active_color:
        icon.addPixmap(render_svg_pixmap(template.format(c=active_color), size), QIcon.Active, QIcon.Off)
        icon.addPixmap(render_svg_pixmap(template.format(c=active_color), size), QIcon.Normal, QIcon.On)
    return icon


def enable_dark_titlebar(widget) -> None:
    """Apply dark immersive titlebar and #0A0A0B caption tint on Windows 10/11."""
    if sys.platform != 'win32':
        return
    try:
        import ctypes
        hwnd = int(widget.winId())
        if not hwnd:
            return
        dwmapi = ctypes.windll.dwmapi
        dark = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11 / Win10 1903)
            dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(dark), ctypes.sizeof(dark))
        # COLORREF is 0x00BBGGRR: #0A0A0B -> 0x000B0A0A, #202024 -> 0x00242020, #F4F4F5 -> 0x00F5F4F4
        caption_color = ctypes.c_int(0x000B0A0A)
        border_color = ctypes.c_int(0x00242020)
        text_color = ctypes.c_int(0x00F5F4F4)
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption_color), ctypes.sizeof(caption_color))
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border_color), ctypes.sizeof(border_color))
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text_color), ctypes.sizeof(text_color))
    except Exception:
        pass


def build_stylesheet() -> str:
    mono = mono_font_family()
    return f"""
    QWidget {{
        background-color: {BG_PANEL};
        color: {INK_PRIMARY};
        selection-background-color: {ACCENT};
        selection-color: {BG_CHROME};
    }}
    QMainWindow {{
        background-color: {BG_CHROME};
    }}
    QDialog, QMessageBox {{
        background-color: {BG_PANEL};
        color: {INK_PRIMARY};
    }}
    QLabel {{
        background: transparent;
    }}
    QToolTip {{
        background-color: #151519;
        color: {INK_PRIMARY};
        border: 1px solid {BORDER_FIELD};
        padding: 4px 8px;
        font-size: 11px;
    }}
    QSplitter::handle {{
        background-color: {BORDER_HAIRLINE};
    }}
    QScrollArea {{
        border: none;
        background-color: {BG_PANEL};
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 5px;
        margin: 2px 1px 2px 0px;
    }}
    QScrollBar::handle:vertical {{
        background: {TRACK_UNFILLED};
        min-height: 24px;
        border-radius: 2px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: #36363F;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
        height: 0px;
    }}
    QScrollBar:horizontal {{
        height: 0px;
        background: transparent;
    }}

    /* Chrome bars */
    #TopBar {{
        background-color: {BG_CHROME};
        border-bottom: 1px solid {BORDER_HAIRLINE};
    }}
    #TransportBar {{
        background-color: {BG_CHROME};
        border-top: 1px solid {BORDER_HAIRLINE};
    }}
    #ConversionBar {{
        background-color: {BG_FOOTER};
        border-top: 1px solid {BORDER_HAIRLINE};
    }}
    #RightPanel {{
        background-color: {BG_PANEL};
    }}
    #PanelFooter {{
        background-color: {BG_FOOTER};
        border-top: 1px solid {BORDER_HAIRLINE};
    }}

    /* Unboxed Swiss buttons */
    QPushButton, QToolButton {{
        background: transparent;
        border: none;
        color: {INK_SECONDARY};
        padding: 3px 6px;
        border-radius: 3px;
    }}
    QPushButton:hover, QToolButton:hover {{
        color: {INK_PRIMARY};
        background-color: {BG_HOVER};
    }}
    QPushButton:pressed, QToolButton:pressed {{
        background-color: {BG_ACTIVE_ROW};
    }}
    QPushButton:disabled, QToolButton:disabled {{
        color: {INK_DISABLED};
        background: transparent;
    }}
    QPushButton[accent="true"], QToolButton[accent="true"] {{
        color: {ACCENT};
    }}
    QPushButton[accent="true"]:hover, QToolButton[accent="true"]:hover {{
        color: {ACCENT_LIGHT};
        background-color: {BG_HOVER};
    }}
    QPushButton[accent="true"]:disabled, QToolButton[accent="true"]:disabled {{
        color: {INK_DISABLED};
    }}
    QPushButton[primary="true"] {{
        background-color: {BG_BUTTON};
        border: 1px solid {BORDER_BUTTON};
        color: {INK_PRIMARY};
        padding: 6px 14px;
        border-radius: 6px;
        font-weight: 500;
    }}
    QPushButton[primary="true"]:hover {{
        background-color: {BG_ACTIVE_ROW};
        border-color: #3A3A46;
    }}
    QPushButton[primary="true"]:pressed {{
        background-color: #202026;
    }}
    QPushButton[muted="true"], QToolButton[muted="true"] {{
        color: {INK_MUTED};
    }}
    QPushButton[muted="true"]:hover, QToolButton[muted="true"]:hover {{
        color: {INK_PRIMARY};
    }}
    QToolButton::menu-indicator {{
        image: none;
        width: 0px;
    }}
    #ExportButton {{
        color: {INK_PRIMARY};
        font-weight: 600;
        padding: 4px 8px;
    }}
    #ExportButton:hover {{
        background-color: {BG_HOVER};
        color: #FFFFFF;
    }}
    #ExportButton:disabled {{
        color: {INK_DISABLED};
        background: transparent;
    }}
    #SessionButton {{
        color: {INK_PRIMARY};
        font-weight: 600;
        padding: 3px 4px;
        text-align: left;
    }}
    #SessionButton:hover {{
        background-color: {BG_HOVER};
    }}
    #DialogActionButton {{
        background-color: {BG_BUTTON};
        border: 1px solid {BORDER_BUTTON};
        color: {INK_PRIMARY};
        padding: 5px 14px;
        border-radius: 4px;
    }}
    #DialogActionButton:hover {{
        background-color: {BG_ACTIVE_ROW};
        border-color: {ACCENT};
    }}

    /* Underlined Swiss fields */
    QLineEdit, QSpinBox, QDoubleSpinBox {{
        background: transparent;
        border: none;
        border-bottom: 1px solid {BORDER_FIELD};
        border-radius: 0px;
        color: {INK_PRIMARY};
        padding: 2px 1px 3px 1px;
        font-family: "{mono}", "Consolas", monospace;
        font-size: 11px;
    }}
    QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
        border-bottom: 1px solid {ACCENT};
    }}
    QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
        color: {INK_DISABLED};
        border-bottom-color: {BORDER_HAIRLINE};
    }}
    QLineEdit[inlineValue="true"], QSpinBox[inlineValue="true"], QDoubleSpinBox[inlineValue="true"] {{
        border-bottom: 1px solid transparent;
        padding: 1px 0px;
    }}
    QLineEdit[inlineValue="true"]:hover, QSpinBox[inlineValue="true"]:hover, QDoubleSpinBox[inlineValue="true"]:hover {{
        border-bottom: 1px solid {BORDER_FIELD};
    }}
    QLineEdit[inlineValue="true"]:focus, QSpinBox[inlineValue="true"]:focus, QDoubleSpinBox[inlineValue="true"]:focus {{
        border-bottom: 1px solid {ACCENT};
    }}

    QSpinBox::up-button, QDoubleSpinBox::up-button {{
        subcontrol-origin: border;
        width: 0px;
    }}
    QSpinBox::down-button, QDoubleSpinBox::down-button {{
        subcontrol-origin: border;
        width: 0px;
    }}

    QComboBox {{
        background: transparent;
        border: none;
        border-bottom: 1px solid {BORDER_FIELD};
        border-radius: 0px;
        color: {INK_PRIMARY};
        padding: 2px 14px 3px 1px;
        font-family: "{mono}", "Consolas", monospace;
        font-size: 11px;
    }}
    QComboBox:hover {{
        border-bottom-color: #3A3A44;
    }}
    QComboBox:focus {{
        border-bottom-color: {ACCENT};
    }}
    QComboBox:disabled {{
        color: {INK_DISABLED};
        border-bottom-color: {BORDER_HAIRLINE};
    }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: center right;
        width: 14px;
        border: none;
        background: transparent;
    }}
    QComboBox::down-arrow {{
        image: none;
        width: 0px;
        height: 0px;
    }}
    QComboBox[borderless="true"] {{
        border-bottom: none;
        padding: 1px 14px 1px 2px;
        color: {INK_SECONDARY};
    }}
    QComboBox[borderless="true"]:hover {{
        color: {INK_PRIMARY};
    }}
    QComboBox QAbstractItemView {{
        background-color: #141418;
        color: {INK_PRIMARY};
        border: 1px solid {BORDER_HAIRLINE};
        outline: none;
        padding: 3px 0px;
        selection-background-color: {BG_ACTIVE_ROW};
        selection-color: {INK_PRIMARY};
    }}

    /* Minimal Swiss Checkbox */
    QCheckBox {{
        spacing: 7px;
        color: {INK_SECONDARY};
        background: transparent;
        font-size: 11.5px;
    }}
    QCheckBox:hover {{
        color: {INK_PRIMARY};
    }}
    QCheckBox:disabled {{
        color: {INK_DISABLED};
    }}

    /* Menus */
    QMenu {{
        background-color: #131317;
        color: {INK_PRIMARY};
        border: 1px solid {BORDER_HAIRLINE};
        padding: 4px 0px;
    }}
    QMenu::item {{
        padding: 5px 24px 5px 14px;
        background: transparent;
    }}
    QMenu::item:selected {{
        background-color: {BG_ACTIVE_ROW};
        color: {INK_PRIMARY};
    }}
    QMenu::item:disabled {{
        color: {INK_DISABLED};
    }}
    QMenu::separator {{
        height: 1px;
        background: {BORDER_HAIRLINE};
        margin: 4px 8px;
    }}

    /* Slim Swiss ProgressBar */
    QProgressBar {{
        background-color: {TRACK_UNFILLED};
        border: none;
        border-radius: 2px;
        text-align: center;
        color: {INK_PRIMARY};
        font-family: "{mono}", "Consolas", monospace;
        font-size: 11px;
        min-height: 16px;
        max-height: 16px;
    }}
    QProgressBar::chunk {{
        background-color: #6B5C9C;
        border-radius: 2px;
    }}

    /* Dialog button box */
    QDialogButtonBox QPushButton {{
        background-color: {BG_BUTTON};
        border: 1px solid {BORDER_BUTTON};
        color: {INK_PRIMARY};
        padding: 5px 14px;
        border-radius: 4px;
        min-width: 64px;
    }}
    QDialogButtonBox QPushButton:hover {{
        background-color: {BG_ACTIVE_ROW};
        border-color: {ACCENT};
    }}

    /* Tab bar inside Advanced dialog */
    QTabWidget::pane {{
        border: none;
        border-top: 1px solid {BORDER_HAIRLINE};
        background-color: {BG_PANEL};
    }}
    QTabBar::tab {{
        background: transparent;
        color: {INK_MUTED};
        padding: 8px 14px;
        border: none;
        border-bottom: 2px solid transparent;
        font-weight: 500;
    }}
    QTabBar::tab:selected {{
        color: {INK_PRIMARY};
        border-bottom: 2px solid {ACCENT};
    }}
    QTabBar::tab:hover:!selected {{
        color: {INK_SECONDARY};
    }}
    """


class _SwissProxyStyle(QProxyStyle):
    """Crisp vector downward chevrons and minimalist checkmarks on Fusion."""

    def drawPrimitive(self, element, option, painter, widget=None):
        if element == QStyle.PE_IndicatorArrowDown:
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            enabled = bool(option.state & QStyle.State_Enabled)
            color = QColor(INK_MUTED if enabled else INK_DISABLED)
            cx = option.rect.center().x()
            cy = option.rect.center().y()
            painter.setPen(QPen(color, 1.35, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawLine(QPointF(cx - 3.0, cy - 1.3), QPointF(cx, cy + 1.8))
            painter.drawLine(QPointF(cx, cy + 1.8), QPointF(cx + 3.0, cy - 1.3))
            painter.restore()
            return
        if element == QStyle.PE_IndicatorCheckBox:
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            enabled = bool(option.state & QStyle.State_Enabled)
            checked = bool(option.state & QStyle.State_On)
            hovered = bool(option.state & QStyle.State_MouseOver)
            size = 13.0
            rx = option.rect.center().x() - size / 2.0
            ry = option.rect.center().y() - size / 2.0
            box = QRectF(rx, ry, size, size)
            if checked:
                fill = QColor(ACCENT if enabled else INK_DISABLED)
                painter.setPen(Qt.NoPen)
                painter.setBrush(fill)
                painter.drawRoundedRect(box, 2.5, 2.5)
                painter.setPen(QPen(QColor(BG_CHROME), 1.65, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                painter.drawLine(QPointF(rx + 3.2, ry + 6.7), QPointF(rx + 5.6, ry + 9.2))
                painter.drawLine(QPointF(rx + 5.6, ry + 9.2), QPointF(rx + 9.9, ry + 4.0))
            else:
                border = QColor(ACCENT if (enabled and hovered) else ('#3A3A44' if enabled else BORDER_HAIRLINE))
                painter.setPen(QPen(border, 1.0))
                painter.setBrush(QColor(BG_PANEL if enabled else BG_FOOTER))
                painter.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 2.5, 2.5)
            painter.restore()
            return
        super().drawPrimitive(element, option, painter, widget)


def apply_app_theme(app: QApplication) -> None:
    """Apply the Obsidian Swiss + Iris-Slate theme to a QApplication."""
    base = QStyleFactory.create('Fusion') if 'Fusion' in QStyleFactory.keys() else None
    app.setStyle(_SwissProxyStyle(base))
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(BG_PANEL))
    palette.setColor(QPalette.WindowText, QColor(INK_PRIMARY))
    palette.setColor(QPalette.Base, QColor(BG_CHROME))
    palette.setColor(QPalette.AlternateBase, QColor(BG_FOOTER))
    palette.setColor(QPalette.ToolTipBase, QColor('#151519'))
    palette.setColor(QPalette.ToolTipText, QColor(INK_PRIMARY))
    palette.setColor(QPalette.Text, QColor(INK_PRIMARY))
    palette.setColor(QPalette.Button, QColor(BG_BUTTON))
    palette.setColor(QPalette.ButtonText, QColor(INK_PRIMARY))
    palette.setColor(QPalette.BrightText, QColor('#FFFFFF'))
    palette.setColor(QPalette.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.HighlightedText, QColor(BG_CHROME))
    palette.setColor(QPalette.Link, QColor(ACCENT))
    palette.setColor(QPalette.Disabled, QPalette.WindowText, QColor(INK_DISABLED))
    palette.setColor(QPalette.Disabled, QPalette.Text, QColor(INK_DISABLED))
    palette.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(INK_DISABLED))
    app.setPalette(palette)
    app.setFont(ui_font(12))
    app.setWindowIcon(app_icon())
    app.setStyleSheet(build_stylesheet())
