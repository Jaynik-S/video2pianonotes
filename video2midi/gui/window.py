"""The desktop session: Obsidian Swiss UI and undo on the UI thread, decoding in workers."""

from __future__ import annotations

import copy
import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QFont, QKeySequence, QUndoCommand, QUndoStack
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox, QProgressBar,
    QPushButton, QSpinBox, QSplitter, QStackedLayout, QToolButton,
    QVBoxLayout, QWidget,
)

from video2midi.auto_calibration import detect_keyboard
from video2midi.calibration import Calibration
from video2midi.engine import ConversionRequest
from video2midi.prefs import VideoSettings
from video2midi.settings import (
    default_video_config_path, find_video_config, is_shared_default_config,
    load_settings, save_settings, validate_settings,
)
from .preview import VideoPreview
from .settings_panel import SettingsPanel, commit_on_edit
from .workers import ConversionController, PreviewController
from .theme import (
    ACCENT, APP_NAME, BG_CANVAS, BG_CHROME, BG_PANEL, BORDER_HAIRLINE,
    INK_DISABLED, INK_MUTED, INK_PRIMARY, INK_SECONDARY, app_icon,
    apply_app_theme, enable_dark_titlebar, logo_pixmap, mono_font, svg_icon,
    ui_font,
)
from .widgets import EmptyStateOverlay, RangeSlider

ROOT = Path(__file__).resolve().parents[2]
VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.avi', '.webm', '.mpg', '.mpeg', '.mov', '.m4v'}

