"""The desktop session: controls and undo on the UI thread, decoding in workers."""

from __future__ import annotations

import copy
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QKeySequence, QUndoStack, QUndoCommand, QDesktopServices, QPainter, QColor
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QSplitter,
    QScrollArea, QPushButton, QLabel, QDoubleSpinBox, QSpinBox, QComboBox,
    QSlider, QLineEdit, QProgressBar, QToolBar, QFileDialog, QMessageBox,
    QDialog, QDialogButtonBox, QStyle, QAbstractSpinBox,
)

from video2midi.prefs import VideoSettings
from video2midi.settings import (
    default_video_config_path, find_video_config, load_settings, save_settings, validate_settings,
)
from video2midi.calibration import Calibration
from video2midi.auto_calibration import detect_keyboard
from video2midi.engine import ConversionRequest
from .preview import VideoPreview
from .workers import PreviewController, ConversionController
from .settings_panel import SettingsPanel, commit_on_edit


ROOT = Path(__file__).resolve().parents[2]

SHORTCUTS_HTML = """
<style>
  h4 { margin: 8px 0 3px 0; }
  table { border-collapse: collapse; }
  td { padding: 1px 12px 1px 0; }
  td.k { font-weight: 600; white-space: nowrap; }
</style>
<h4>Pin Selection</h4>
<table>
  <tr><td class="k">Click / Drag</td><td>Select pin / box select</td></tr>
  <tr><td class="k">Ctrl + Click / Drag</td><td>Toggle / add pins</td></tr>
  <tr><td class="k">Shift + Click</td><td>Select range</td></tr>
  <tr><td class="k">Shift + ← / →</td><td>Select / deselect one pin</td></tr>
  <tr><td class="k">Ctrl + Shift + ← / →</td><td>Select to start / end</td></tr>
  <tr><td class="k">Shift + ↑ / ↓</td><td>Select black / white keys</td></tr>
  <tr><td class="k">Ctrl + A</td><td>Select all unlocked</td></tr>
  <tr><td class="k">L / U</td><td>Lock (green) / unlock pins</td></tr>
  <tr><td class="k">Esc</td><td>Cancel drag or clear selection</td></tr>
</table>
<h4>Pin Adjustment</h4>
<table>
  <tr><td class="k">Drag pin</td><td>Move selected pins</td></tr>
  <tr><td class="k">Arrows</td><td>Nudge (Alt: ×0.1, Ctrl: ×10)</td></tr>
  <tr><td class="k">Ctrl + Wheel</td><td>Wider / narrower from left (Shift: 0.5%)</td></tr>
</table>
<h4>View &amp; Playback</h4>
<table>
  <tr><td class="k">Alt + Wheel</td><td>Zoom</td></tr>
  <tr><td class="k">Middle Drag</td><td>Pan</td></tr>
  <tr><td class="k">Space</td><td>Play / pause</td></tr>
  <tr><td class="k">, / . &nbsp;·&nbsp; PgDn / PgUp</td><td>±1 / ±100 frames</td></tr>
  <tr><td class="k">Home / End</td><td>First / last frame</td></tr>
  <tr><td class="k">S / E</td><td>Set start / end frame</td></tr>
</table>
<h4>File &amp; Export</h4>
<table>
  <tr><td class="k">Ctrl + Z / Y</td><td>Undo / redo</td></tr>
  <tr><td class="k">Ctrl + O</td><td>Open video</td></tr>
  <tr><td class="k">Ctrl + S / F2</td><td>Save calibration (Ctrl+Shift+S: Save as)</td></tr>
  <tr><td class="k">Ctrl + Shift + O / F3</td><td>Load calibration</td></tr>
  <tr><td class="k">Q / Ctrl + Enter</td><td>Export MIDI (Space: partial, Esc: cancel)</td></tr>
</table>
""".strip()


class SettingsCommand(QUndoCommand):
    def __init__(self, window, before, after, label):
        super().__init__(label)
        self.window, self.before, self.after = window, before, after
        self.selection = tuple(sorted(window.canvas.selection))
        self.when = time.monotonic()

    def id(self):
        return 1

    def mergeWith(self, other):
        if (other.text() != self.text() or other.selection != self.selection
                or other.when-self.when > .35):
            return False
        self.after, self.when = other.after, other.when
        return True

    def undo(self):
        self.window.restore_settings(self.before)

    def redo(self):
        self.window.restore_settings(self.after)


class RangeSlider(QSlider):
    """Timeline with visible inclusive conversion range marks."""
    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.range_start, self.range_end = 0, 0
        self.setMinimumHeight(28)
        self.setAccessibleName('Video timeline')

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.maximum() <= 0:
            return
        painter = QPainter(self)
        painter.setPen(QColor('#4582b4'))
        for value in (self.range_start, self.range_end):
            x = 8+(self.width()-16)*value/self.maximum()
            painter.drawLine(int(x), 0, int(x), 6)


