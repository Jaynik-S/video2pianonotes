"""Custom Obsidian Swiss widgets: needle sliders, range scrubber, accordions, color rows."""

from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy,
    QSlider, QToolButton, QVBoxLayout, QWidget,
)

from .theme import (
    ACCENT, ACCENT_LIGHT, BG_ACTIVE_ROW, BG_BUTTON, BG_CANVAS, BG_HOVER,
    BG_PANEL, BG_TILE, BORDER_BUTTON, BORDER_FIELD, BORDER_HAIRLINE,
    INK_DISABLED, INK_MUTED, INK_PRIMARY, INK_SECONDARY, TAGLINE,
    TRACK_UNFILLED, logo_pixmap, mono_font, svg_icon, ui_font,
)


class NeedleSlider(QWidget):
    """Swiss hairline slider: 1.5px track, #A393D1 fill, 2x12px #F4F4F5 needle thumb."""

    valueChanged = Signal(float)
    editingFinished = Signal()

    def __init__(
        self,
        minimum: float = 0.0,
        maximum: float = 100.0,
        value: float = 0.0,
        log_scale: bool = False,
        power: float = 1.0,
        parent=None,
    ):
        super().__init__(parent)
        self._min = float(minimum)
        self._max = float(maximum)
        self._value = float(value)
        self._log_scale = bool(log_scale)
        self._power = float(power)
        self._dragging = False
        self._hovered = False
        self.setFixedHeight(18)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def value(self) -> float:
        return self._value

    def setValue(self, value: float) -> None:
        clamped = float(value)
        if clamped != self._value:
            self._value = clamped
            self.update()

    def _to_fraction(self, value: float) -> float:
        v = max(self._min, min(self._max, float(value)))
        if self._max <= self._min:
            return 0.0
        if self._log_scale and self._min > 0:
            lo, hi = math.log(self._min), math.log(self._max)
            return max(0.0, min(1.0, (math.log(max(v, self._min)) - lo) / (hi - lo)))
        linear = (v - self._min) / (self._max - self._min)
        return max(0.0, min(1.0, linear ** self._power))

    def _from_fraction(self, fraction: float) -> float:
        f = max(0.0, min(1.0, float(fraction)))
        if self._log_scale and self._min > 0:
            lo, hi = math.log(self._min), math.log(self._max)
            return math.exp(lo + f * (hi - lo))
        linear = f ** (1.0 / self._power) if self._power != 1.0 else f
        return self._min + linear * (self._max - self._min)

    def _pos_to_value(self, x: float) -> float:
        margin = 4.0
        span = max(1.0, self.width() - 2.0 * margin)
        frac = max(0.0, min(1.0, (x - margin) / span))
        return self._from_fraction(frac)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._dragging = True
            self._set_interactive(self._pos_to_value(event.position().x()))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging and self.isEnabled():
            self._set_interactive(self._pos_to_value(event.position().x()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._dragging and event.button() == Qt.LeftButton:
            self._dragging = False
            self.update()
            self.editingFinished.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _set_interactive(self, value: float) -> None:
        self._value = value
        self.update()
        self.valueChanged.emit(value)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        margin = 4.0
        y = self.height() / 2.0
        left = margin
        right = max(left + 1.0, self.width() - margin)
        frac = self._to_fraction(self._value)
        thumb_x = left + (right - left) * frac
        enabled = self.isEnabled()

        # Unfilled 1.5px hairline track
        painter.setPen(QPen(QColor(TRACK_UNFILLED), 1.5, Qt.SolidLine, Qt.FlatCap))
        painter.drawLine(QPointF(left, y), QPointF(right, y))

        # Active fill
        fill_color = QColor(ACCENT if enabled else INK_DISABLED)
        if thumb_x > left:
            painter.setPen(QPen(fill_color, 1.5, Qt.SolidLine, Qt.FlatCap))
            painter.drawLine(QPointF(left, y), QPointF(thumb_x, y))

        # Sharp 2x12px vertical needle thumb
        needle_color = QColor('#FFFFFF' if (enabled and (self._hovered or self._dragging))
                              else (INK_PRIMARY if enabled else INK_DISABLED))
        painter.setPen(Qt.NoPen)
        painter.setBrush(needle_color)
        painter.drawRect(QRectF(thumb_x - 1.0, y - 6.0, 2.0, 12.0))


class RangeSlider(QSlider):
    """Swiss timeline range scrubber: 1.5px track, #A393D1 In/Out bar + ticks, 2x14px #FFF playhead."""

    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.range_start, self.range_end = 0, 0
        self._dragging = False
        self.setFixedHeight(20)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName('Video timeline')

    def _value_for_x(self, x: float) -> int:
        margin = 5.0
        span = max(1.0, self.width() - 2.0 * margin)
        frac = max(0.0, min(1.0, (x - margin) / span))
        return int(round(self.minimum() + frac * (self.maximum() - self.minimum())))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.isEnabled() and self.maximum() > self.minimum():
            self._dragging = True
            self.sliderPressed.emit()
            self.setValue(self._value_for_x(event.position().x()))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging and self.isEnabled():
            self.setValue(self._value_for_x(event.position().x()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._dragging and event.button() == Qt.LeftButton:
            self._dragging = False
            self.sliderReleased.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        margin = 5.0
        y = self.height() / 2.0
        left = margin
        right = max(left + 1.0, self.width() - margin)
        span = right - left

        # Base 1.5px hairline track
        painter.setPen(QPen(QColor(TRACK_UNFILLED), 1.5, Qt.SolidLine, Qt.FlatCap))
        painter.drawLine(QPointF(left, y), QPointF(right, y))

        maximum = self.maximum()
        minimum = self.minimum()
        if maximum <= minimum or not self.isEnabled():
            return

        total = float(maximum - minimum)
        x_of = lambda val: left + span * max(0.0, min(1.0, (val - minimum) / total))

        # In/Out active range bar + 1.5px vertical ticks
        x_start = x_of(self.range_start)
        x_end = x_of(self.range_end)
        if x_end < x_start:
            x_start, x_end = x_end, x_start
        painter.setPen(QPen(QColor(ACCENT), 1.5, Qt.SolidLine, Qt.FlatCap))
        painter.drawLine(QPointF(x_start, y), QPointF(x_end, y))

        painter.setPen(QPen(QColor(ACCENT_LIGHT), 1.5, Qt.SolidLine, Qt.FlatCap))
        for tick_x in (x_start, x_end):
            painter.drawLine(QPointF(tick_x, y - 4.5), QPointF(tick_x, y + 4.5))

        # 2x14px #FFFFFF vertical playhead needle
        play_x = x_of(self.value())
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor('#FFFFFF'))
        painter.drawRect(QRectF(play_x - 1.0, y - 7.0, 2.0, 14.0))


class AccordionSection(QWidget):
    """Collapsible hairline accordion section for the Obsidian Swiss inspector."""

    toggled = Signal(bool)

    def __init__(self, title: str, expanded: bool = True, top_hairline: bool = True, parent=None):
        super().__init__(parent)
        self._expanded = bool(expanded)
        self._top_hairline = top_hairline

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        if top_hairline:
            rule = QWidget(self)
            rule.setFixedHeight(1)
            rule.setStyleSheet(f'background-color: {BORDER_HAIRLINE};')
            outer.addWidget(rule)

        self.header = QWidget(self)
        self.header.setFixedHeight(36)
        self.header.setCursor(Qt.PointingHandCursor)
        self.header.setStyleSheet('background: transparent;')
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(14, 0, 12, 0)
        header_layout.setSpacing(6)

        self.chevron = QLabel(self.header)
        self.chevron.setFixedSize(12, 12)
        self.chevron.setAlignment(Qt.AlignCenter)
        header_layout.addWidget(self.chevron)

        self.title_label = QLabel(title.upper(), self.header)
        title_font = ui_font(10, QFont.DemiBold)
        title_font.setLetterSpacing(QFont.AbsoluteSpacing, 1.1)
        self.title_label.setFont(title_font)
        header_layout.addWidget(self.title_label)
        header_layout.addStretch(1)

        self.summary_label = QLabel('', self.header)
        self.summary_label.setFont(mono_font(11))
        self.summary_label.setStyleSheet(f'color: {INK_MUTED};')
        header_layout.addWidget(self.summary_label)

        self._header_layout = header_layout
        self.header.mousePressEvent = self._on_header_press
        outer.addWidget(self.header)

        self.body = QWidget(self)
        self.body.setStyleSheet('background: transparent;')
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(14, 2, 14, 14)
        self.body_layout.setSpacing(10)
        outer.addWidget(self.body)

        self._sync_header_style()
        self.body.setVisible(self._expanded)

    def add_header_action(self, widget: QWidget) -> None:
        self._header_layout.addWidget(widget)

    def set_summary(self, text: str, accent: bool = False) -> None:
        self.summary_label.setText(text)
        color = ACCENT if accent else INK_MUTED
        self.summary_label.setStyleSheet(f'color: {color};')

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        expanded = bool(expanded)
        if self._expanded == expanded:
            return
        self._expanded = expanded
        self.body.setVisible(expanded)
        self._sync_header_style()
        self.toggled.emit(expanded)

    def _on_header_press(self, event):
        if event.button() == Qt.LeftButton:
            self.set_expanded(not self._expanded)
            event.accept()

    def _sync_header_style(self) -> None:
        color = INK_PRIMARY if self._expanded else INK_MUTED
        self.title_label.setStyleSheet(f'color: {color};')
        icon_name = 'chevron-down' if self._expanded else 'chevron-right'
        pix = svg_icon(icon_name, INK_SECONDARY if self._expanded else INK_MUTED, 11).pixmap(11, 11)
        self.chevron.setPixmap(pix)


class UnderlineModeToggle(QWidget):
    """Borderless Adaptive / Legacy mode switcher with 1.5px #A393D1 active underline."""

    modeChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mode = 'adaptive'
        self._rects: dict[str, QRectF] = {}
        self._hovered: str | None = None
        self.setFixedHeight(26)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        if mode in ('adaptive', 'legacy') and mode != self._mode:
            self._mode = mode
            self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        hovered = None
        for key, rect in self._rects.items():
            if rect.contains(pos):
                hovered = key
                break
        if hovered != self._hovered:
            self._hovered = hovered
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self._hovered is not None:
            self._hovered = None
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.isEnabled():
            pos = event.position()
            for key, rect in self._rects.items():
                if rect.contains(pos):
                    if key != self._mode:
                        self._mode = key
                        self.update()
                        self.modeChanged.emit(key)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        enabled = self.isEnabled()
        self._rects.clear()
        x = 0.0
        for key, label in (('adaptive', 'Adaptive'), ('legacy', 'Legacy')):
            active = (key == self._mode)
            font = ui_font(12, QFont.DemiBold if active else QFont.Normal)
            painter.setFont(font)
            fm = painter.fontMetrics()
            w = fm.horizontalAdvance(label)
            rect = QRectF(x, 0, w + 2, self.height())
            self._rects[key] = rect
            if not enabled:
                color = INK_DISABLED
            elif active:
                color = INK_PRIMARY
            elif self._hovered == key:
                color = INK_SECONDARY
            else:
                color = INK_MUTED
            painter.setPen(QColor(color))
            painter.drawText(rect.adjusted(0, 0, 0, -4), Qt.AlignLeft | Qt.AlignVCenter, label)
            if active:
                painter.setPen(QPen(QColor(ACCENT if enabled else INK_DISABLED), 1.5, Qt.SolidLine, Qt.FlatCap))
                painter.drawLine(QPointF(x, self.height() - 2.0), QPointF(x + w, self.height() - 2.0))
            x += w + 18.0


class SwissComboBox(QComboBox):
    """QComboBox that paints a crisp vector downward chevron at any DPI."""

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = QColor(INK_MUTED if self.isEnabled() else INK_DISABLED)
        painter.setPen(QPen(color, 1.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        cx = self.width() - 7.0
        cy = self.height() / 2.0
        painter.drawLine(QPointF(cx - 2.8, cy - 1.2), QPointF(cx, cy + 1.6))
        painter.drawLine(QPointF(cx, cy + 1.6), QPointF(cx + 2.8, cy - 1.2))


class _SwatchDot(QWidget):
    """Crisp 10x10px (2px radius) square color swatch."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._color = QColor(TRACK_UNFILLED)
        self._disabled_slot = False
        self.setFixedSize(10, 10)

    def set_color(self, rgb, disabled_slot: bool) -> None:
        self._disabled_slot = disabled_slot
        self._color = QColor(TRACK_UNFILLED) if disabled_slot else QColor(*rgb)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._color)
        painter.drawRoundedRect(QRectF(0, 0, 10, 10), 2.0, 2.0)


class ColorMapRow(QWidget):
    """Unboxed channel row: 2px #A393D1 selected bar, #1A1A1E surface, 10px swatch, #HEX, inline Ch combo."""

    selected = Signal(int)
    channelChanged = Signal(int, int)

    def __init__(self, index: int, parent=None):
        super().__init__(parent)
        self.index = index
        self._selected = False
        self._hovered = False
        self._disabled_slot = False
        self.setFixedHeight(28)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 0, 14, 0)
        layout.setSpacing(8)

        self.swatch = _SwatchDot(self)
        layout.addWidget(self.swatch)

        self.hex_label = QLabel(f'Color {index + 1}', self)
        self.hex_label.setFont(mono_font(11))
        layout.addWidget(self.hex_label)
        layout.addStretch(1)

        self.channel_combo = SwissComboBox(self)
        self.channel_combo.setProperty('borderless', True)
        self.channel_combo.setFont(mono_font(11))
        self.channel_combo.setFixedWidth(56)
        for ch in range(1, 17):
            self.channel_combo.addItem(f'Ch {ch}', ch - 1)
        self.channel_combo.currentIndexChanged.connect(self._on_channel_changed)
        layout.addWidget(self.channel_combo)

        self.disabled_label = QLabel('Disabled', self)
        self.disabled_label.setFont(ui_font(11))
        self.disabled_label.setStyleSheet(f'color: {INK_DISABLED};')
        self.disabled_label.hide()
        layout.addWidget(self.disabled_label)

    def update_row(self, rgb, channel_zero_based: int, is_selected: bool) -> None:
        self._selected = bool(is_selected)
        self._disabled_slot = (list(rgb) == [0, 0, 0])
        self.swatch.set_color(rgb, self._disabled_slot)
        if self._disabled_slot:
            self.hex_label.setText(f'Color {self.index + 1}')
            self.hex_label.setStyleSheet(f'color: {INK_DISABLED};')
            self.channel_combo.hide()
            self.disabled_label.show()
        else:
            self.hex_label.setText(f'#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}')
            self.hex_label.setStyleSheet(f'color: {INK_PRIMARY if is_selected else INK_SECONDARY};')
            self.disabled_label.hide()
            self.channel_combo.show()
            self.channel_combo.blockSignals(True)
            idx = max(0, min(15, int(channel_zero_based)))
            self.channel_combo.setCurrentIndex(idx)
            self.channel_combo.blockSignals(False)
        self.setToolTip(f'Color {self.index + 1} · RGB ({rgb[0]}, {rgb[1]}, {rgb[2]})')
        self.update()

    def _on_channel_changed(self, combo_idx: int) -> None:
        if combo_idx >= 0:
            self.selected.emit(self.index)
            self.channelChanged.emit(self.index, int(self.channel_combo.itemData(combo_idx)))

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.selected.emit(self.index)
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        if self._selected:
            painter.fillRect(self.rect(), QColor(BG_ACTIVE_ROW))
            painter.fillRect(QRectF(0, 2, 2.0, self.height() - 4), QColor(ACCENT))
        elif self._hovered:
            painter.fillRect(self.rect(), QColor(BG_HOVER))


class PathLineEdit(QLineEdit):
    """Displays clean filename when unfocused while retaining full path in text()."""

    def __init__(self, text: str = '', parent=None):
        super().__init__(text, parent)
        self.setFont(mono_font(11.5))

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setToolTip(text or 'MIDI output file path')
        self.update()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, event):
        if self.hasFocus() or not self.text().strip():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        raw = self.text().strip()
        display = Path(raw).name or raw
        painter.setFont(self.font())
        color = QColor(INK_PRIMARY if self.isEnabled() else INK_DISABLED)
        painter.setPen(color)
        fm = painter.fontMetrics()
        rect = self.contentsRect().adjusted(2, 0, -2, -2)
        elided = fm.elidedText(display, Qt.ElideMiddle, max(10, rect.width()))
        painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, elided)
        painter.setPen(QPen(QColor(BORDER_FIELD if self.isEnabled() else BORDER_HAIRLINE), 1))
        painter.drawLine(0, self.height() - 1, self.width(), self.height() - 1)


class EmptyStateOverlay(QWidget):
    """Empty/start canvas state matching 02-empty-state.png with Play-to-Keys branding."""

    openVideoRequested = Signal()
    loadCalibrationRequested = Signal()
    shortcutsRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._drag_active = False
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f'background-color: {BG_CANVAS};')

        root = QVBoxLayout(self)
        root.setContentsMargins(32, 32, 32, 22)
        root.setSpacing(0)

        root.addStretch(5)

        # Centered hero stack
        hero = QVBoxLayout()
        hero.setSpacing(0)
        hero.setAlignment(Qt.AlignHCenter)

        tile = QLabel(self)
        tile.setFixedSize(68, 68)
        tile.setAlignment(Qt.AlignCenter)
        tile.setPixmap(logo_pixmap(68, with_tile=True, dpr=2.0))
        hero.addWidget(tile, 0, Qt.AlignHCenter)
        hero.addSpacing(18)

        wordmark = QLabel(
            f'<span style="color:{INK_PRIMARY};">video</span>'
            f'<span style="color:{ACCENT};">2</span>'
            f'<span style="color:{INK_PRIMARY};">pianonotes</span>',
            self,
        )
        wordmark.setStyleSheet('font-size: 26px; font-weight: 700; letter-spacing: -0.4px; background: transparent;')
        wordmark.setAlignment(Qt.AlignCenter)
        hero.addWidget(wordmark, 0, Qt.AlignHCenter)
        hero.addSpacing(8)

        tagline = QLabel(TAGLINE, self)
        tagline.setStyleSheet(f'color: {INK_MUTED}; font-size: 12.5px; background: transparent;')
        tagline.setAlignment(Qt.AlignCenter)
        hero.addWidget(tagline, 0, Qt.AlignHCenter)
        hero.addSpacing(26)

        actions = QHBoxLayout()
        actions.setSpacing(16)
        actions.setAlignment(Qt.AlignHCenter)

        self.open_btn = QPushButton(self)
        self.open_btn.setProperty('primary', True)
        self.open_btn.setCursor(Qt.PointingHandCursor)
        self.open_btn.setFixedHeight(36)
        self.open_btn.setStyleSheet(
            f'QPushButton {{ background-color: {BG_BUTTON}; border: 1px solid {BORDER_BUTTON}; '
            f'border-radius: 6px; padding: 0px; }}'
            f'QPushButton:hover {{ background-color: {BG_ACTIVE_ROW}; border-color: #3A3A46; }}'
        )
        open_layout = QHBoxLayout(self.open_btn)
        open_layout.setContentsMargins(14, 0, 14, 0)
        open_layout.setSpacing(8)
        open_icon = QLabel(self.open_btn)
        open_icon.setStyleSheet('background: transparent; border: none;')
        open_icon.setPixmap(svg_icon('folder', ACCENT, 14).pixmap(14, 14))
        open_icon.setAttribute(Qt.WA_TransparentForMouseEvents)
        open_text = QLabel('Open video', self.open_btn)
        open_text.setFont(ui_font(12.5, QFont.Medium))
        open_text.setStyleSheet(f'color: {INK_PRIMARY}; background: transparent; border: none;')
        open_text.setAttribute(Qt.WA_TransparentForMouseEvents)
        open_key = QLabel('Ctrl+O', self.open_btn)
        open_key.setFont(mono_font(11))
        open_key.setStyleSheet(f'color: {ACCENT}; background: transparent; border: none;')
        open_key.setAttribute(Qt.WA_TransparentForMouseEvents)
        open_layout.addWidget(open_icon)
        open_layout.addWidget(open_text)
        open_layout.addSpacing(6)
        open_layout.addWidget(open_key)
        self.open_btn.setMinimumWidth(174)
        self.open_btn.clicked.connect(self.openVideoRequested)
        actions.addWidget(self.open_btn)

        self.load_cal_btn = QPushButton('  Load calibration .ini', self)
        self.load_cal_btn.setIcon(svg_icon('upload', INK_MUTED, 14, active_color=INK_PRIMARY))
        self.load_cal_btn.setIconSize(QSize(14, 14))
        self.load_cal_btn.setFont(ui_font(12))
        self.load_cal_btn.setCursor(Qt.PointingHandCursor)
        self.load_cal_btn.setFixedHeight(34)
        self.load_cal_btn.setStyleSheet(
            f'QPushButton {{ color: {INK_MUTED}; padding: 0 8px; }}'
            f'QPushButton:hover {{ color: {INK_PRIMARY}; background: transparent; }}'
        )
        self.load_cal_btn.clicked.connect(self.loadCalibrationRequested)
        actions.addWidget(self.load_cal_btn)

        hero.addLayout(actions)
        root.addLayout(hero)

        root.addStretch(6)

        # Quiet bottom hint row
        hint_row = QHBoxLayout()
        hint_row.setSpacing(6)
        hint_row.setAlignment(Qt.AlignHCenter)

        drop_hint = QLabel('Drop MP4 · MKV · AVI · WEBM onto the canvas  ·', self)
        drop_hint.setFont(mono_font(10.5))
        drop_hint.setStyleSheet(f'color: {INK_DISABLED};')
        hint_row.addWidget(drop_hint)

        shortcuts_btn = QPushButton('F1 Shortcuts', self)
        shortcuts_btn.setFont(mono_font(10.5))
        shortcuts_btn.setCursor(Qt.PointingHandCursor)
        shortcuts_btn.setStyleSheet(
            f'QPushButton {{ color: {INK_MUTED}; padding: 0 2px; background: transparent; }}'
            f'QPushButton:hover {{ color: {ACCENT}; background: transparent; }}'
        )
        shortcuts_btn.clicked.connect(self.shortcutsRequested)
        hint_row.addWidget(shortcuts_btn)

        root.addLayout(hint_row)

    def set_drag_active(self, active: bool) -> None:
        if self._drag_active != active:
            self._drag_active = active
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drag_active:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor(ACCENT), 1.5, Qt.DashLine))
            painter.setBrush(QColor(163, 147, 209, 14))
            painter.drawRoundedRect(self.rect().adjusted(16, 16, -16, -16), 8, 8)
