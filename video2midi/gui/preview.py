"""A single painted video surface with calibration editing in source coordinates."""

from __future__ import annotations

import copy
import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .theme import (
    ACCENT, ACCENT_LIGHT, BG_CANVAS, INK_MUTED, INK_PRIMARY,
    PIN_INVALID, PIN_LOCKED, mono_font, ui_font,
)


class VideoPreview(QWidget):
    selectionChanged = Signal()
    lockChanged = Signal()
    geometryChanged = Signal()
    zoomChanged = Signal()
    editStarted = Signal()
    editFinished = Signal(str)
    editCancelled = Signal()
    colorPicked = Signal(object)
    stepRequested = Signal(int)
    playRequested = Signal()
    startRequested = Signal()
    setStartRequested = Signal()
    setEndRequested = Signal()
    partialRequested = Signal()
    cancelRequested = Signal()
    undoRequested = Signal()
    redoRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(160, 100)
        self.setMouseTracking(True)
        self.setToolTip('Filled color: active detection. Hollow dashed color: filtered by the spark check. '
                        'Iris-slate ring: selected. Green: locked. Red: outside the sampling area.')
        self.calibration = None
        self.selection = set()
        self.locked = set()
        self.eyedropper = False
        self.editing_enabled = True
        self.step_size = 1
        self.anchor = 'center'
        self.frame_index = 0
        self._frame = None
        self._image = QImage()
        self._detections = ()
        self._adaptive = None
        self._zoom = 1.
        self._native_scale = None
        self._pan = QPointF()
        self._selection_anchor = None
        self._selection_focus = None
        self._press = None
        self._last = None
        self._gesture = None
        self._original_positions = None
        self._dragging = False
        self._click_single = False
        self._rectangle = None
        self._rectangle_base = set()

    @property
    def zoom(self):
        return self._native_scale / self._fit_scale() if self._native_scale is not None else self._zoom

    def set_calibration(self, calibration):
        self._cancel_gesture()
        self.calibration = calibration
        valid = set(range(len(calibration.settings.keys_pos))) if calibration else set()
        if self._selection_anchor not in valid:
            self._selection_anchor = None
        if self._selection_focus not in valid:
            self._selection_focus = None
        self._set_locked(self.locked & valid)
        self._set_selection(self.selection & valid)
        self.clear_diagnostics()

    def set_frame(self, index, array):
        frame = np.asarray(array)
        if frame.ndim != 3 or frame.shape[2] != 3 or frame.dtype != np.uint8:
            raise ValueError('Preview frames must be uint8 BGR images')
        self._frame = np.array(frame, copy=True, order='C')
        height, width = self._frame.shape[:2]
        self._image = QImage(self._frame.data, width, height, self._frame.strides[0],
                             QImage.Format_BGR888).copy()
        self.frame_index = int(index)
        self.clear_diagnostics()

    def clear_frame(self):
        """Discard the displayed video before another source becomes editable."""
        self._frame = None
        self._image = QImage()
        self.clear_diagnostics()

    def clear_diagnostics(self):
        self._detections = ()
        self._adaptive = None
        self.update()

    def set_detections(self, detections):
        if self.calibration and self.calibration.settings.detection_mode != 'legacy':
            return
        self._adaptive = None
        self._detections = tuple(detections)
        self.update()

    def set_adaptive(self, diagnostics):
        if self.calibration is None or self.calibration.settings.detection_mode != 'adaptive':
            return
        self._detections = ()
        self._adaptive = diagnostics
        self.update()

    def fit_video(self):
        self._zoom = 1.
        self._native_scale = None
        self._pan = QPointF()
        self.zoomChanged.emit()
        self.update()

    def set_zoom(self, value):
        value = float(value)
        if not math.isfinite(value) or value <= 0:
            raise ValueError('Zoom must be finite and positive')
        self._zoom = min(32., max(.05, value))
        self._native_scale = None
        self.zoomChanged.emit()
        self.update()

    def set_zoom_native(self, value=1.):
        """Display each source pixel at the requested number of device-independent pixels."""
        value = float(value)
        if not math.isfinite(value) or value <= 0:
            raise ValueError('Zoom must be finite and positive')
        self._native_scale = value
        self.zoomChanged.emit()
        self.update()

    @property
    def is_native_zoom(self):
        return self._native_scale is not None

    def _fit_scale(self):
        if self._image.isNull():
            return 1.
        return min(max(1, self.width() - 32) / self._image.width(),
                   max(1, self.height() - 32) / self._image.height())

    def _geometry(self):
        if self._image.isNull():
            return 1., QPointF(self.width() / 2, self.height() / 2)
        width, height = self._image.width(), self._image.height()
        scale = self._native_scale if self._native_scale is not None else self._fit_scale() * self._zoom
        origin = QPointF((self.width() - width * scale) / 2,
                         (self.height() - height * scale) / 2) + self._pan
        return scale, origin

    def map_from_source(self, point):
        scale, origin = self._geometry()
        return origin + QPointF(point) * scale

    def map_to_source(self, point):
        scale, origin = self._geometry()
        return (QPointF(point) - origin) / scale

    def view_point(self, index):
        return self.map_from_source(QPointF(*self.calibration.source_point(index)))

    @property
    def editable_selection(self):
        return self.selection - self.locked

    def _is_black(self, index):
        return self.calibration.settings.is_black(index)

    def select_all(self):
        if self.calibration:
            unlocked = set(range(len(self.calibration.settings.keys_pos))) - self.locked
            self._selection_anchor = min(unlocked) if unlocked else None
            self._selection_focus = max(unlocked) if unlocked else None
            self._set_selection(unlocked)

    def select_row(self, black):
        if self.calibration:
            indices = {i for i in range(len(self.calibration.settings.keys_pos))
                       if self._is_black(i) == black}
            self._selection_anchor = min(indices) if indices else None
            self._selection_focus = max(indices) if indices else None
            self._set_selection(indices)

    def _selection_pool(self):
        count = len(self.calibration.settings.keys_pos)
        if self.selection:
            blacks = {self._is_black(i) for i in self.selection}
            if len(blacks) == 1:
                want_black = next(iter(blacks))
                return [i for i in range(count) if self._is_black(i) == want_black]
        return list(range(count))

    def step_selection(self, delta, to_end=False):
        if not self.calibration:
            return
        pool = self._selection_pool()
        if not pool:
            return
        if not self.selection:
            if to_end:
                self._selection_anchor = pool[0] if delta > 0 else pool[-1]
                self._selection_focus = pool[-1] if delta > 0 else pool[0]
                self._set_selection(set(pool))
            else:
                index = pool[0] if delta > 0 else pool[-1]
                self._selection_anchor = self._selection_focus = index
                self._set_selection({index})
            return
        pos_of = {pin: pos for pos, pin in enumerate(pool)}
        positions = sorted(pos_of[pin] for pin in self.selection if pin in pos_of)
        lo_pos, hi_pos = positions[0], positions[-1]
        contiguous = len(positions) == hi_pos - lo_pos + 1
        if contiguous:
            anchor_pos = pos_of.get(self._selection_anchor)
            focus_pos = pos_of.get(self._selection_focus)
            if {anchor_pos, focus_pos} != {lo_pos, hi_pos}:
                anchor_pos, focus_pos = lo_pos, hi_pos
            if to_end:
                new_focus_pos = len(pool) - 1 if delta > 0 else 0
            else:
                new_focus_pos = max(0, min(len(pool) - 1, focus_pos + delta))
            self._selection_anchor = pool[anchor_pos]
            self._selection_focus = pool[new_focus_pos]
            start, end = min(anchor_pos, new_focus_pos), max(anchor_pos, new_focus_pos)
            self._set_selection(set(pool[start:end + 1]))
        elif to_end:
            if delta > 0:
                updated = set(self.selection) | set(pool[hi_pos + 1:])
                self._selection_anchor = pool[lo_pos]
                self._selection_focus = pool[-1]
            else:
                updated = set(self.selection) | set(pool[:lo_pos])
                self._selection_anchor = pool[hi_pos]
                self._selection_focus = pool[0]
            self._set_selection(updated)
        elif delta < 0:
            updated = set(self.selection)
            updated.remove(pool[hi_pos])
            self._selection_anchor = min(updated) if updated else None
            self._selection_focus = max(updated) if updated else None
            self._set_selection(updated)
        else:
            if hi_pos + 1 < len(pool):
                next_pin = pool[hi_pos + 1]
                updated = set(self.selection) | {next_pin}
                self._selection_anchor = min(updated)
                self._selection_focus = next_pin
                self._set_selection(updated)

    def lock_selection(self):
        if not self.editing_enabled or not self.calibration or not self.selection:
            return
        self._set_locked(self.locked | self.selection)

    def unlock_selection(self):
        if not self.editing_enabled or not self.calibration or not self.locked:
            return
        if self.selection:
            self._set_locked(self.locked - self.selection)
        else:
            self._set_locked(set())

    def _set_locked(self, locked):
        locked = set(locked)
        if self.locked != locked:
            self.locked = locked
            self.lockChanged.emit()
            self.update()

    def _set_selection(self, selection):
        selection = set(selection)
        if self.selection != selection:
            self.selection = selection
            self.selectionChanged.emit()
            self.update()

    def _hit(self, point):
        if self.calibration is None:
            return None
        nearest, distance = None, 10. ** 2
        for index in range(len(self.calibration.settings.keys_pos)):
            delta = self.view_point(index) - point
            squared = delta.x() ** 2 + delta.y() ** 2
            if squared < distance:
                nearest, distance = index, squared
        return nearest

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(BG_CANVAS))
        if self._image.isNull():
            painter.setPen(QColor(INK_MUTED))
            painter.setFont(ui_font(12))
            painter.drawText(self.rect(), Qt.AlignCenter, 'Open a video to calibrate its keys')
            return
        scale, origin = self._geometry()
        painter.setRenderHint(QPainter.SmoothPixmapTransform, scale < 1.0)
        painter.drawImage(QRectF(origin, self._image.size().toSizeF() * scale), self._image)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.calibration:
            if self.calibration.settings.detection_mode == 'adaptive':
                self._paint_adaptive(painter)
            self._paint_guides(painter)
            points = []
            show_indices = 1 <= len(self.selection) <= 4
            if show_indices:
                painter.setFont(mono_font(10))
            for index in range(len(self.calibration.settings.keys_pos)):
                point = self.view_point(index)
                selected = index in self.selection
                locked = index in self.locked
                valid = self.calibration.pixel(index) != (-1, -1)
                color = QColor(PIN_LOCKED) if locked else (QColor(INK_PRIMARY) if valid else QColor(PIN_INVALID))
                spark_filtered = False
                if self.calibration.settings.detection_mode == 'legacy' and valid and index < len(self._detections):
                    detection = self._detections[index]
                    spark_filtered = detection.state == 2
                    if detection.state:
                        color = QColor(*[max(0, min(255, int(c))) for c in detection.color])
                if selected:
                    points.append(point)
                    painter.setBrush(QColor(163, 147, 209, 38))
                    painter.setPen(QPen(QColor(ACCENT), 1.5))
                    painter.drawEllipse(point, 5.5, 5.5)
                if locked and not selected:
                    painter.setBrush(Qt.NoBrush)
                    painter.setPen(QPen(QColor(PIN_LOCKED), 1.3))
                    painter.drawEllipse(point, 4.8, 4.8)
                painter.setPen(QPen(color, 1.8, Qt.DashLine) if spark_filtered else QPen(QColor(BG_CANVAS), 1.25))
                painter.setBrush(Qt.NoBrush if spark_filtered else color)
                painter.drawEllipse(point, 2.8, 2.8)
                if selected and show_indices:
                    painter.setPen(QColor(ACCENT_LIGHT))
                    painter.drawText(point + QPointF(7, -6), str(index + 1))
            if len(points) > 1:
                bounds = QRectF(points[0], points[0])
                for point in points[1:]:
                    bounds = bounds.united(QRectF(point, point).adjusted(-.01, -.01, .01, .01))
                # Subtle Iris-Slate underline and whisper-quiet dashed selection bounds
                underline_y = bounds.bottom() + 9.0
                painter.setPen(QPen(QColor(163, 147, 209, 170), 1.5))
                painter.drawLine(QPointF(bounds.left() - 6, underline_y), QPointF(bounds.right() + 6, underline_y))
                painter.setPen(QPen(QColor(163, 147, 209, 95), 1.0, Qt.DashLine))
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(bounds.adjusted(-8, -8, 8, 8))
            split = getattr(self.calibration.settings, 'split_key', None)
            if split is not None and 0 <= split < len(self.calibration.settings.keys_pos):
                point = self.view_point(split)
                painter.setPen(QPen(QColor(ACCENT_LIGHT), 1.5, Qt.DashLine))
                painter.drawLine(point + QPointF(0, -24), point + QPointF(0, 24))
                painter.setFont(ui_font(10))
                painter.drawText(point + QPointF(6, 22), 'Split')
        if self._rectangle:
            painter.setPen(QPen(QColor(ACCENT), 1, Qt.DashLine))
            painter.setBrush(QColor(163, 147, 209, 28))
            painter.drawRect(self._rectangle)

    def _paint_adaptive(self, painter):
        # Spatial proposals are upcoming candidates, never active legacy pins.
        if self._adaptive is not None:
            region = self._adaptive.region
            top_left = self.map_from_source(QPointF(region.left, region.top))
            top_right = self.map_from_source(QPointF(region.right, region.top))
            bot_left = self.map_from_source(QPointF(region.left, region.bottom))
            bot_right = self.map_from_source(QPointF(region.right, region.bottom))
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(161, 161, 170, 62), 1.0, Qt.DashLine))
            painter.drawLine(top_left, top_right)
            painter.drawLine(bot_left, bot_right)
            # Whisper-thin Iris-Light horizontal Strike hairline + crisp label
            strike_left = self.map_from_source(QPointF(region.left, region.strike_y))
            strike_right = self.map_from_source(QPointF(region.right, region.strike_y))
            painter.setPen(QPen(QColor(ACCENT_LIGHT), 1.3))
            painter.drawLine(strike_left, strike_right)
            painter.setFont(ui_font(10))
            label_pos = strike_left + QPointF(6, -5)
            painter.setPen(QColor(5, 5, 6, 190))
            painter.drawText(label_pos + QPointF(1, 1), 'Strike')
            painter.setPen(QColor(ACCENT_LIGHT))
            painter.drawText(label_pos, 'Strike')
            # Clean non-overlapping candidate outlines
            for bar in self._adaptive.observations.candidates:
                first = self.map_from_source(QPointF(bar.x, bar.y))
                last = self.map_from_source(QPointF(bar.x + bar.width, bar.y + bar.height))
                rect = QRectF(first, last).normalized()
                painter.setPen(QPen(QColor(*bar.rgb), 1.5, Qt.DashLine))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(rect, 2.5, 2.5)

    def _paint_guides(self, painter):
        settings = self.calibration.settings
        factor_x = self.calibration.source_width / self.calibration.reference_width
        factor_y = self.calibration.source_height / self.calibration.reference_height
        scale, _ = self._geometry()
        half_height = max(0., float(settings.line_height)) * factor_y * scale
        for index in range(len(settings.keys_pos)):
            point = self.view_point(index)
            painter.setPen(QPen(QColor(210, 210, 224, 80), 1))
            if half_height:
                painter.drawLine(point + QPointF(0, -half_height), point + QPointF(0, half_height))
                for direction in (-1, 1):
                    endpoint = point + QPointF(0, direction * half_height)
                    painter.drawLine(endpoint + QPointF(-2.5, 0), endpoint + QPointF(2.5, 0))
            if settings.detection_mode == 'legacy' and settings.use_sparks:
                x = self.calibration.point(index)[0] * factor_x
                y = settings.yoffset_whitekeys + settings.keyp_spark_y_pos
                first = self.map_from_source(QPointF(x, y * factor_y))
                last = self.map_from_source(QPointF(x, (y - max(1, int(settings.spark_height)) + 1) * factor_y))
                painter.setPen(QPen(QColor(181, 166, 224, 185), 1.4))
                painter.drawLine(first, last)
                painter.drawLine(first + QPointF(-2.5, 0), first + QPointF(2.5, 0))
                painter.drawLine(last + QPointF(-2.5, 0), last + QPointF(2.5, 0))

    def mousePressEvent(self, event):
        self.setFocus(Qt.MouseFocusReason)
        position = event.position()
        if event.button() == Qt.MiddleButton:
            self._gesture, self._last = 'pan', position
            event.accept()
            return
        if event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)
        if self.eyedropper and self._frame is not None and self.editing_enabled:
            point = self.map_to_source(position)
            x, y = math.floor(point.x()), math.floor(point.y())
            if 0 <= y < self._frame.shape[0] and 0 <= x < self._frame.shape[1]:
                self.colorPicked.emit(tuple(int(c) for c in self._frame[y, x, ::-1]))
                self.eyedropper = False
            event.accept()
            return
        key = self._hit(position)
        modifiers = event.modifiers()
        self._press = self._last = position
        self._dragging = False
        self._click_single = False
        if key is None:
            self._gesture = 'rectangle'
            self._rectangle_base = set(self.selection) if modifiers & Qt.ControlModifier else set()
            self._set_selection(self._rectangle_base)
            self._rectangle = QRectF(position, position)
        else:
            if modifiers & Qt.ShiftModifier:
                anchor = self._selection_anchor if self._selection_anchor is not None else key
                self._selection_anchor = anchor
                self._selection_focus = key
                self._set_selection(set(range(min(anchor, key), max(anchor, key) + 1)))
            elif modifiers & Qt.ControlModifier:
                self._set_selection(self.selection ^ {key})
                self._selection_anchor = key
                self._selection_focus = key
            else:
                if key not in self.selection:
                    self._set_selection({key})
                self._click_single = True
                self._selection_anchor = key
                self._selection_focus = key
            if key in self.selection and self.editing_enabled and self.editable_selection:
                self._gesture = 'move'
                self._original_positions = copy.deepcopy(self.calibration.settings.keys_pos)
        event.accept()

    def mouseMoveEvent(self, event):
        position = event.position()
        if self._gesture == 'pan':
            self._pan += position - self._last
        elif self._gesture == 'rectangle':
            self._rectangle = QRectF(self._press, position).normalized()
            contained = {i for i in range(len(self.calibration.settings.keys_pos))
                         if self._rectangle.contains(self.view_point(i))} if self.calibration else set()
            self._set_selection(self._rectangle_base | contained)
        elif self._gesture == 'move' and self.editing_enabled:
            previous = self._last if self._dragging else self._press
            if not self._dragging and (position - self._press).manhattanLength() >= 3:
                self._dragging = True
                self.editStarted.emit()
            if self._dragging:
                old = self.map_to_source(previous)
                new = self.map_to_source(position)
                x1, y1 = self.calibration.from_source(old.x(), old.y())
                x2, y2 = self.calibration.from_source(new.x(), new.y())
                self.calibration.move(self.editable_selection, x2 - x1, y2 - y1)
                self.geometryChanged.emit()
        self._last = position
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._gesture == 'pan' and event.button() == Qt.MiddleButton:
            self._gesture = None
        elif event.button() == Qt.LeftButton:
            if self._gesture == 'move':
                if self._dragging:
                    self.editFinished.emit('Move selected keys')
                elif self._click_single:
                    key = self._hit(event.position())
                    if key is not None:
                        self._selection_anchor = self._selection_focus = key
                        self._set_selection({key})
            elif self._click_single:
                key = self._hit(event.position())
                if key is not None:
                    self._selection_anchor = self._selection_focus = key
                    self._set_selection({key})
            self._gesture = self._rectangle = self._original_positions = None
            self._dragging = False
        self.update()
        event.accept()

    def _cancel_gesture(self):
        edited = self._gesture == 'move' and self._dragging
        if edited:
            if self.calibration and self._original_positions is not None:
                self.calibration.settings.keys_pos = self._original_positions
        self._gesture = self._rectangle = self._original_positions = None
        self._dragging = False
        if edited:
            self.editCancelled.emit()
            self.geometryChanged.emit()
        self.update()

    def cancel_editing(self):
        """End an active gesture before a session owner replaces its settings."""
        self._cancel_gesture()

    def transform_selection(self, action, value=None, anchor='center'):
        editable = self.editable_selection
        if not self.editing_enabled or not self.calibration or not editable:
            return
        if action not in ('scale_x', 'rotate', 'align', 'move'):
            raise ValueError(f'Unknown calibration transform: {action}')
        self.editStarted.emit()
        if action in ('scale_x', 'rotate'):
            getattr(self.calibration, action)(editable, value, anchor=anchor)
        elif action == 'align':
            self.calibration.align(editable, axis=value or 'y')
        else:
            self.calibration.move(editable, *value)
        self.update()
        self.geometryChanged.emit()
        self.editFinished.emit({'scale_x': 'Adjust key spacing', 'rotate': 'Rotate selected keys',
                                'align': 'Align selected keys', 'move': 'Move selected keys'}[action])

    def wheelEvent(self, event):
        delta = event.angleDelta()
        raw = delta.y() or (delta.x() if event.modifiers() & Qt.AltModifier else 0)
        steps = raw / 120
        if not steps:
            event.ignore()
            return
        if event.modifiers() & Qt.ControlModifier:
            amount = .005 if event.modifiers() & Qt.ShiftModifier else .01
            self.transform_selection('scale_x', (1 + amount) ** steps, anchor='first')
        elif event.modifiers() & Qt.AltModifier:
            source = self.map_to_source(event.position())
            self.set_zoom(self.zoom * 1.15 ** steps)
            self._pan += event.position() - self.map_from_source(source)
            self.update()
        else:
            self.stepRequested.emit(int(steps))
        event.accept()

    def keyPressEvent(self, event):
        key, modifiers = event.key(), event.modifiers()
        control = bool(modifiers & Qt.ControlModifier)
        shift = bool(modifiers & Qt.ShiftModifier)
        alt = bool(modifiers & Qt.AltModifier)
        if key == Qt.Key_Escape:
            if self._gesture:
                self._cancel_gesture()
            else:
                self.eyedropper = False
                self._set_selection(set())
        elif control and key == Qt.Key_A:
            self.select_all()
        elif control and key == Qt.Key_Z:
            if self.editing_enabled:
                (self.redoRequested if shift else self.undoRequested).emit()
        elif control and key == Qt.Key_Y:
            if self.editing_enabled:
                self.redoRequested.emit()
        elif not control and not alt and key == Qt.Key_L:
            self.lock_selection()
        elif not control and not alt and key == Qt.Key_U:
            self.unlock_selection()
        elif key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            if shift and not alt and key in (Qt.Key_Left, Qt.Key_Right):
                self.step_selection(1 if key == Qt.Key_Right else -1, to_end=control)
            elif shift and not control and not alt:
                self.select_row(key == Qt.Key_Up)
            else:
                distance = self.step_size * (10. if control else (.1 if alt else 1.))
                dx = distance * ((key == Qt.Key_Right) - (key == Qt.Key_Left))
                dy = distance * ((key == Qt.Key_Down) - (key == Qt.Key_Up))
                self.transform_selection('move', (dx, dy))
        elif key in (Qt.Key_Comma, Qt.Key_PageDown, Qt.Key_Period, Qt.Key_PageUp):
            direction = -1 if key in (Qt.Key_Comma, Qt.Key_PageDown) else 1
            frames = 100 if key in (Qt.Key_PageDown, Qt.Key_PageUp) else 1
            self.stepRequested.emit(direction * frames)
        elif key in (Qt.Key_Home, Qt.Key_End):
            self.stepRequested.emit(-(2 ** 31) if key == Qt.Key_Home else 2 ** 31 - 1)
        elif key in (Qt.Key_Space, Qt.Key_Q, Qt.Key_S, Qt.Key_E):
            {Qt.Key_Space: self.playRequested, Qt.Key_Q: self.startRequested,
             Qt.Key_S: self.setStartRequested, Qt.Key_E: self.setEndRequested}[key].emit()
        else:
            return super().keyPressEvent(event)
        event.accept()