class MainWindow(QMainWindow):
    def __init__(self, source=None, config_path=None, output_path=None, settings=None):
        super().__init__()
        self.settings = copy.deepcopy(settings) if settings is not None else load_settings(config_path) if config_path else VideoSettings()
        self._base_settings = copy.deepcopy(self.settings)
        self.config_path = Path(config_path) if config_path else None
        self.calibration_path = None
        self.source = None
        self.info = None
        self.calibration = None
        self.image = None
        self.frame_index = 0
        self._requested_frame = 0
        self.output_path = Path(output_path) if output_path else None
        self.binding_output = output_path is not None
        self._custom_output = self.binding_output
        self._before_edit = None
        self._loading = False
        self._converting = False
        self._pending_result = None
        self._pending_error = None
        self._closing = False
        self._allow_close = False
        self.exit_code = 1
        self.undo_stack = QUndoStack(self)
        self.preview_controller = PreviewController(self)
        self.conversion_controller = ConversionController(self)
        self._build_ui()
        self._connect_workers()
        self.play_timer = QTimer(self)
        self.play_timer.setInterval(15)
        self.play_timer.timeout.connect(self.play_tick)
        self.classify_timer = QTimer(self)
        self.classify_timer.setSingleShot(True)
        self.classify_timer.setInterval(30)
        self.classify_timer.timeout.connect(self.classify_preview)
        self.refresh()
        self.undo_stack.cleanChanged.connect(self.update_modified)
        self.setWindowTitle('Video to MIDI[*]')
        self.resize(1280, 800)
        self.setMinimumSize(900, 600)
        if source:
            QTimer.singleShot(0, lambda: self.open_video(Path(source)))

    def action(self, title, callback, shortcut=None, canvas_only=False):
        action = QAction(title, self)
        action.triggered.connect(callback)
        if shortcut:
            action.setShortcuts([QKeySequence(x) for x in shortcut] if isinstance(shortcut, list) else [QKeySequence(shortcut)])
        if canvas_only:
            action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            self.canvas.addAction(action)
        else:
            self.addAction(action)
        return action

    def update_modified(self, clean):
        self.setWindowModified(not clean)

    def _build_ui(self):
        toolbar = QToolBar('Files', self)
        toolbar.setMovable(False)
        self.addToolBar(toolbar)
        self.open_action = self.action('Open video…', self.choose_video, 'Ctrl+O')
        toolbar.addAction(self.open_action)
        toolbar.addAction(self.action('Load calibration…', self.choose_calibration, ['Ctrl+Shift+O', 'F3']))
        toolbar.addAction(self.action('Save calibration', self.save_calibration, ['Ctrl+S', 'F2']))
        toolbar.addAction(self.action('Save calibration as…', lambda: self.save_calibration(True), 'Ctrl+Shift+S'))
        toolbar.addSeparator()
        self.export_action = self.action('Export MIDI', self.start_conversion, 'Ctrl+Return')
        toolbar.addAction(self.export_action)
        toolbar.addSeparator()
        toolbar.addAction(self.action('Shortcuts', self.show_shortcuts, 'F1'))
        self.file_toolbar = toolbar
        self.canvas = VideoPreview()
        self.canvas.setMinimumSize(320, 240)
        self.canvas.setAccessibleName('Video preview and piano calibration')
        self.undo_action = self.undo_stack.createUndoAction(self, 'Undo')
        self.undo_action.setShortcut(QKeySequence.Undo)
        self.addAction(self.undo_action)
        self.redo_action = self.undo_stack.createRedoAction(self, 'Redo')
        self.redo_action.setShortcut(QKeySequence.Redo)
        self.addAction(self.redo_action)
        self.undo_action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        self.redo_action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        self.canvas.addAction(self.undo_action)
        self.canvas.addAction(self.redo_action)
        edit_menu = self.menuBar().addMenu('Edit')
        edit_menu.addAction(self.undo_action)
        edit_menu.addAction(self.redo_action)
        view = QWidget()
        view_layout = QVBoxLayout(view)
        view_layout.setContentsMargins(12, 8, 8, 8)
        view_layout.setSpacing(8)
        self.video_label = QLabel('Open a video to begin. Place and adjust the pins over its piano keys.')
        self.video_label.setWordWrap(True)
        view_layout.addWidget(self.video_label)
        calibration_bar = QHBoxLayout()
        self.selection_label = QLabel('No pins selected')
        calibration_bar.addWidget(self.selection_label, 1)
        calibration_bar.addWidget(QLabel('Step (px)'))
        self.step = QDoubleSpinBox()
        self.step.setDecimals(2)
        self.step.setRange(.01, 100)
        self.step.setValue(1)
        self.step.setMaximumWidth(100)
        self.step.valueChanged.connect(lambda v: setattr(self.canvas, 'step_size', v))
        calibration_bar.addWidget(self.step)
        self.anchor = QComboBox()
        self.anchor.addItems(['Center anchor', 'First pin anchor', 'Last pin anchor'])
        self.anchor.currentIndexChanged.connect(lambda i: setattr(self.canvas, 'anchor', ['center', 'first', 'last'][i]))
        calibration_bar.addWidget(self.anchor)
        view_layout.addLayout(calibration_bar)
        self.calibration_tools = QWidget()
        tools = QHBoxLayout(self.calibration_tools)
        tools.setContentsMargins(0, 0, 0, 0)
        for label, fn in [('Select all', self.canvas.select_all), ('Narrower', lambda: self.transform('scale', .99)),
                          ('Wider', lambda: self.transform('scale', 1.01)), ('Align Y', lambda: self.transform('align', 'y')),
                          ('Rotate −', lambda: self.transform('rotate', -1)), ('Rotate +', lambda: self.transform('rotate', 1))]:
            button = QPushButton(label)
            button.clicked.connect(fn)
            tools.addWidget(button)
        fit = QPushButton('Fit')
        fit.clicked.connect(self.canvas.fit_video)
        tools.addWidget(fit)
        actual = QPushButton('100%')
        actual.clicked.connect(lambda: self.canvas.set_zoom_native(1.0))
        tools.addWidget(actual)
        view_layout.addWidget(self.calibration_tools)
        inspector = QHBoxLayout()
        for label, black in [('Select white', False), ('Select black', True)]:
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, b=black: self.select_row(b))
            inspector.addWidget(button)
        self.x_spin, self.y_spin, self.span_spin = QDoubleSpinBox(), QDoubleSpinBox(), QDoubleSpinBox()
        for title, control in [('First X', self.x_spin), ('Y', self.y_spin), ('Span', self.span_spin)]:
            control.setDecimals(2)
            control.setRange(.01 if control is self.span_spin else -100000, 100000)
            control.setKeyboardTracking(False)
            control.setButtonSymbols(QAbstractSpinBox.NoButtons)
            control.setMaximumWidth(95)
            inspector.addWidget(QLabel(title))
            inspector.addWidget(control)
        commit_on_edit(self.x_spin, lambda: self.move_coordinate('x', self.x_spin.value()))
        commit_on_edit(self.y_spin, lambda: self.move_coordinate('y', self.y_spin.value()))
        commit_on_edit(self.span_spin, self.change_span)
        view_layout.addLayout(inspector)
        view_layout.addWidget(self.canvas, 1)
        self.timeline = RangeSlider()
        self.timeline.setEnabled(False)
        self.timeline.sliderPressed.connect(self.pause)
        self.timeline.valueChanged.connect(self.seek)
        view_layout.addWidget(self.timeline)
        navigation = QHBoxLayout()
        self.navigation_buttons = []
        for label, delta in [('First', -2**31), ('−100', -100), ('−1 frame', -1)]:
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, d=delta: self.step_frame(d))
            navigation.addWidget(button)
            self.navigation_buttons.append(button)
        self.play_button = QPushButton('Play')
        self.play_button.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
        self.play_button.clicked.connect(self.toggle_play)
        navigation.addWidget(self.play_button)
        for label, delta in [('+1 frame', 1), ('+100', 100), ('Last', 2**31)]:
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, d=delta: self.step_frame(d))
            navigation.addWidget(button)
            self.navigation_buttons.append(button)
        view_layout.addLayout(navigation)
        frame_row = QHBoxLayout()
        frame_row.addWidget(QLabel('Frame (0-based)'))
        self.frame_spin = QSpinBox()
        self.frame_spin.setKeyboardTracking(False)
        self.frame_spin.valueChanged.connect(self.seek)
        frame_row.addWidget(self.frame_spin)
        self.time_label = QLabel('00:00.000')
        frame_row.addWidget(self.time_label)
        frame_row.addStretch()
        frame_row.addWidget(QLabel('Start'))
        self.start_spin = QSpinBox()
        self.start_spin.setKeyboardTracking(False)
        self.start_spin.editingFinished.connect(lambda: self.apply_changes({'startframe': self.start_spin.value()}, 'Set start frame'))
        frame_row.addWidget(self.start_spin)
        frame_row.addWidget(QLabel('End (inclusive)'))
        self.end_spin = QSpinBox()
        self.end_spin.setKeyboardTracking(False)
        self.end_spin.editingFinished.connect(lambda: self.apply_changes({'endframe': self.end_spin.value()}, 'Set end frame'))
        frame_row.addWidget(self.end_spin)
        view_layout.addLayout(frame_row)
        destination = QHBoxLayout()
        destination.addWidget(QLabel('MIDI file'))
        self.output_edit = QLineEdit(str(self.output_path or ''))
        self.output_edit.setReadOnly(self.binding_output)
        self.output_edit.editingFinished.connect(self.change_output)
        destination.addWidget(self.output_edit, 1)
        self.output_browse = QPushButton('Browse…')
        self.output_browse.setEnabled(not self.binding_output)
        self.output_browse.clicked.connect(self.choose_output)
        destination.addWidget(self.output_browse)
        view_layout.addLayout(destination)
        self.sidebar = SettingsPanel()
        self.sidebar.setMinimumWidth(280)
        self.sidebar.changeRequested.connect(self.apply_changes)
        self.sidebar.auto_place.clicked.connect(self.auto_place_pins)
        self.sidebar.rebuildRequested.connect(self.rebuild)
        self.sidebar.captureRequested.connect(self.capture_reference)
        self.sidebar.pickRequested.connect(self.pick_color)
        self.sidebar.referenceRequested.connect(self.change_reference)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.sidebar)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.addWidget(view)
        self.splitter.addWidget(scroll)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setCollapsible(0, False)
        self.splitter.setSizes([920, 320])
        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.addWidget(self.splitter, 1)
        progress_row = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        progress_row.addWidget(self.progress, 1)
        self.partial_button = QPushButton('Stop and save partial (Space)')
        self.partial_button.clicked.connect(lambda: self.conversion_controller.stop('partial'))
        self.cancel_button = QPushButton('Cancel (Esc)')
        self.cancel_button.clicked.connect(lambda: self.conversion_controller.stop('cancel'))
        progress_row.addWidget(self.partial_button)
        progress_row.addWidget(self.cancel_button)
        self.folder_button = QPushButton('Open output folder')
        self.folder_button.clicked.connect(self.open_output_folder)
        self.folder_button.hide()
        progress_row.addWidget(self.folder_button)
        central_layout.addLayout(progress_row)
        self.setCentralWidget(central)
        self.statusBar().showMessage('Open a video. Ctrl-click adds pins; Shift-click selects a range. F1 shows shortcuts.')
        self.canvas.selectionChanged.connect(self.selection_changed)
        self.canvas.lockChanged.connect(self.selection_changed)
        self.canvas.editStarted.connect(self.begin_edit)
        self.canvas.editFinished.connect(self.finish_edit)
        self.canvas.editCancelled.connect(self.cancel_edit)
        self.canvas.colorPicked.connect(self.color_picked)
        self.canvas.stepRequested.connect(self.step_frame)
        self.canvas.playRequested.connect(self.toggle_play)
        self.canvas.startRequested.connect(self.start_conversion)
        self.canvas.setStartRequested.connect(lambda: self.apply_changes({'startframe': self.frame_index}, 'Set start frame'))
        self.canvas.setEndRequested.connect(lambda: self.apply_changes({'endframe': self.frame_index}, 'Set end frame'))
        self.canvas.undoRequested.connect(self.undo_stack.undo)
        self.canvas.redoRequested.connect(self.undo_stack.redo)
        if hasattr(self.canvas, 'geometryChanged'):
            self.canvas.geometryChanged.connect(self.invalidate_preview)
        self.partial_action = self.action('Stop and save partial', lambda: self.conversion_controller.stop('partial'), 'Space')
        self.cancel_action = self.action('Cancel conversion', lambda: self.conversion_controller.stop('cancel'), 'Esc')

    def _connect_workers(self):
        p = self.preview_controller
        p.loaded.connect(self.video_loaded)
        p.frameReady.connect(self.frame_ready)
        p.detectionReady.connect(self.canvas.set_detections)
        p.adaptiveReady.connect(self.adaptive_preview_ready)
        p.diagnosticsCleared.connect(self.clear_preview_diagnostics)
        p.diagnosticError.connect(self.adaptive_preview_error)
        p.error.connect(self.preview_error)
        p.idle.connect(self.finish_close)
        c = self.conversion_controller
        c.progress.connect(self.update_progress)
        c.finished.connect(self.conversion_finished)
        c.error.connect(self.conversion_error)
        c.idle.connect(self.conversion_idle)

    def refresh(self):
        self.sidebar.refresh(self.settings, self.canvas.selection)
        self.sidebar.set_coordinate_context(self.calibration)
        enabled = self.info is not None and not self._converting and not self._loading
        self.export_action.setEnabled(enabled)
        self.sidebar.auto_place.setEnabled(enabled and self.image is not None)
        self.sidebar.setEnabled(not self._converting and not self._loading)
        self.open_action.setEnabled(not self._converting)
        self.calibration_tools.setEnabled(enabled)
        self.canvas.editing_enabled = enabled
        for widget in [self.timeline, self.play_button, self.frame_spin, self.start_spin, self.end_spin, *self.navigation_buttons]:
            widget.setEnabled(enabled)
        self.output_edit.setEnabled(not self._converting)
        self.output_browse.setEnabled(not self.binding_output and not self._converting)
        self.partial_button.setVisible(self._converting)
        self.cancel_button.setVisible(self._converting)
        self.partial_action.setEnabled(self._converting)
        self.cancel_action.setEnabled(self._converting)
        self.undo_action.setEnabled(not self._converting and self.undo_stack.canUndo())
        self.redo_action.setEnabled(not self._converting and self.undo_stack.canRedo())
        if self.info:
            self.start_spin.setValue(self.settings.startframe)
            self.end_spin.setValue(self.settings.endframe if self.settings.endframe >= 0 else self.info.frame_count-1)
            self.timeline.range_start = min(self.start_spin.value(), self.info.frame_count-1)
            self.timeline.range_end = min(self.end_spin.value(), self.info.frame_count-1)
            self.timeline.update()
        self.selection_changed()

    def restore_settings(self, settings):
        # Cancel before replacing models: cancellation must not restore an older
        # snapshot recursively while the new model is being attached.
        self._before_edit = None
        self.canvas.cancel_editing()
        self.preview_controller.invalidate_diagnostics()
        self.settings = copy.deepcopy(settings)
        selected = set(self.canvas.selection)
        if self.info:
            self.calibration = Calibration(self.settings, self.info.width, self.info.height)
            self.canvas.set_calibration(self.calibration)
            self.canvas.selection = {i for i in selected if i < len(self.settings.keys_pos)}
            self.canvas.update()
        self.refresh()
        self.classify_timer.start()

    def invalidate_preview(self):
        self.preview_controller.invalidate_diagnostics()
        self.classify_timer.start()

    def clear_preview_diagnostics(self):
        self.canvas.clear_diagnostics()
        self.sidebar.adaptive_status.clear()

    def adaptive_preview_ready(self, diagnostics):
        if self._closing or self._converting or self.settings.detection_mode != 'adaptive':
            return
        self.canvas.set_adaptive(diagnostics)
        count = len(diagnostics.observations.candidates)
        self.sidebar.adaptive_status.setText(f'Spatial preview: {count} upcoming bar candidates. Export uses temporal tracking.')

    def adaptive_preview_error(self, message):
        self.canvas.clear_diagnostics()
        if not self._closing and self.settings.detection_mode == 'adaptive':
            self.sidebar.adaptive_status.setText('Adaptive preview: '+message)

    def apply_changes(self, updates, label='Change settings'):
        if self._converting:
            return False
        before = copy.deepcopy(self.settings)
        after = copy.deepcopy(self.settings)
        for name, value in updates.items():
            setattr(after, name, copy.deepcopy(value))
        try:
            validate_settings(after)
        except ValueError as exc:
            self.show_error(str(exc))
            self.refresh()
            return False
        if before != after:
            self.undo_stack.push(SettingsCommand(self, before, after, label))
        return True

    def begin_edit(self):
        self.pause()
        self._before_edit = copy.deepcopy(self.settings)
        self.preview_controller.invalidate_diagnostics()

    def finish_edit(self, label='Adjust pins'):
        if self._before_edit is None:
            return
        before, self._before_edit = self._before_edit, None
        after = copy.deepcopy(self.settings)
        if before != after:
            self.undo_stack.push(SettingsCommand(self, before, after, label))
        self.classify_timer.start()

    def cancel_edit(self):
        if self._before_edit is not None:
            before, self._before_edit = self._before_edit, None
            self.restore_settings(before)

    def transform(self, action, value):
        editable = self.canvas.editable_selection
        if self.calibration is None or not editable or self._converting:
            return
        self.begin_edit()
        anchor = ['center', 'first', 'last'][self.anchor.currentIndex()]
        try:
            if action == 'scale':
                self.calibration.scale_x(editable, value, anchor)
            elif action == 'rotate':
                self.calibration.rotate(editable, value, anchor)
            else:
                self.calibration.align(editable, value)
        except ValueError as exc:
            self.cancel_edit()
            self.show_error(str(exc))
            return
        self.canvas.update()
        self.finish_edit('Adjust selection '+action)

    def selection_changed(self):
        selected = sorted(self.canvas.selection)
        editable = sorted(self.canvas.editable_selection)
        locked_count = len(self.canvas.locked)
        if selected:
            lo, hi = self.settings.first_midi+selected[0], self.settings.first_midi+selected[-1]
            suffix = f' · {locked_count} locked' if locked_count else ''
            self.selection_label.setText(f'{len(selected)} selected · MIDI {lo}–{hi}{suffix}')
        elif locked_count:
            self.selection_label.setText(f'{locked_count} locked · Select pins · Ctrl adds · Shift selects range')
        else:
            self.selection_label.setText('Select pins · Ctrl adds · Shift selects range')
        self.sidebar.selection = set(selected)
        self.sidebar.refresh_color()
        for control in (self.x_spin, self.y_spin, self.span_spin):
            control.setEnabled(bool(editable) and not self._converting)
            control.blockSignals(True)
        if editable and self.calibration:
            x, y = self.calibration.point(editable[0])
            positions = [self.calibration.point(i)[0] for i in editable]
            span = max(positions)-min(positions)
            self.x_spin.setValue(x)
            self.y_spin.setValue(y)
            self.span_spin.setValue(span)
            self.span_spin.setEnabled(span > 0 and not self._converting)
        for control in (self.x_spin, self.y_spin, self.span_spin):
            control.blockSignals(False)

    def select_row(self, black):
        if self.calibration is None or self._converting:
            return
        self.canvas.select_row(black)

    def move_coordinate(self, axis, value):
        editable = self.canvas.editable_selection
        if self.calibration is None or not editable or self._converting:
            return
        x, y = self.calibration.point(min(editable))
        self.begin_edit()
        self.calibration.move(editable, value-x if axis == 'x' else 0, value-y if axis == 'y' else 0)
        self.finish_edit('Move selection '+axis)

    def change_span(self):
        editable = self.canvas.editable_selection
        if self.calibration is None or len(editable) < 2:
            return
        positions = [self.calibration.point(i)[0] for i in editable]
        span = max(positions)-min(positions)
        if span > 0:
            self.transform('scale', self.span_spin.value()/span)

    def auto_place_pins(self):
        if self.image is None or self.calibration is None or self._loading or self._converting or self._closing:
            return
        if self.canvas.locked:
            self.statusBar().showMessage('Unlock pins before replacing the keyboard layout.')
            return
        self.pause()
        keyboard = detect_keyboard(self.image)
        if keyboard is None:
            self.statusBar().showMessage('No clear keyboard found. Try a frame with the full keyboard in view.')
            return

        positions = []
        for point in keyboard.points:
            x, y = self.calibration.from_source(*point)
            positions.append([x - self.settings.xoffset_whitekeys, y - self.settings.yoffset_whitekeys])
        updates = dict(keys_pos=positions, keys_pos_cnt=len(positions),
                       first_note=keyboard.first_note, octave=keyboard.base_octave)
        if not self.apply_changes(updates, 'Auto-place pins'):
            return
        first = self.settings.first_midi
        self.statusBar().showMessage(f'Placed {len(positions)} pins (MIDI {first}–{first + len(positions) - 1}). '
                                     'Check the base octave. Ctrl+Z to undo.')

    def rebuild(self):
        if self.calibration is None:
            return
        self.begin_edit()
        self.calibration.rebuild()
        self.canvas.selection.clear()
        self.canvas.locked.clear()
        self.finish_edit('Rebuild keyboard layout')

    def choose_video(self):
        name, _ = QFileDialog.getOpenFileName(self, 'Open piano video', str(ROOT/'data/videos'),
            'Video files (*.mp4 *.mkv *.avi *.webm *.mpg *.mpeg *.mov *.m4v);;All files (*)')
        if name:
            self.open_video(Path(name))

    def open_video(self, source):
        self._before_edit = None
        self.canvas.cancel_editing()
        if self._converting or not self.confirm_unsaved():
            return
        self.pause()
        self._loading = True
        self.statusBar().showMessage(f'Loading {source}…')
        self.preview_controller.open(Path(source))
        self.refresh()

    def video_loaded(self, info):
        self._before_edit = None
        self.canvas.cancel_editing()
        different = self.source is not None and self.source != Path(info.path)
        if different:
            self.settings = copy.deepcopy(self._base_settings)
            self.calibration_path = None
        self.info, self.source, self._loading = info, Path(info.path), True
        self.image = None
        self.canvas.clear_frame()
        self.calibration = Calibration(self.settings, info.width, info.height)
        if not self.settings.keys_pos:
            self.calibration.rebuild()
        self.calibration.set_reference(self.calibration.reference_width, self.calibration.reference_height)
        self.canvas.set_calibration(self.calibration)
        self.canvas.selection.clear()
        self.canvas.locked.clear()
        self.undo_stack.clear()
        self.video_label.setText(f'{self.source.name} · {info.width} × {info.height} · {info.fps:.3f} fps · {info.frame_count} frames')
        self.setWindowTitle(self.source.name+' — Video to MIDI[*]')
        if not self.binding_output:
            self.output_path = ROOT/'data/midi'/(self.source.stem+'.mid')
            self.output_edit.setText(str(self.output_path))
            self._custom_output = False
        for widget in (self.timeline, self.frame_spin):
            widget.blockSignals(True)
            widget.setRange(0, info.frame_count-1)
            widget.blockSignals(False)
        for widget in (self.start_spin, self.end_spin):
            widget.setRange(0, max(info.frame_count-1, self.settings.startframe, self.settings.endframe))
        self.canvas.fit_video()
        self.refresh()
        self._requested_frame = min(max(self.settings.startframe, 0), info.frame_count-1)
        self.preview_controller.seek(self._requested_frame)
        self.statusBar().showMessage('Reading the initial video frame…')

    def frame_ready(self, index, image):
        was_loading = self._loading
        self._loading = False
        self.frame_index, self.image = index, image
        self.canvas.set_frame(index, image)
        for widget in (self.timeline, self.frame_spin):
            widget.blockSignals(True)
            widget.setValue(index)
            widget.blockSignals(False)
        seconds = index/self.info.fps
        self.time_label.setText(f'{int(seconds//60):02}:{seconds%60:06.3f}')
        if was_loading:
            self.refresh()
            self.statusBar().showMessage('Video ready. Choose Auto-place pins on a clear frame or drag the pins manually.')
        if not self._converting and not self.classify_timer.isActive():
            self.classify_timer.start()

    def classify_preview(self):
        if self.calibration is not None and self.image is not None and not self._converting and not self._closing:
            self.preview_controller.classify(self.calibration)

    def seek(self, index):
        if self.info is not None and not self._converting and not self._loading:
            self._requested_frame = min(max(int(index), 0), self.info.frame_count-1)
            self.preview_controller.seek(self._requested_frame)

    def step_frame(self, delta):
        self.pause()
        self.seek(self._requested_frame+delta)

    def toggle_play(self):
        if self.play_timer.isActive():
            self.pause()
        elif self.info is not None and not self._converting and not self._loading:
            self._play_origin = time.monotonic()
            self._play_start = self.frame_index if self.frame_index < self.info.frame_count-1 else 0
            self._play_requested = -1
            self.play_timer.start()
            self.play_button.setText('Pause')
            self.play_button.setIcon(self.style().standardIcon(QStyle.SP_MediaPause))

    def pause(self):
        if hasattr(self, 'play_timer'):
            self.play_timer.stop()
            self.play_button.setText('Play')
            self.play_button.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))

    def play_tick(self):
        index = min(self._play_start+int((time.monotonic()-self._play_origin)*self.info.fps), self.info.frame_count-1)
        if index != self._play_requested:
            self._play_requested = index
            self.seek(index)
        if index == self.info.frame_count-1:
            self.pause()

    def choose_calibration(self):
        if self._converting or not self.confirm_unsaved():
            return
        if self.source:
            default_path = find_video_config(self.source) or default_video_config_path(self.source)
            default = str(default_path if default_path.exists() else default_path.parent)
        else:
            configs_dir = ROOT / 'data/videos/configs'
            default = str(self.config_path or (configs_dir if configs_dir.is_dir() else ROOT/'video2midi/.v2m.ini'))
        name, _ = QFileDialog.getOpenFileName(self, 'Load calibration', default, 'Calibration (*.ini);;All files (*)')
        if name:
            try:
                loaded = load_settings(name)
                self.restore_settings(loaded)
                if self.calibration is not None and not self.settings.keys_pos:
                    self.calibration.rebuild()
                    self.restore_settings(self.settings)
                self.undo_stack.clear()
                self.calibration_path = Path(name)
                self.statusBar().showMessage(f'Loaded calibration: {name}')
            except (ValueError, OSError) as exc:
                self.show_error(str(exc))

    def save_calibration(self, save_as=False):
        self.commit_focused_edit()
        target = self.calibration_path or (default_video_config_path(self.source) if self.source else self.config_path)
        if save_as or target is None:
            fallback = target or ROOT / 'data/videos/configs/calibration.ini'
            name, _ = QFileDialog.getSaveFileName(self, 'Save calibration', str(fallback), 'Calibration (*.ini)')
            if not name:
                return False
            target = Path(name)
        try:
            save_settings(target, self.settings)
        except (ValueError, OSError) as exc:
            self.show_error(str(exc))
            return False
        self.undo_stack.setClean()
        self.calibration_path = target
        self.statusBar().showMessage(f'Saved calibration: {target}')
        return True

    def confirm_unsaved(self):
        self.commit_focused_edit()
        if self.undo_stack.isClean():
            return True
        answer = QMessageBox.question(self, 'Save calibration?', 'Save the calibration changes before continuing?',
                                      QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if answer == QMessageBox.Cancel:
            return False
        return self.save_calibration() if answer == QMessageBox.Save else True

    def pick_color(self):
        if self.image is not None:
            self.pause()
            self.canvas.eyedropper = True
            self.canvas.setFocus()
            self.statusBar().showMessage('Click a source-video pixel to sample its color. Escape cancels.')

    def color_picked(self, color):
        self.sidebar.color_value('keyp_colors', list(color))
        self.statusBar().showMessage('Color sampled from the displayed source frame.')

    def capture_reference(self, all_pins=False):
        if self.image is None or self.calibration is None:
            return
        values = copy.deepcopy(self.settings.keyp_colors_alternate)
        indices = range(len(self.settings.keys_pos)) if all_pins else self.canvas.selection
        for index in indices:
            x, y = self.calibration.pixel(index)
            if x >= 0 and y >= 0:
                values[index] = [int(v) for v in self.image[y, x][::-1]]
        self.apply_changes({'keyp_colors_alternate': values}, 'Capture reference colors')

    def change_reference(self):
        if self.calibration is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle('Legacy calibration coordinate size')
        form = QFormLayout(dialog)
        text = QLabel('Use the original calibration window size for older profiles. This changes sampling coordinates, not the preview size.')
        text.setWordWrap(True)
        form.addRow(text)
        width, height = QSpinBox(), QSpinBox()
        for control, value in [(width, self.calibration.reference_width), (height, self.calibration.reference_height)]:
            control.setRange(1, 32768)
            control.setValue(value)
        form.addRow('Reference width', width)
        form.addRow('Reference height', height)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.Accepted:
            self.apply_changes({'calibration_width': width.value(), 'calibration_height': height.value()}, 'Change coordinate size')

    def change_output(self):
        if not self.binding_output and self.output_edit.text().strip():
            path = Path(self.output_edit.text().strip()).expanduser().resolve()
            if path != self.output_path:
                self.output_path, self._custom_output = path, True

    def choose_output(self):
        name, _ = QFileDialog.getSaveFileName(self, 'MIDI output', str(self.output_path or ROOT/'data/midi/output.mid'), 'MIDI (*.mid *.midi)')
        if name:
            self.output_edit.setText(name)
            self.change_output()

    def start_conversion(self):
        if self.info is None or self._converting or self._loading or self._closing or self.conversion_controller.is_running:
            return
        self.pause()
        self.commit_focused_edit()
        self.change_output()
        try:
            validate_settings(self.settings)
            if not 0 <= self.settings.startframe < self.info.frame_count:
                raise ValueError('Start frame is outside the video. Set a valid conversion range.')
            if self.settings.endframe >= 0 and self.settings.endframe < self.settings.startframe:
                raise ValueError('The end frame must be at or after the start frame.')
            if self.output_path is None or self.output_path.resolve() == self.source.resolve():
                raise ValueError('Choose a MIDI output path different from the source video.')
            candidates = [self.output_path]
            if self.settings.save_to_disk_per_channel:
                candidates += [self.output_path.with_name(self.output_path.stem+f'_channel_{i}'+self.output_path.suffix) for i in range(1, 17)]
            existing = [p for p in candidates if p.exists()]
            if existing and self._custom_output:
                answer = QMessageBox.question(self, 'Replace MIDI outputs?', 'Replace these files?\n'+'\n'.join(str(p) for p in existing), QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if answer != QMessageBox.Yes:
                    return
            request = ConversionRequest(self.source, self.output_path, copy.deepcopy(self.settings), self._custom_output)
            self.exit_code = 1
            self._pending_result = self._pending_error = None
            self._converting = True
            self.preview_controller.invalidate_diagnostics()
            self.progress.setValue(0)
            self.folder_button.hide()
            self.refresh()
            self.statusBar().showMessage('Converting every frame. Space stops and saves partial output; Escape cancels.')
            self.conversion_controller.start(request)
        except (ValueError, OSError, RuntimeError) as exc:
            self._converting = False
            self.refresh()
            self.show_error(str(exc))

    def commit_focused_edit(self):
        widget = self.focusWidget()
        if widget is not None and widget is not self.canvas:
            widget.clearFocus()

    def update_progress(self, done, total):
        percentage = round(done*100/max(total, 1))
        self.progress.setValue(min(99, percentage) if done < total else percentage)
        self.progress.setFormat(f'{done} / {total} frames · %p%')

    def conversion_finished(self, result):
        self._pending_result = result
        if not self.conversion_controller.is_running:
            self.conversion_idle()

    def conversion_error(self, message):
        self._pending_error = message
        if not self.conversion_controller.is_running:
            self.conversion_idle()

    def conversion_idle(self):
        result, error = self._pending_result, self._pending_error
        self._pending_result = self._pending_error = None
        self._converting = False
        self.refresh()
        if self._closing:
            self.finish_close()
            return
        if error:
            self.show_error(error)
        elif result is not None:
            self.complete_conversion(result)

    def complete_conversion(self, result):
        self.statusBar().showMessage(result.message)
        if result.status in ('saved', 'partial'):
            self.exit_code = 0
            # Keep the requested stem for repeat exports; the engine reports
            # the numbered aggregate/channel paths in the result and status.
            self.folder_button.show()
            print(result.message, flush=True)
            for output in result.outputs:
                print(f'Generated: {output}', flush=True)
            if self.settings.autoclose:
                self.close()
        elif result.status == 'empty':
            self.show_error('No notes were detected. Check the pins, color map, sensitivity and frame range.')

    def preview_error(self, message):
        self._loading = False
        self.pause()
        self.refresh()
        if not self._closing:
            self.show_error(message)

    def show_error(self, message):
        self.statusBar().showMessage(message)
        QMessageBox.warning(self, 'Video to MIDI', message)

    def open_output_folder(self):
        if self.output_path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output_path.parent)))

    def show_shortcuts(self):
        QMessageBox.information(self, 'Shortcuts', SHORTCUTS_HTML)

    def closeEvent(self, event):
        if self._allow_close:
            event.accept()
            return
        if not self._closing:
            if self._converting and QMessageBox.question(self, 'Cancel conversion?', 'Cancel the running conversion and close?', QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                event.ignore()
                return
            if not self.confirm_unsaved():
                event.ignore()
                return
            self._closing = True
            self.pause()
            self.classify_timer.stop()
            self.conversion_controller.stop('cancel')
            self.preview_controller.shutdown()
            self.conversion_controller.shutdown()
        if not self.preview_controller.is_running and not self.conversion_controller.is_running:
            self._allow_close = True
            event.accept()
        else:
            event.ignore()

    def finish_close(self):
        if self._closing and not self.preview_controller.is_running and not self.conversion_controller.is_running:
            self._allow_close = True
            self.close()
