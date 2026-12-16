"""Native controls for a session; edits are applied by the window's undo stack."""

from __future__ import annotations

import copy

from PySide6.QtCore import Signal, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QFormLayout, QGroupBox, QSpinBox, QDoubleSpinBox,
    QCheckBox, QComboBox, QPushButton, QLineEdit, QToolButton, QColorDialog,
    QHBoxLayout, QLabel,
)

from video2midi.prefs import WHITE_NOTES


def commit_on_edit(widget, callback):
    """Commit deliberate changes, keeping unedited saved float precision intact."""
    widget.setProperty('pendingEdit', False)
    widget.valueChanged.connect(lambda value: widget.setProperty('pendingEdit', True))
    def finish():
        if widget.property('pendingEdit'):
            widget.setProperty('pendingEdit', False)
            callback()
    widget.editingFinished.connect(finish)


class SettingsPanel(QWidget):
    changeRequested = Signal(object, str)
    rebuildRequested = Signal()
    captureRequested = Signal(bool)
    pickRequested = Signal()
    referenceRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings = None
        self.controls = {}
        self.palette_index = 0
        self.content_layout = QVBoxLayout(self)
        self.content_layout.setContentsMargins(12, 12, 12, 12)
        self.content_layout.setSpacing(12)
        keyboard = self.group('Keyboard')
        self.auto_place = QPushButton('Auto-place pins')
        self.auto_place.setToolTip('Find the keyboard in this frame and set the pins, first key and base octave. '
                                   'Use Ctrl+Z to undo.')
        keyboard.addRow(self.auto_place)
        self.combo(keyboard, 'first_note', 'First key', 'CDEFGAB', values=WHITE_NOTES)
        self.spin(keyboard, 'octave', 'Base octave', 0, 7)
        self.spin(keyboard, 'keys_pos_cnt', 'Pin count', 1, 144)
        rebuild = QPushButton('Rebuild pin layout')
        rebuild.setToolTip('Generate a fresh keyboard pattern. Existing adjustments can be restored with Undo.')
        rebuild.clicked.connect(self.rebuildRequested)
        keyboard.addRow(rebuild)

        detection = self.group('Detection')
        self.combo(detection, 'detection_mode', 'Engine',
                   ['Adaptive (falling bars)', 'Legacy (Synthesia)'], values=['adaptive', 'legacy'])
        self.spin(detection, 'keyp_delta', 'Sensitivity', 0, 255)
        self.palette_tolerance_label = detection.labelForField(self.controls['keyp_delta'][0])
        sensitivity = self.spin(detection, 'adaptive_sensitivity', 'Adaptive sensitivity', .000001, 10000, 6)
        sensitivity.setToolTip('Greater values admit weaker contrast. Detects bar presence independently of the color map.')
        self.adaptive_status = QLabel()
        self.adaptive_status.setWordWrap(True)
        detection.addRow(self.adaptive_status)
        self.palette = QComboBox()
        self.palette.setMinimumContentsLength(12)
        self.palette.currentIndexChanged.connect(self.select_color)
        detection.addRow('Color map', self.palette)
        row = QHBoxLayout()
        self.color_button = QPushButton('Edit color')
        self.color_button.clicked.connect(self.edit_color)
        self.pick_button = QPushButton('Pick from video')
        self.pick_button.clicked.connect(self.pickRequested)
        row.addWidget(self.color_button)
        row.addWidget(self.pick_button)
        detection.addRow(row)
        self.channel = QSpinBox()
        self.channel.setRange(1, 16)
        commit_on_edit(self.channel, lambda: self.color_value('keyp_colors_channel', self.channel.value()-1))
        detection.addRow('MIDI channel', self.channel)
        disable = QPushButton('Disable selected color')
        disable.clicked.connect(lambda: self.color_value('keyp_colors', [0, 0, 0]))
        detection.addRow(disable)

        adaptive = self.group('Adaptive analysis', collapsed=True)
        for name, label in [('strike_y', 'Strike / field end (px)'),
                            ('analysis_top', 'Analysis top (px)'), ('analysis_bottom', 'Analysis bottom (px)')]:
            control = self.spin(adaptive, name, label, -1, 1000000, 3)
            control.setSpecialValueText('Auto')

        output = self.group('Output')
        self.spin(output, 'tempo', 'Tempo (BPM)', 1, 10000)
        self.check(output, 'autoclose', 'Close after successful export')

        pattern = self.group('Layout tools', collapsed=True)
        self.spin(pattern, 'whitekey_width', 'White key spacing (px)', .01, 10000, 2)
        self.spin(pattern, 'yoffset_blackkeys', 'Pattern black row offset (px)', -10000, 10000, 2)
        self.spin(pattern, 'blackkey_relative_position', 'Pattern black key position', 0, 1, 3)
        self.spin(pattern, 'keys_angle', 'Pattern tilt (degrees)', -360, 360, 2,
                  read=lambda s: 90-s.keys_angle, write=lambda v: 90-v)
        reference = QPushButton('Legacy coordinate size…')
        reference.clicked.connect(self.referenceRequested)
        pattern.addRow(reference)

        advanced = self.group('Advanced detection', collapsed=True)
        self.check(advanced, 'use_percolor_delta', 'Use per-color sensitivity')
        self.color_delta = QDoubleSpinBox()
        self.color_delta.setRange(0, 255)
        commit_on_edit(self.color_delta, lambda: self.color_value('percolor_delta', self.color_delta.value()))
        advanced.addRow('Selected color sensitivity', self.color_delta)
        self.check(advanced, 'use_alternate_keys', 'Compare with unpressed reference colors')
        capture = QPushButton('Capture selected reference colors')
        capture.clicked.connect(lambda: self.captureRequested.emit(False))
        capture_all = QPushButton('Capture all reference colors')
        capture_all.clicked.connect(lambda: self.captureRequested.emit(True))
        self.reference_buttons = (capture, capture_all)
        advanced.addRow(capture)
        advanced.addRow(capture_all)
        self.reference_delta = QDoubleSpinBox()
        self.reference_delta.setRange(-255, 255)
        commit_on_edit(self.reference_delta, self.change_reference_delta)
        advanced.addRow('Selected pin sensitivity offset', self.reference_delta)
        self.check(advanced, 'use_sparks', 'Use spark samples')
        self.spin(advanced, 'keyp_spark_y_pos', 'Spark row offset (px)', -10000, 10000)
        self.spin(advanced, 'spark_height', 'Spark sample height (px)', 1, 1000)
        self.spark_delta = QDoubleSpinBox()
        self.spark_delta.setRange(-255, 255)
        commit_on_edit(self.spark_delta, lambda: self.color_value('keyp_colors_sparks_sensitivity', self.spark_delta.value()))
        advanced.addRow('Selected color spark threshold', self.spark_delta)
        self.check(advanced, 'rollcheck', 'Suppress neighboring key detections')
        self.combo(advanced, 'rollcheck_priority', 'Neighbor priority', ['Black keys', 'White keys'])

        midi = self.group('Advanced output', collapsed=True)
        self.spin(midi, 'minimal_duration', 'Minimum note duration (s)', 0, 60, 3)
        self.check(midi, 'ignore_minimal_duration', 'Discard shorter notes (otherwise lengthen)')
        self.check(midi, 'notes_overlap', 'Split held notes when channel changes')
        self.check(midi, 'sync_notes_start_pos', 'Align nearby note starts')
        self.spin(midi, 'sync_notes_start_pos_time_delta', 'Alignment tolerance (ms)', 0, 60000, 1,
                  read=lambda s: s.sync_notes_start_pos_time_delta*1000, write=lambda v: v/1000)
        self.combo(midi, 'snap_grid', 'Snap notes to grid', ['Off', '1/32 second'], values=[0, 32])
        self.combo(midi, 'midi_file_format', 'MIDI format', ['Type 0', 'Type 1', 'Type 2'])
        self.track = QLineEdit()
        self.track.editingFinished.connect(lambda: self.emit_change('miditrackname', self.track.text()))
        midi.addRow('Track name', self.track)
        self.program = QSpinBox()
        self.program.setRange(0, 127)
        commit_on_edit(self.program, lambda: self.color_value('keyp_colors_channel_prog', self.program.value()))
        midi.addRow('Selected color program (0–127)', self.program)
        self.check(midi, 'save_to_disk_per_channel', 'Export MIDI files per channel')
        self.split = QSpinBox()
        self.split.setRange(-1, 143)
        self.split.setSpecialValueText('Off')
        commit_on_edit(self.split, lambda: self.emit_change('split_key', self.split.value()))
        midi.addRow('Force channel split at pin index', self.split)
        self.check(midi, 'debug', 'Export debug frames to temporary folder')
        self.spin(midi, 'line_height', 'Overlay guide length (px)', 0, 2000)
        self.content_layout.addStretch()
        self.selection = set()

    def group(self, title, collapsed=False):
        box = QGroupBox(title) if not collapsed else QWidget()
        form = QFormLayout(box)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(8)
        if collapsed:
            toggle = QToolButton()
            toggle.setText(title)
            toggle.setCheckable(True)
            toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            toggle.setArrowType(Qt.RightArrow)
            toggle.toggled.connect(box.setVisible)
            toggle.toggled.connect(lambda checked: toggle.setArrowType(Qt.DownArrow if checked else Qt.RightArrow))
            self.content_layout.addWidget(toggle)
            box.hide()
        self.content_layout.addWidget(box)
        return form

    def emit_change(self, name, value):
        if self.settings is not None:
            self.changeRequested.emit({name: value}, name.replace('_', ' '))

    def spin(self, form, name, label, low, high, decimals=None, read=None, write=None):
        widget = QSpinBox() if decimals is None else QDoubleSpinBox()
        if decimals is not None:
            widget.setDecimals(decimals)
            widget.setSingleStep(10**(-min(decimals, 1)))
        widget.setRange(low, high)
        widget.setObjectName(name)
        widget.setKeyboardTracking(False)
        commit_on_edit(widget, lambda: self.emit_change(name, write(widget.value()) if write else widget.value()))
        self.controls[name] = (widget, read or (lambda s: getattr(s, name)))
        form.addRow(label, widget)
        return widget

    def check(self, form, name, label):
        widget = QCheckBox(label)
        widget.setObjectName(name)
        widget.toggled.connect(lambda checked: self.emit_change(name, checked))
        self.controls[name] = (widget, lambda s: bool(getattr(s, name)))
        form.addRow(widget)

    def combo(self, form, name, label, entries, values=None):
        widget = QComboBox()
        widget.setObjectName(name)
        values = values or list(range(len(entries)))
        for text, value in zip(entries, values):
            widget.addItem(text, value)
        widget.currentIndexChanged.connect(lambda index: self.emit_change(name, widget.itemData(index)))
        self.controls[name] = (widget, lambda s: widget.findData(getattr(s, name)))
        form.addRow(label, widget)

    def refresh(self, settings, selection=()):
        self.settings = settings
        self.selection = set(selection)
        for widget, read in self.controls.values():
            widget.blockSignals(True)
            value = read(settings)
            if isinstance(widget, QCheckBox):
                widget.setChecked(value)
            elif isinstance(widget, QComboBox):
                widget.setCurrentIndex(value)
            else:
                if widget.objectName() in ('strike_y', 'analysis_top', 'analysis_bottom', 'adaptive_sensitivity'):
                    widget.setRange(min(widget.minimum(), value), max(widget.maximum(), value))
                widget.setValue(value)
                widget.setProperty('pendingEdit', False)
            widget.blockSignals(False)
        self.track.blockSignals(True)
        self.track.setText(settings.miditrackname)
        self.track.blockSignals(False)
        self.split.setValue(settings.split_key)
        self.palette.blockSignals(True)
        self.palette.clear()
        for index, color in enumerate(settings.keyp_colors):
            swatch = QPixmap(18, 18)
            swatch.fill(QColor(*color))
            label = f'Color {index+1} · #{color[0]:02X}{color[1]:02X}{color[2]:02X}'
            self.palette.addItem(QIcon(swatch), label)
        self.palette_index = min(self.palette_index, len(settings.keyp_colors)-1)
        self.palette.setCurrentIndex(self.palette_index)
        self.palette.blockSignals(False)
        self.refresh_color()
        adaptive = settings.detection_mode == 'adaptive'
        self.adaptive_status.setVisible(adaptive)
        if not adaptive:
            self.adaptive_status.clear()
        for name in ('adaptive_sensitivity', 'strike_y', 'analysis_top', 'analysis_bottom'):
            self.controls[name][0].setEnabled(adaptive)
        for name in ('use_alternate_keys', 'use_sparks', 'rollcheck', 'notes_overlap'):
            self.controls[name][0].setEnabled(not adaptive)
        for control in self.reference_buttons:
            control.setEnabled(not adaptive)
        for name in ('keyp_spark_y_pos', 'spark_height'):
            self.controls[name][0].setEnabled(not adaptive and settings.use_sparks)
        self.spark_delta.setEnabled(not adaptive and settings.use_sparks)
        self.color_delta.setEnabled(settings.use_percolor_delta)
        self.controls['rollcheck_priority'][0].setEnabled(not adaptive and settings.rollcheck)
        self.controls['sync_notes_start_pos_time_delta'][0].setEnabled(settings.sync_notes_start_pos)
        self.reference_delta.setEnabled(not adaptive and settings.use_alternate_keys and bool(selection))
        self.palette_tolerance_label.setText('Channel color tolerance' if adaptive else 'Sensitivity')
        tolerance_tip = ('Optional color matching for stable MIDI channel assignment; bar presence uses Adaptive sensitivity.'
                         if adaptive else 'RGB color tolerance for legacy note detection.')
        for name in ('keyp_delta', 'use_percolor_delta'):
            self.controls[name][0].setToolTip(tolerance_tip)
        self.color_delta.setToolTip(tolerance_tip)

    def set_coordinate_context(self, calibration):
        size = (f'{calibration.reference_width} × {calibration.reference_height}' if calibration
                else 'the saved calibration reference size (source size when unset)')
        tip = f'Coordinates use reference-image pixels: {size}. Auto estimates this value from pin positions. '
        for name in ('strike_y', 'analysis_top', 'analysis_bottom'):
            self.controls[name][0].setToolTip(tip + (
                'Strike is the physical impact / end of the falling field; it may be above a keyboard bezel or white-key tops.'
                if name == 'strike_y' else 'The analysis band must be above the strike line.'))

    def select_color(self, index):
        if index >= 0:
            self.palette_index = index
            self.refresh_color()

    def refresh_color(self):
        s, i = self.settings, self.palette_index
        if s is None or not 0 <= i < len(s.keyp_colors):
            return
        self.palette.setToolTip('RGB: '+', '.join(str(value) for value in s.keyp_colors[i]))
        for widget, values in [(self.channel, s.keyp_colors_channel), (self.program, s.keyp_colors_channel_prog),
                               (self.color_delta, s.percolor_delta), (self.spark_delta, s.keyp_colors_sparks_sensitivity)]:
            widget.blockSignals(True)
            value = values[i] if i < len(values) else 0
            widget.setValue(value+1 if widget is self.channel else value)
            widget.blockSignals(False)
        self.reference_delta.blockSignals(True)
        index = min(self.selection) if self.selection else 0
        values = s.keyp_colors_alternate_sensitivity
        self.reference_delta.setValue(values[index] if index < len(values) else 0)
        self.reference_delta.blockSignals(False)
        self.reference_delta.setEnabled(s.detection_mode == 'legacy' and s.use_alternate_keys and bool(self.selection))

    def color_value(self, name, value):
        if self.settings is None:
            return
        values = copy.deepcopy(getattr(self.settings, name))
        while len(values) <= self.palette_index:
            values.append(0)
        values[self.palette_index] = value
        self.emit_change(name, values)

    def edit_color(self):
        if self.settings is None:
            return
        color = QColorDialog.getColor(QColor(*self.settings.keyp_colors[self.palette_index]), self, 'Key color')
        if color.isValid():
            self.color_value('keyp_colors', [color.red(), color.green(), color.blue()])

    def change_reference_delta(self):
        if self.settings is None or not self.selection:
            return
        values = copy.deepcopy(self.settings.keyp_colors_alternate_sensitivity)
        for index in self.selection:
            values[index] = self.reference_delta.value()
        self.emit_change('keyp_colors_alternate_sensitivity', values)