SHORTCUTS_HTML = f"""
<style>
  body {{ color: {INK_PRIMARY}; }}
  h4 {{ margin: 10px 0 4px 0; color: {ACCENT}; font-size: 11px; text-transform: uppercase; letter-spacing: 0.08em; }}
  table {{ border-collapse: collapse; }}
  td {{ padding: 2px 14px 2px 0; color: {INK_SECONDARY}; }}
  td.k {{ font-weight: 600; white-space: nowrap; color: {INK_PRIMARY}; }}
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
                or other.when - self.when > .35):
            return False
        self.after, self.when = other.after, other.when
        return True

    def undo(self):
        self.window.restore_settings(self.before)

    def redo(self):
        self.window.restore_settings(self.after)


def _format_time_short(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    mins = int(seconds // 60)
    rem = seconds - mins * 60
    return f'{mins:02d}:{rem:04.1f}'


class MainWindow(QMainWindow):
    def __init__(self, source=None, config_path=None, output_path=None, settings=None, *, octave_override=None):
        super().__init__()
        app = QApplication.instance()
        if app is not None and not app.styleSheet():
            apply_app_theme(app)
        self.setWindowIcon(app_icon())
        self.setAcceptDrops(True)

        self.settings = (
            copy.deepcopy(settings) if settings is not None
            else load_settings(config_path) if config_path
            else VideoSettings()
        )
        if octave_override == 'auto':
            self.settings.auto_octave = True
        elif octave_override is not None:
            self.settings.octave = int(octave_override)
            self.settings.auto_octave = False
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
        self._dwm_applied = False
        self._saved_panel_width = 262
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
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.setInterval(4500)
        self._toast_timer.timeout.connect(self._hide_toast)

        self.refresh()
        self.undo_stack.cleanChanged.connect(self.update_modified)
        self.setWindowTitle(f'{APP_NAME}[*]')
        self.resize(1280, 800)
        self.setMinimumSize(900, 600)
        if source:
            QTimer.singleShot(0, lambda: self.open_video(Path(source)))

    def showEvent(self, event):
        super().showEvent(event)
        if not self._dwm_applied:
            self._dwm_applied = True
            enable_dark_titlebar(self)

    def action(self, title, callback, shortcut=None, canvas_only=False):
        action = QAction(title, self)
        action.triggered.connect(callback)
        if shortcut:
            action.setShortcuts(
                [QKeySequence(x) for x in shortcut] if isinstance(shortcut, list)
                else [QKeySequence(shortcut)]
            )
        if canvas_only:
            action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            self.canvas.addAction(action)
        else:
            self.addAction(action)
        return action

    def update_modified(self, clean):
        self.setWindowModified(not clean)

    # ------------------------------------------------------------------
    # UI Construction (Obsidian Swiss Nocturne + Collapsible Accordion)
    # ------------------------------------------------------------------
    def _build_ui(self):
        # Global actions & shortcuts
        self.open_action = self.action('Open video…', self.choose_video, 'Ctrl+O')
        self.load_cal_action = self.action('Load calibration…', self.choose_calibration, ['Ctrl+Shift+O', 'F3'])
        self.save_cal_action = self.action('Save calibration', self.save_calibration, ['Ctrl+S', 'F2'])
        self.save_cal_as_action = self.action('Save calibration as…', lambda: self.save_calibration(True), 'Ctrl+Shift+S')
        self.export_action = self.action('Export MIDI', self.start_conversion, 'Ctrl+Return')
        self.shortcuts_action = self.action('Shortcuts', self.show_shortcuts, 'F1')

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

        # Keep QStatusBar hidden visually while preserving statusBar().showMessage / currentMessage
        self.statusBar().setVisible(False)
        self.statusBar().messageChanged.connect(self._on_status_message)

        central = QWidget(self)
        central.setStyleSheet(f'background-color: {BG_CHROME};')
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)

        # 1. Top Chrome Bar (36px)
        central_layout.addWidget(self._build_top_bar())

        # 2. Main Split Workspace (Canvas stage + Right 262px Accordion Panel)
        self.stage_widget = QWidget(central)
        self.stage_widget.setStyleSheet(f'background-color: {BG_CANVAS};')
        self.stage_stack = QStackedLayout(self.stage_widget)
        self.stage_stack.setContentsMargins(0, 0, 0, 0)

        self.empty_overlay = EmptyStateOverlay(self.stage_widget)
        self.empty_overlay.openVideoRequested.connect(self.choose_video)
        self.empty_overlay.loadCalibrationRequested.connect(self.choose_calibration)
        self.empty_overlay.shortcutsRequested.connect(self.show_shortcuts)

        self.stage_stack.addWidget(self.empty_overlay)
        self.stage_stack.addWidget(self.canvas)
        self.stage_stack.setCurrentWidget(self.empty_overlay)

        # Floating transient status toast over canvas (non-intrusive)
        self.toast_label = QLabel(self.stage_widget)
        self.toast_label.setFont(ui_font(11))
        self.toast_label.setStyleSheet(
            f'background-color: rgba(16, 16, 18, 228); color: {INK_SECONDARY}; '
            f'border: 1px solid {BORDER_HAIRLINE}; border-radius: 4px; padding: 5px 10px;'
        )
        self.toast_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.toast_label.hide()

        # Right collapsible accordion sidebar
        self.sidebar = SettingsPanel(central)
        self.sidebar.setMinimumWidth(262)
        self.sidebar.setMaximumWidth(420)
        self.sidebar.changeRequested.connect(self.apply_changes)
        self.sidebar.auto_place.clicked.connect(self.auto_place_pins)
        self.sidebar.rebuildRequested.connect(self.rebuild)
        self.sidebar.captureRequested.connect(self.capture_reference)
        self.sidebar.pickRequested.connect(self.pick_color)
        self.sidebar.referenceRequested.connect(self.change_reference)
        self.sidebar.loadCalibrationRequested.connect(self.choose_calibration)
        self.sidebar.saveCalibrationRequested.connect(self.save_calibration)
        self.sidebar.shortcutsRequested.connect(self.show_shortcuts)
        self.sidebar.selectAllRequested.connect(self.canvas.select_all)
        self.sidebar.selectRowRequested.connect(self.select_row)
        self.sidebar.lockRequested.connect(self.canvas.lock_selection)
        self.sidebar.unlockRequested.connect(self.canvas.unlock_selection)
        self.sidebar.transformRequested.connect(self.transform)

        # Bind exposed controls from sidebar so existing API & tests remain intact
        self.selection_label = self.sidebar.selection_label
        self.calibration_tools = self.sidebar.calibration_tools
        self.step = self.sidebar.step
        self.step.valueChanged.connect(lambda v: setattr(self.canvas, 'step_size', v))
        self.anchor = self.sidebar.anchor
        self.anchor.currentIndexChanged.connect(
            lambda i: setattr(self.canvas, 'anchor', ['center', 'first', 'last'][i])
        )
        self.x_spin = self.sidebar.x_spin
        self.y_spin = self.sidebar.y_spin
        self.span_spin = self.sidebar.span_spin
        commit_on_edit(self.x_spin, lambda: self.move_coordinate('x', self.x_spin.value()))
        commit_on_edit(self.y_spin, lambda: self.move_coordinate('y', self.y_spin.value()))
        commit_on_edit(self.span_spin, self.change_span)

        self.output_edit = self.sidebar.output_edit
        self.output_edit.setText(str(self.output_path or ''))
        self.output_edit.setReadOnly(self.binding_output)
        self.output_edit.editingFinished.connect(self.change_output)
        self.output_browse = self.sidebar.output_browse
        self.output_browse.setEnabled(not self.binding_output)
        self.output_browse.clicked.connect(self.choose_output)

        self.splitter = QSplitter(Qt.Horizontal, central)
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.stage_widget)
        self.splitter.addWidget(self.sidebar)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([1018, 262])
        central_layout.addWidget(self.splitter, 1)

        # 3. Slim Conversion Progress Strip (revealed during/after export)
        central_layout.addWidget(self._build_conversion_bar())

        # 4. Bottom Transport & Range Bar (52px)
        central_layout.addWidget(self._build_transport_bar())

        self.setCentralWidget(central)

        # Canvas signals
        self.canvas.selectionChanged.connect(self.selection_changed)
        self.canvas.lockChanged.connect(self.selection_changed)
        self.canvas.editStarted.connect(self.begin_edit)
        self.canvas.editFinished.connect(self.finish_edit)
        self.canvas.editCancelled.connect(self.cancel_edit)
        self.canvas.colorPicked.connect(self.color_picked)
        self.canvas.stepRequested.connect(self.step_frame)
        self.canvas.playRequested.connect(self.toggle_play)
        self.canvas.startRequested.connect(self.start_conversion)
        self.canvas.setStartRequested.connect(
            lambda: self.apply_changes({'startframe': self.frame_index}, 'Set start frame')
        )
        self.canvas.setEndRequested.connect(
            lambda: self.apply_changes({'endframe': self.frame_index}, 'Set end frame')
        )
        self.canvas.undoRequested.connect(self.undo_stack.undo)
        self.canvas.redoRequested.connect(self.undo_stack.redo)
        self.canvas.zoomChanged.connect(self._update_zoom_toggle)
        if hasattr(self.canvas, 'geometryChanged'):
            self.canvas.geometryChanged.connect(self.invalidate_preview)

        self.partial_action = self.action(
            'Stop and save partial', lambda: self.conversion_controller.stop('partial'), 'Space'
        )
        self.cancel_action = self.action(
            'Cancel conversion', lambda: self.conversion_controller.stop('cancel'), 'Esc'
        )

        # Compatibility reference for video_label
        self.video_label = QLabel()

    def _build_top_bar(self) -> QWidget:
        bar = QWidget(self)
        bar.setObjectName('TopBar')
        bar.setFixedHeight(36)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(6)

        # Play-to-Keys mark
        mark = QLabel(bar)
        mark.setFixedSize(18, 18)
        mark.setAlignment(Qt.AlignCenter)
        mark.setPixmap(logo_pixmap(18, with_tile=False, dpr=2.0))
        layout.addWidget(mark)

        # Clickable session / file menu button
        self.file_menu = QMenu(bar)
        self.file_menu.addAction(self.open_action)
        self.file_menu.addSeparator()
        self.file_menu.addAction(self.load_cal_action)
        self.file_menu.addAction(self.save_cal_action)
        self.file_menu.addAction(self.save_cal_as_action)
        self.file_menu.addSeparator()
        self.file_menu.addAction(self.undo_action)
        self.file_menu.addAction(self.redo_action)
        self.file_menu.addSeparator()
        self.file_menu.addAction(self.shortcuts_action)

        self.session_button = QToolButton(bar)
        self.session_button.setObjectName('SessionButton')
        self.session_button.setFont(ui_font(12, QFont.DemiBold))
        self.session_button.setText(APP_NAME)
        self.session_button.setPopupMode(QToolButton.InstantPopup)
        self.session_button.setMenu(self.file_menu)
        self.session_button.setCursor(Qt.PointingHandCursor)
        self.session_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        layout.addWidget(self.session_button)

        self.session_chevron = QLabel(bar)
        self.session_chevron.setPixmap(svg_icon('chevron-down', INK_MUTED, 11).pixmap(11, 11))
        self.session_chevron.hide()
        layout.addWidget(self.session_chevron)

        self.topbar_meta = QLabel('·  No video open', bar)
        self.topbar_meta.setFont(ui_font(12))
        self.topbar_meta.setStyleSheet(f'color: {INK_MUTED};')
        layout.addWidget(self.topbar_meta)

        self.topbar_mode_badge = QLabel('', bar)
        self.topbar_mode_badge.setFont(ui_font(11.5))
        self.topbar_mode_badge.setStyleSheet(f'color: {INK_MUTED};')
        self.topbar_mode_badge.hide()
        layout.addWidget(self.topbar_mode_badge)

        layout.addStretch(1)

        # Right cluster: Undo, Panel toggle, Export MIDI
        self.undo_button = QToolButton(bar)
        self.undo_button.setIcon(svg_icon('undo', INK_SECONDARY, 15, INK_DISABLED, INK_PRIMARY))
        self.undo_button.setIconSize(QSize(15, 15))
        self.undo_button.setFixedSize(28, 26)
        self.undo_button.setCursor(Qt.PointingHandCursor)
        self.undo_button.setToolTip('Undo (Ctrl+Z)')
        self.undo_button.clicked.connect(self.undo_action.trigger)
        layout.addWidget(self.undo_button)

        self.panel_toggle_button = QToolButton(bar)
        self.panel_toggle_button.setIcon(svg_icon('panel-right', INK_MUTED, 15, INK_DISABLED, INK_PRIMARY))
        self.panel_toggle_button.setIconSize(QSize(15, 15))
        self.panel_toggle_button.setFixedSize(28, 26)
        self.panel_toggle_button.setCheckable(True)
        self.panel_toggle_button.setChecked(True)
        self.panel_toggle_button.setCursor(Qt.PointingHandCursor)
        self.panel_toggle_button.setToolTip('Toggle inspector panel')
        self.panel_toggle_button.toggled.connect(self.toggle_right_panel)
        layout.addWidget(self.panel_toggle_button)

        self.export_button = QPushButton('  Export MIDI', bar)
        self.export_button.setObjectName('ExportButton')
        self.export_button.setIcon(svg_icon('export', ACCENT, 14, INK_DISABLED, ACCENT))
        self.export_button.setIconSize(QSize(14, 14))
        self.export_button.setFont(ui_font(12, QFont.DemiBold))
        self.export_button.setCursor(Qt.PointingHandCursor)
        self.export_button.setToolTip('Export MIDI (Ctrl+Enter or Q)')
        self.export_button.clicked.connect(self.export_action.trigger)
        layout.addWidget(self.export_button)

        return bar

    def _build_conversion_bar(self) -> QWidget:
        self.conversion_bar = QWidget(self)
        self.conversion_bar.setObjectName('ConversionBar')
        self.conversion_bar.setFixedHeight(36)
        layout = QHBoxLayout(self.conversion_bar)
        layout.setContentsMargins(14, 0, 14, 0)
        layout.setSpacing(10)

        self.progress = QProgressBar(self.conversion_bar)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        layout.addWidget(self.progress, 1)

        self.export_done_label = QLabel('', self.conversion_bar)
        self.export_done_label.setFont(ui_font(11.5))
        self.export_done_label.setStyleSheet(f'color: {INK_SECONDARY};')
        self.export_done_label.hide()
        layout.addWidget(self.export_done_label, 1)

        self.partial_button = QPushButton('Stop && save partial (Space)', self.conversion_bar)
        self.partial_button.setProperty('accent', True)
        self.partial_button.setCursor(Qt.PointingHandCursor)
        self.partial_button.clicked.connect(lambda: self.conversion_controller.stop('partial'))
        layout.addWidget(self.partial_button)

        self.cancel_button = QPushButton('Cancel (Esc)', self.conversion_bar)
        self.cancel_button.setCursor(Qt.PointingHandCursor)
        self.cancel_button.clicked.connect(lambda: self.conversion_controller.stop('cancel'))
        layout.addWidget(self.cancel_button)

        self.folder_button = QPushButton('Open output folder', self.conversion_bar)
        self.folder_button.setProperty('accent', True)
        self.folder_button.setCursor(Qt.PointingHandCursor)
        self.folder_button.clicked.connect(self.open_output_folder)
        self.folder_button.hide()
        layout.addWidget(self.folder_button)

        self.dismiss_export_button = QToolButton(self.conversion_bar)
        self.dismiss_export_button.setIcon(svg_icon('close', INK_MUTED, 12, INK_DISABLED, INK_PRIMARY))
        self.dismiss_export_button.setIconSize(QSize(12, 12))
        self.dismiss_export_button.setFixedSize(22, 22)
        self.dismiss_export_button.setCursor(Qt.PointingHandCursor)
        self.dismiss_export_button.clicked.connect(self._dismiss_conversion_bar)
        self.dismiss_export_button.hide()
        layout.addWidget(self.dismiss_export_button)

        self.conversion_bar.hide()
        return self.conversion_bar

    def _build_transport_bar(self) -> QWidget:
        bar = QWidget(self)
        bar.setObjectName('TransportBar')
        bar.setFixedHeight(52)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 0, 14, 0)
        layout.setSpacing(14)

        # Left: bare Play/Pause icon + tabular timecode
        self.play_button = QToolButton(bar)
        self.play_button.setIcon(svg_icon('play', INK_PRIMARY, 14, INK_DISABLED))
        self.play_button.setIconSize(QSize(14, 14))
        self.play_button.setFixedSize(26, 26)
        self.play_button.setCursor(Qt.PointingHandCursor)
        self.play_button.setToolTip('Play / Pause (Space)')
        self.play_button.clicked.connect(self.toggle_play)
        layout.addWidget(self.play_button)

        self.time_label = QLabel('00:00.0 / 00:00.0', bar)
        self.time_label.setFont(mono_font(11.5))
        self.time_label.setStyleSheet(f'color: {INK_MUTED};')
        self.time_label.setMinimumWidth(116)
        layout.addWidget(self.time_label)

        # Center: In/Out/Frame quiet caption above RangeSlider
        center = QVBoxLayout()
        center.setContentsMargins(0, 5, 0, 5)
        center.setSpacing(1)

        self.range_caption = QPushButton('', bar)
        self.range_caption.setFont(mono_font(10.5))
        self.range_caption.setCursor(Qt.PointingHandCursor)
        self.range_caption.setStyleSheet(
            f'QPushButton {{ color: {INK_MUTED}; padding: 0px 4px; background: transparent; }}'
            f'QPushButton:hover {{ color: {INK_PRIMARY}; background: transparent; }}'
            f'QPushButton:disabled {{ color: {INK_DISABLED}; }}'
        )
        self.range_caption.setToolTip('Click to edit Frame, Start (In), and End (Out) directly')
        self.range_caption.clicked.connect(self.open_range_dialog)
        center.addWidget(self.range_caption, 0, Qt.AlignHCenter)

        self.timeline = RangeSlider(bar)
        self.timeline.setEnabled(False)
        self.timeline.sliderPressed.connect(self.pause)
        self.timeline.valueChanged.connect(self.seek)
        center.addWidget(self.timeline)
        layout.addLayout(center, 1)

        # Right: Fit / 100% zoom toggle + Overflow menu
        self.zoom_toggle_button = QPushButton('Fit', bar)
        self.zoom_toggle_button.setFont(mono_font(11))
        self.zoom_toggle_button.setCursor(Qt.PointingHandCursor)
        self.zoom_toggle_button.setToolTip('Toggle Fit / 100% zoom (Alt+Wheel to zoom)')
        self.zoom_toggle_button.setFixedWidth(44)
        self.zoom_toggle_button.clicked.connect(self.toggle_zoom)
        layout.addWidget(self.zoom_toggle_button)

        # Overflow menu & direct Frame/In/Out dialog
        self._build_range_dialog()
        self.transport_menu = QMenu(bar)
        self.navigation_buttons = []
        for label, delta in [
            ('First frame\tHome', -2**31),
            ('−100 frames\tPgDn', -100),
            ('−1 frame\t,', -1),
            ('+1 frame\t.', 1),
            ('+100 frames\tPgUp', 100),
            ('Last frame\tEnd', 2**31),
        ]:
            act = QAction(label, self)
            act.triggered.connect(lambda checked=False, d=delta: self.step_frame(d))
            self.transport_menu.addAction(act)
            self.navigation_buttons.append(act)

        self.transport_menu.addSeparator()
        act_set_in = QAction('Set In to current frame\tS', self)
        act_set_in.triggered.connect(lambda: self.apply_changes({'startframe': self.frame_index}, 'Set start frame'))
        self.transport_menu.addAction(act_set_in)
        self.navigation_buttons.append(act_set_in)

        act_set_out = QAction('Set Out to current frame\tE', self)
        act_set_out.triggered.connect(lambda: self.apply_changes({'endframe': self.frame_index}, 'Set end frame'))
        self.transport_menu.addAction(act_set_out)
        self.navigation_buttons.append(act_set_out)

        act_edit_range = QAction('Edit Frame / In / Out…', self)
        act_edit_range.triggered.connect(self.open_range_dialog)
        self.transport_menu.addAction(act_edit_range)
        self.navigation_buttons.append(act_edit_range)

        self.transport_menu.addSeparator()
        act_fit = QAction('Fit to canvas', self)
        act_fit.triggered.connect(self.canvas.fit_video)
        self.transport_menu.addAction(act_fit)
        self.navigation_buttons.append(act_fit)

        act_actual = QAction('Actual size (100%)', self)
        act_actual.triggered.connect(lambda: self.canvas.set_zoom_native(1.0))
        self.transport_menu.addAction(act_actual)
        self.navigation_buttons.append(act_actual)

        self.transport_menu.addSeparator()
        self.transport_menu.addAction(self.shortcuts_action)

        self.transport_more_button = QToolButton(bar)
        self.transport_more_button.setIcon(svg_icon('more', INK_MUTED, 15, INK_DISABLED, INK_PRIMARY))
        self.transport_more_button.setIconSize(QSize(15, 15))
        self.transport_more_button.setFixedSize(26, 26)
        self.transport_more_button.setPopupMode(QToolButton.InstantPopup)
        self.transport_more_button.setMenu(self.transport_menu)
        self.transport_more_button.setCursor(Qt.PointingHandCursor)
        self.transport_more_button.setToolTip('Frame navigation & range controls')
        layout.addWidget(self.transport_more_button)

        return bar

    def _build_range_dialog(self):
        self.range_dialog = QDialog(self)
        self.range_dialog.setWindowTitle('Frame & Conversion Range')
        self.range_dialog.setMinimumWidth(280)
        form = QFormLayout(self.range_dialog)
        form.setContentsMargins(16, 14, 16, 14)
        form.setSpacing(10)

        self.frame_spin = QSpinBox(self.range_dialog)
        self.frame_spin.setKeyboardTracking(False)
        self.frame_spin.valueChanged.connect(self.seek)
        form.addRow('Current frame (0-based)', self.frame_spin)

        self.start_spin = QSpinBox(self.range_dialog)
        self.start_spin.setKeyboardTracking(False)
        self.start_spin.editingFinished.connect(
            lambda: self.apply_changes({'startframe': self.start_spin.value()}, 'Set start frame')
        )
        form.addRow('In / Start frame', self.start_spin)

        self.end_spin = QSpinBox(self.range_dialog)
        self.end_spin.setKeyboardTracking(False)
        self.end_spin.editingFinished.connect(
            lambda: self.apply_changes({'endframe': self.end_spin.value()}, 'Set end frame')
        )
        form.addRow('Out / End frame (inclusive)', self.end_spin)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.range_dialog.close)
        form.addRow(buttons)

    def open_range_dialog(self):
        if self.info is None:
            return
        enable_dark_titlebar(self.range_dialog)
        self.range_dialog.show()
        self.range_dialog.raise_()
        self.range_dialog.activateWindow()

    def toggle_right_panel(self, visible: bool):
        if not visible:
            sizes = self.splitter.sizes()
            if len(sizes) == 2 and sizes[1] > 0:
                self._saved_panel_width = sizes[1]
            self.sidebar.hide()
        else:
            self.sidebar.show()
            total = max(self.splitter.width(), 900)
            w = max(236, min(420, self._saved_panel_width))
            self.splitter.setSizes([max(320, total - w), w])

    def toggle_zoom(self):
        if self.info is None:
            return
        if self.canvas.is_native_zoom:
            self.canvas.fit_video()
        else:
            self.canvas.set_zoom_native(1.0)

    def _update_zoom_toggle(self):
        if self.canvas.is_native_zoom:
            self.zoom_toggle_button.setText('100%')
        elif abs(self.canvas.zoom - 1.0) < 0.01:
            self.zoom_toggle_button.setText('Fit')
        else:
            self.zoom_toggle_button.setText(f'{int(round(self.canvas.zoom * 100))}%')

    def _dismiss_conversion_bar(self):
        self.folder_button.hide()
        self.export_done_label.hide()
        self.dismiss_export_button.hide()
        self.conversion_bar.hide()

    def _on_status_message(self, message: str):
        if not message or self.info is None:
            self._hide_toast()
            return
        self.toast_label.setText(message)
        self.toast_label.adjustSize()
        self._position_toast()
        self.toast_label.show()
        self.toast_label.raise_()
        self._toast_timer.start()

    def _hide_toast(self):
        self.toast_label.hide()

    def _position_toast(self):
        if self.toast_label.isVisible() or self.toast_label.text():
            x = 16
            y = max(12, self.stage_widget.height() - self.toast_label.height() - 14)
            self.toast_label.move(x, y)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_toast()

    # ------------------------------------------------------------------
    # Drag-and-drop video or calibration .ini onto window
    # ------------------------------------------------------------------
    def _dropped_local_path(self, event) -> Path | None:
        mime = event.mimeData()
        if not mime.hasUrls():
            return None
        for url in mime.urls():
            if url.isLocalFile():
                path = Path(url.toLocalFile())
                if path.suffix.lower() in VIDEO_EXTENSIONS or path.suffix.lower() == '.ini':
                    return path
        return None

    def dragEnterEvent(self, event):
        if self._dropped_local_path(event) is not None:
            self.empty_overlay.set_drag_active(True)
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragLeaveEvent(self, event):
        self.empty_overlay.set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.empty_overlay.set_drag_active(False)
        path = self._dropped_local_path(event)
        if path is None:
            return super().dropEvent(event)
        event.acceptProposedAction()
        if path.suffix.lower() == '.ini':
            self._load_calibration_file(path)
        else:
            self.open_video(path)

    # ------------------------------------------------------------------
    # Worker wiring & state synchronization
    # ------------------------------------------------------------------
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

    def _update_topbar_state(self):
        if self.source is None:
            self.session_button.setText(APP_NAME)
            self.session_chevron.hide()
            self.topbar_meta.setText('·  No video open')
            self.topbar_mode_badge.hide()
        else:
            self.session_button.setText(self.source.name)
            self.session_chevron.show()
            self.topbar_meta.setText(f'—  {APP_NAME}  ·')
            mode_label = 'Adaptive' if self.settings.detection_mode == 'adaptive' else 'Legacy'
            self.topbar_mode_badge.setText(mode_label)
            self.topbar_mode_badge.show()

    def _update_transport_labels(self):
        if self.info is None:
            self.time_label.setText('00:00.0 / 00:00.0')
            self.range_caption.setText('')
            self.range_caption.setEnabled(False)
            return
        cur_sec = self.frame_index / max(self.info.fps, 1e-6)
        tot_sec = max(0, self.info.frame_count - 1) / max(self.info.fps, 1e-6)
        self.time_label.setText(
            f'<span style="color:{INK_PRIMARY};font-weight:500;">{_format_time_short(cur_sec)}</span>'
            f' <span style="color:{INK_MUTED};">/ {_format_time_short(tot_sec)}</span>'
        )
        start = self.start_spin.value()
        end = self.end_spin.value()
        self.range_caption.setText(f'In {start} – Out {end} · Frame {self.frame_index}')
        self.range_caption.setEnabled(not self._converting and not self._loading)

    def refresh(self):
        self.sidebar.refresh(self.settings, self.canvas.selection)
        self.sidebar.set_coordinate_context(self.calibration)
        enabled = self.info is not None and not self._converting and not self._loading
        self.export_action.setEnabled(enabled)
        self.export_button.setEnabled(enabled)
        self.sidebar.auto_place.setEnabled(enabled and self.image is not None)
        self.sidebar.auto_place_inline.setEnabled(enabled and self.image is not None)
        self.sidebar.setEnabled(not self._converting and not self._loading)
        self.open_action.setEnabled(not self._converting)
        self.calibration_tools.setEnabled(enabled)
        self.canvas.editing_enabled = enabled
        for widget in [
            self.timeline, self.play_button, self.zoom_toggle_button,
            self.frame_spin, self.start_spin, self.end_spin, *self.navigation_buttons,
        ]:
            widget.setEnabled(enabled)
        self.output_edit.setEnabled(not self._converting)
        self.output_browse.setEnabled(not self.binding_output and not self._converting)
        self.partial_button.setVisible(self._converting)
        self.cancel_button.setVisible(self._converting)
        self.progress.setVisible(self._converting)
        self.partial_action.setEnabled(self._converting)
        self.cancel_action.setEnabled(self._converting)
        if self._converting:
            self.export_done_label.hide()
            self.folder_button.hide()
            self.dismiss_export_button.hide()
            self.conversion_bar.show()
        elif not self.folder_button.isVisible():
            self.conversion_bar.hide()
        can_undo = not self._converting and self.undo_stack.canUndo()
        can_redo = not self._converting and self.undo_stack.canRedo()
        self.undo_action.setEnabled(can_undo)
        self.undo_button.setEnabled(can_undo)
        self.redo_action.setEnabled(can_redo)
        if self.info:
            self.start_spin.blockSignals(True)
            self.end_spin.blockSignals(True)
            self.start_spin.setValue(self.settings.startframe)
            self.end_spin.setValue(
                self.settings.endframe if self.settings.endframe >= 0 else self.info.frame_count - 1
            )
            self.start_spin.blockSignals(False)
            self.end_spin.blockSignals(False)
            self.timeline.range_start = min(self.start_spin.value(), self.info.frame_count - 1)
            self.timeline.range_end = min(self.end_spin.value(), self.info.frame_count - 1)
            self.timeline.update()
        self._update_topbar_state()
        self._update_transport_labels()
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
        self.sidebar.set_adaptive_diagnostics(None)

    def adaptive_preview_ready(self, diagnostics):
        if self._closing or self._converting or self.settings.detection_mode != 'adaptive':
            return
        self.canvas.set_adaptive(diagnostics)
        self.sidebar.set_adaptive_diagnostics(diagnostics)

    def adaptive_preview_error(self, message):
        self.canvas.clear_diagnostics()
        if not self._closing and self.settings.detection_mode == 'adaptive':
            self.sidebar.set_adaptive_error(message)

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
        self.finish_edit('Adjust selection ' + action)

    def selection_changed(self):
        selected = sorted(self.canvas.selection)
        editable = sorted(self.canvas.editable_selection)
        locked_count = len(self.canvas.locked)
        if selected:
            lo, hi = self.settings.first_midi + selected[0], self.settings.first_midi + selected[-1]
            suffix = f' · {locked_count} locked' if locked_count else ''
            self.selection_label.setText(f'{len(selected)} selected · MIDI {lo}–{hi}{suffix}')
        elif locked_count:
            self.selection_label.setText(f'{locked_count} locked · Ctrl adds · Shift selects range')
        else:
            self.selection_label.setText('No pins selected')
        self.sidebar.selection = set(selected)
        self.sidebar.refresh_color()
        for control in (self.x_spin, self.y_spin, self.span_spin):
            control.setEnabled(bool(editable) and not self._converting)
            control.blockSignals(True)
        if editable and self.calibration:
            x, y = self.calibration.point(editable[0])
            positions = [self.calibration.point(i)[0] for i in editable]
            span = max(positions) - min(positions)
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
        self.calibration.move(editable, value - x if axis == 'x' else 0, value - y if axis == 'y' else 0)
        self.finish_edit('Move selection ' + axis)

    def change_span(self):
        editable = self.canvas.editable_selection
        if self.calibration is None or len(editable) < 2:
            return
        positions = [self.calibration.point(i)[0] for i in editable]
        span = max(positions) - min(positions)
        if span > 0:
            self.transform('scale', self.span_spin.value() / span)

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
        updates = dict(
            keys_pos=positions, keys_pos_cnt=len(positions),
            first_note=keyboard.first_note, octave=keyboard.base_octave,
            auto_octave=False,
        )
        if not self.apply_changes(updates, 'Auto-place pins'):
            return
        first = self.settings.first_midi
        self.statusBar().showMessage(
            f'Placed {len(positions)} pins (MIDI {first}–{first + len(positions) - 1}). '
            'Check the base octave. Ctrl+Z to undo.'
        )

    def rebuild(self):
        if self.calibration is None:
            return
        self.begin_edit()
        self.calibration.rebuild()
        self.canvas.selection.clear()
        self.canvas.locked.clear()
        self.finish_edit('Rebuild keyboard layout')

    def choose_video(self):
        name, _ = QFileDialog.getOpenFileName(
            self, 'Open piano video', str(ROOT / 'data/videos'),
            'Video files (*.mp4 *.mkv *.avi *.webm *.mpg *.mpeg *.mov *.m4v);;All files (*)',
        )
        if name:
            self.open_video(Path(name))

    def open_video(self, source):
        self._before_edit = None
        self.canvas.cancel_editing()
        if self._converting or not self.confirm_unsaved():
            return
        self.pause()
        self._loading = True
        self.statusBar().showMessage(f'Loading {Path(source).name}…')
        self.preview_controller.open(Path(source))
        self.refresh()

    def video_loaded(self, info):
        self._before_edit = None
        self.canvas.cancel_editing()
        was_empty = self.source is None
        different = self.source is not None and self.source != Path(info.path)
        if different:
            self.settings = copy.deepcopy(self._base_settings)
            self.calibration_path = None
        self.info, self.source, self._loading = info, Path(info.path), True
        self.image = None
        self.canvas.clear_frame()
        self.stage_stack.setCurrentWidget(self.canvas)
        if was_empty:
            self.sidebar.set_empty_state(False)
        self.calibration = Calibration(self.settings, info.width, info.height)
        if not self.settings.keys_pos:
            self.calibration.rebuild()
        self.calibration.set_reference(self.calibration.reference_width, self.calibration.reference_height)
        self.canvas.set_calibration(self.calibration)
        self.canvas.selection.clear()
        self.canvas.locked.clear()
        self.undo_stack.clear()
        self.video_label.setText(
            f'{self.source.name} · {info.width} × {info.height} · {info.fps:.3f} fps · {info.frame_count} frames'
        )
        self.setWindowTitle(f'{self.source.name} — {APP_NAME}[*]')
        if not self.binding_output:
            self.output_path = ROOT / 'data/midi' / (self.source.stem + '.mid')
            self.output_edit.setText(str(self.output_path))
            self._custom_output = False
        for widget in (self.timeline, self.frame_spin):
            widget.blockSignals(True)
            widget.setRange(0, info.frame_count - 1)
            widget.blockSignals(False)
        for widget in (self.start_spin, self.end_spin):
            widget.setRange(0, max(info.frame_count - 1, self.settings.startframe, self.settings.endframe))
        self.canvas.fit_video()
        self.refresh()
        self._requested_frame = min(max(self.settings.startframe, 0), info.frame_count - 1)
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
        self._update_transport_labels()
        if was_loading:
            self.refresh()
            self._hide_toast()
        if not self._converting and not self.classify_timer.isActive():
            self.classify_timer.start()

    def classify_preview(self):
        if self.calibration is not None and self.image is not None and not self._converting and not self._closing:
            self.preview_controller.classify(self.calibration)

    def seek(self, index):
        if self.info is not None and not self._converting and not self._loading:
            self._requested_frame = min(max(int(index), 0), self.info.frame_count - 1)
            self.preview_controller.seek(self._requested_frame)

    def step_frame(self, delta):
        self.pause()
        self.seek(self._requested_frame + delta)

    def toggle_play(self):
        if self.play_timer.isActive():
            self.pause()
        elif self.info is not None and not self._converting and not self._loading:
            self._play_origin = time.monotonic()
            self._play_start = self.frame_index if self.frame_index < self.info.frame_count - 1 else 0
            self._play_requested = -1
            self.play_timer.start()
            self.play_button.setIcon(svg_icon('pause', INK_PRIMARY, 14, INK_DISABLED))

    def pause(self):
        if hasattr(self, 'play_timer'):
            self.play_timer.stop()
            self.play_button.setIcon(svg_icon('play', INK_PRIMARY, 14, INK_DISABLED))

    def play_tick(self):
        index = min(
            self._play_start + int((time.monotonic() - self._play_origin) * self.info.fps),
            self.info.frame_count - 1,
        )
        if index != self._play_requested:
            self._play_requested = index
            self.seek(index)
        if index == self.info.frame_count - 1:
            self.pause()

    def _load_calibration_file(self, path: Path):
        if self._converting or not self.confirm_unsaved():
            return
        try:
            loaded = load_settings(path)
            self.restore_settings(loaded)
            if self.calibration is not None and not self.settings.keys_pos:
                self.calibration.rebuild()
                self.restore_settings(self.settings)
            self.undo_stack.clear()
            self.calibration_path = Path(path)
            self.statusBar().showMessage(f'Loaded calibration: {Path(path).name}')
        except (ValueError, OSError) as exc:
            self.show_error(str(exc))

    def choose_calibration(self):
        if self._converting or not self.confirm_unsaved():
            return
        if self.source:
            default_path = find_video_config(self.source) or default_video_config_path(self.source)
            default = str(default_path if default_path.exists() else default_path.parent)
        else:
            configs_dir = ROOT / 'data/videos/configs'
            default = str(self.config_path or (configs_dir if configs_dir.is_dir() else ROOT / 'video2midi/.v2m.ini'))
        name, _ = QFileDialog.getOpenFileName(self, 'Load calibration', default, 'Calibration (*.ini);;All files (*)')
        if name:
            self._load_calibration_file(Path(name))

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
        self.statusBar().showMessage(f'Saved calibration: {target.name}')
        return True

    def confirm_unsaved(self):
        self.commit_focused_edit()
        if self.undo_stack.isClean():
            return True
        answer = QMessageBox.question(
            self, 'Save calibration?', 'Save the calibration changes before continuing?',
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save,
        )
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
        enable_dark_titlebar(dialog)
        form = QFormLayout(dialog)
        text = QLabel(
            'Use the original calibration window size for older profiles. '
            'This changes sampling coordinates, not the preview size.'
        )
        text.setWordWrap(True)
        text.setStyleSheet(f'color: {INK_SECONDARY};')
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
            self.apply_changes(
                {'calibration_width': width.value(), 'calibration_height': height.value()},
                'Change coordinate size',
            )

    def change_output(self):
        if not self.binding_output and self.output_edit.text().strip():
            raw = self.output_edit.text().strip()
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute() and len(candidate.parts) == 1 and self.output_path is not None:
                path = (self.output_path.parent / candidate).resolve()
            else:
                path = candidate.resolve()
            if path != self.output_path:
                self.output_path, self._custom_output = path, True

    def choose_output(self):
        name, _ = QFileDialog.getSaveFileName(
            self, 'MIDI output', str(self.output_path or ROOT / 'data/midi/output.mid'), 'MIDI (*.mid *.midi)'
        )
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
                candidates += [
                    self.output_path.with_name(self.output_path.stem + f'_channel_{i}' + self.output_path.suffix)
                    for i in range(1, 17)
                ]
            existing = [p for p in candidates if p.exists()]
            if existing and self._custom_output:
                answer = QMessageBox.question(
                    self, 'Replace MIDI outputs?',
                    'Replace these files?\n' + '\n'.join(str(p) for p in existing),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    return
            request = ConversionRequest(self.source, self.output_path, copy.deepcopy(self.settings), self._custom_output)
            self.exit_code = 1
            self._pending_result = self._pending_error = None
            self._converting = True
            self.preview_controller.invalidate_diagnostics()
            self.progress.setValue(0)
            self.folder_button.hide()
            self.export_done_label.hide()
            self.dismiss_export_button.hide()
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
        percentage = round(done * 100 / max(total, 1))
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
        if result.octave is not None and result.octave_source in ('auto', 'fallback'):
            self.settings.octave = result.octave
            self.sidebar.refresh(self.settings, self.canvas.selection)
            if result.octave_source == 'auto':
                target_cfg = self.calibration_path or (
                    self.config_path if self.config_path and self.config_path.exists() else None
                )
                if (
                    target_cfg is not None
                    and not is_shared_default_config(target_cfg)
                    and self.undo_stack.isClean()
                ):
                    try:
                        save_settings(target_cfg, self.settings)
                        print(f'Saved auto-detected base octave {result.octave} to {target_cfg}', flush=True)
                    except (ValueError, OSError) as exc:
                        print(f'Warning: could not save auto-detected base octave to {target_cfg}: {exc}', flush=True)
        self.statusBar().showMessage(result.message)
        if result.status in ('saved', 'partial'):
            self.exit_code = 0
            # Keep the requested stem for repeat exports; the engine reports
            # the numbered aggregate/channel paths in the result and status.
            self.export_done_label.setText(result.message)
            self.export_done_label.show()
            self.folder_button.show()
            self.dismiss_export_button.show()
            self.conversion_bar.show()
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
        QMessageBox.warning(self, APP_NAME, message)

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
            if self._converting and QMessageBox.question(
                self, 'Cancel conversion?', 'Cancel the running conversion and close?',
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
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
