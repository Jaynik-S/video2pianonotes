"""Collapsible Obsidian Swiss inspector panel; edits flow through the window's undo stack."""

from __future__ import annotations

import copy

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractSpinBox, QCheckBox, QColorDialog, QComboBox, QDialog,
    QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
    QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from video2midi.prefs import WHITE_NOTES
from .theme import (
    ACCENT, BG_FOOTER, BG_PANEL, BORDER_HAIRLINE, INK_DISABLED, INK_MUTED,
    INK_PRIMARY, INK_SECONDARY, PIN_INVALID, enable_dark_titlebar, mono_font,
    svg_icon, ui_font,
)
from .widgets import (
    AccordionSection, ColorMapRow, NeedleSlider, PathLineEdit,
    SwissComboBox, UnderlineModeToggle,
)

_NOTE_NAMES = ('C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B')
_PRIMARY_SLOTS = 6


def midi_note_name(pitch: int) -> str:
    return f'{_NOTE_NAMES[pitch % 12]}{pitch // 12 - 1}'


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
    loadCalibrationRequested = Signal()
    saveCalibrationRequested = Signal()
    shortcutsRequested = Signal()
    selectAllRequested = Signal()
    selectRowRequested = Signal(bool)
    lockRequested = Signal()
    unlockRequested = Signal()
    transformRequested = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('RightPanel')
        self.settings = None
        self.controls = {}
        self.palette_index = 0
        self.selection = set()
        self._has_video = False
        self._live_strike_y = None
        self._live_bar_count = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QScrollArea.NoFrame)

        self._content = QWidget()
        self._content.setStyleSheet(f'background-color: {BG_PANEL};')
        self.content_layout = QVBoxLayout(self._content)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(0)

        self._build_keyboard_section()
        self._build_detection_section()
        self._build_color_map_section()
        self._build_output_section()
        self.content_layout.addStretch(1)

        self.scroll.setWidget(self._content)
        outer.addWidget(self.scroll, 1)

        self._build_footer(outer)
        self._build_advanced_dialog()
        self.set_empty_state(True)

    # ------------------------------------------------------------------
    # Section 1: KEYBOARD
    # ------------------------------------------------------------------
    def _build_keyboard_section(self):
        self.keyboard_section = AccordionSection('Keyboard', expanded=False, top_hairline=False, parent=self._content)
        self.auto_place = QToolButton(self.keyboard_section.header)
        self.auto_place.setIcon(svg_icon('wand', INK_SECONDARY, 14, INK_DISABLED, ACCENT))
        self.auto_place.setIconSize(QSize(14, 14))
        self.auto_place.setFixedSize(22, 22)
        self.auto_place.setCursor(Qt.PointingHandCursor)
        self.auto_place.setToolTip(
            'Auto-place pins — Find the keyboard in this frame and set pins, first key, and base octave. '
            'Use Ctrl+Z to undo.'
        )
        self.keyboard_section.add_header_action(self.auto_place)

        body = self.keyboard_section.body_layout

        # Top quick actions
        top_actions = QHBoxLayout()
        top_actions.setContentsMargins(0, 0, 0, 0)
        top_actions.setSpacing(10)
        self.auto_place_inline = QPushButton('Auto-place', self.keyboard_section.body)
        self.auto_place_inline.setIcon(svg_icon('wand', ACCENT, 13, INK_DISABLED))
        self.auto_place_inline.setIconSize(QSize(13, 13))
        self.auto_place_inline.setProperty('accent', True)
        self.auto_place_inline.setCursor(Qt.PointingHandCursor)
        self.auto_place_inline.clicked.connect(self.auto_place.click)
        top_actions.addWidget(self.auto_place_inline)

        self.rebuild_button = QPushButton('Rebuild layout', self.keyboard_section.body)
        self.rebuild_button.setToolTip('Generate a fresh keyboard pattern. Existing adjustments can be restored with Undo.')
        self.rebuild_button.setCursor(Qt.PointingHandCursor)
        self.rebuild_button.clicked.connect(self.rebuildRequested)
        top_actions.addWidget(self.rebuild_button)
        top_actions.addStretch(1)
        body.addLayout(top_actions)

        # 2x2 keyboard setup grid
        setup_grid = QGridLayout()
        setup_grid.setContentsMargins(0, 0, 0, 0)
        setup_grid.setHorizontalSpacing(10)
        setup_grid.setVerticalSpacing(8)
        setup_grid.setColumnStretch(0, 1)
        setup_grid.setColumnStretch(1, 1)
        first_key = self._make_combo('first_note', list('CDEFGAB'), values=WHITE_NOTES)
        octave = self._make_spin('octave', 0, 7)
        octave.setAlignment(Qt.AlignRight)
        pin_count = self._make_spin('keys_pos_cnt', 1, 144)
        pin_count.setAlignment(Qt.AlignRight)
        self.step = QDoubleSpinBox()
        self.step.setDecimals(2)
        self.step.setRange(.01, 100)
        self.step.setValue(1)
        self.step.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.step.setAlignment(Qt.AlignRight)
        self.step.setMinimumWidth(0)
        self.step.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

        self._add_pair(setup_grid, 0, 0, 'Key', first_key)
        self._add_pair(setup_grid, 0, 1, 'Oct', octave)
        self._add_pair(setup_grid, 1, 0, 'Pins', pin_count)
        self._add_pair(setup_grid, 1, 1, 'Step', self.step)
        body.addLayout(setup_grid)

        self.auto_octave_check = self._make_check(body, 'auto_octave', 'Auto-detect base octave')
        self.auto_octave_check.setToolTip(
            'Automatically determine the base octave from detected notes (falls back to 3). '
            'Editing Oct switches to a manual override.'
        )

        # Selection status & tools
        self.selection_label = QLabel('No pins selected')
        self.selection_label.setFont(mono_font(10.5))
        self.selection_label.setStyleSheet(f'color: {INK_MUTED};')
        self.selection_label.setWordWrap(True)
        body.addWidget(self.selection_label)

        self.calibration_tools = QWidget()
        tools_layout = QVBoxLayout(self.calibration_tools)
        tools_layout.setContentsMargins(0, 0, 0, 0)
        tools_layout.setSpacing(5)

        sel_row = QHBoxLayout()
        sel_row.setContentsMargins(0, 0, 0, 0)
        sel_row.setSpacing(2)
        for label, cb in [
            ('All', self.selectAllRequested.emit),
            ('White', lambda: self.selectRowRequested.emit(False)),
            ('Black', lambda: self.selectRowRequested.emit(True)),
            ('Lock', self.lockRequested.emit),
            ('Unlock', self.unlockRequested.emit),
        ]:
            btn = QPushButton(label)
            btn.setFont(ui_font(11))
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet('padding: 2px 3px;')
            btn.clicked.connect(cb)
            sel_row.addWidget(btn)
        sel_row.addStretch(1)
        tools_layout.addLayout(sel_row)

        xform_row = QHBoxLayout()
        xform_row.setContentsMargins(0, 0, 0, 0)
        xform_row.setSpacing(2)
        for label, act, val in [
            ('Align Y', 'align', 'y'),
            ('Narrow', 'scale', .99),
            ('Wide', 'scale', 1.01),
            ('Rot−', 'rotate', -1),
            ('Rot+', 'rotate', 1),
        ]:
            btn = QPushButton(label)
            btn.setFont(ui_font(11))
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet('padding: 2px 3px;')
            btn.clicked.connect(lambda checked=False, a=act, v=val: self.transformRequested.emit(a, v))
            xform_row.addWidget(btn)
        xform_row.addStretch(1)
        tools_layout.addLayout(xform_row)

        anchor_row = QHBoxLayout()
        anchor_row.setContentsMargins(0, 0, 0, 0)
        anchor_row.setSpacing(8)
        anchor_lbl = QLabel('Anchor')
        anchor_lbl.setStyleSheet(f'color: {INK_MUTED}; font-size: 11px;')
        self.anchor = SwissComboBox()
        self.anchor.setMinimumWidth(0)
        self.anchor.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.anchor.addItems(['Center', 'First pin', 'Last pin'])
        anchor_row.addWidget(anchor_lbl)
        anchor_row.addWidget(self.anchor, 1)
        tools_layout.addLayout(anchor_row)

        coord_grid = QGridLayout()
        coord_grid.setContentsMargins(0, 0, 0, 0)
        coord_grid.setHorizontalSpacing(8)
        coord_grid.setVerticalSpacing(2)
        self.x_spin, self.y_spin, self.span_spin = QDoubleSpinBox(), QDoubleSpinBox(), QDoubleSpinBox()
        for col, (title, ctrl) in enumerate([('First X', self.x_spin), ('Y', self.y_spin), ('Span', self.span_spin)]):
            ctrl.setDecimals(2)
            ctrl.setRange(.01 if ctrl is self.span_spin else -100000, 100000)
            ctrl.setKeyboardTracking(False)
            ctrl.setButtonSymbols(QAbstractSpinBox.NoButtons)
            ctrl.setAlignment(Qt.AlignRight)
            ctrl.setMinimumWidth(0)
            ctrl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            lbl = QLabel(title)
            lbl.setStyleSheet(f'color: {INK_MUTED}; font-size: 10.5px;')
            coord_grid.addWidget(lbl, 0, col)
            coord_grid.addWidget(ctrl, 1, col)
            coord_grid.setColumnStretch(col, 1)
        tools_layout.addLayout(coord_grid)
        body.addWidget(self.calibration_tools)

        # Divider + pattern fields
        rule = QWidget()
        rule.setFixedHeight(1)
        rule.setStyleSheet(f'background-color: {BORDER_HAIRLINE};')
        body.addWidget(rule)

        pattern_grid = QGridLayout()
        pattern_grid.setContentsMargins(0, 0, 0, 0)
        pattern_grid.setHorizontalSpacing(10)
        pattern_grid.setVerticalSpacing(6)
        pattern_grid.setColumnStretch(0, 1)
        pattern_grid.setColumnStretch(1, 1)
        w_px = self._make_spin('whitekey_width', .01, 10000, 2)
        b_y = self._make_spin('yoffset_blackkeys', -10000, 10000, 2)
        b_pos = self._make_spin('blackkey_relative_position', 0, 1, 3)
        tilt = self._make_spin('keys_angle', -360, 360, 2, read=lambda s: 90 - s.keys_angle, write=lambda v: 90 - v)
        for sp in (w_px, b_y, b_pos, tilt):
            sp.setAlignment(Qt.AlignRight)
        self._add_pair(pattern_grid, 0, 0, 'W px', w_px)
        self._add_pair(pattern_grid, 0, 1, 'Blk Y', b_y)
        self._add_pair(pattern_grid, 1, 0, 'B pos', b_pos)
        self._add_pair(pattern_grid, 1, 1, 'Tilt', tilt)
        body.addLayout(pattern_grid)

        ref_btn = QPushButton('Legacy coordinate size…')
        ref_btn.setProperty('muted', True)
        ref_btn.setFont(ui_font(11))
        ref_btn.setCursor(Qt.PointingHandCursor)
        ref_btn.setStyleSheet('text-align: left; padding: 2px 0;')
        ref_btn.clicked.connect(self.referenceRequested)
        body.addWidget(ref_btn)

        self.content_layout.addWidget(self.keyboard_section)

    # ------------------------------------------------------------------
    # Section 2: DETECTION
    # ------------------------------------------------------------------
    def _build_detection_section(self):
        self.detection_section = AccordionSection('Detection', expanded=True, parent=self._content)
        body = self.detection_section.body_layout

        # Underline mode toggle + synced QComboBox('detection_mode') for compatibility
        self.mode_toggle = UnderlineModeToggle(self.detection_section.body)
        self.mode_toggle.modeChanged.connect(self._on_mode_toggle)
        body.addWidget(self.mode_toggle)

        self._mode_combo = self._make_combo(
            'detection_mode',
            ['Adaptive (falling bars)', 'Legacy (Synthesia)'],
            values=['adaptive', 'legacy'],
        )
        self._mode_combo.setParent(self.detection_section.body)
        self._mode_combo.hide()

        # Adaptive Sensitivity (needle slider + inline editable mono readout)
        sens_block = QVBoxLayout()
        sens_block.setContentsMargins(0, 2, 0, 0)
        sens_block.setSpacing(4)
        sens_header = QHBoxLayout()
        sens_header.setContentsMargins(0, 0, 0, 0)
        self.adaptive_sens_label = QLabel('Sensitivity')
        self.adaptive_sens_label.setStyleSheet(f'color: {INK_SECONDARY}; font-size: 11.5px;')
        self.adaptive_sens_spin = self._make_spin('adaptive_sensitivity', .000001, 10000, 3)
        self.adaptive_sens_spin.setProperty('inlineValue', True)
        self.adaptive_sens_spin.setAlignment(Qt.AlignRight)
        self.adaptive_sens_spin.setFixedWidth(74)
        self.adaptive_sens_spin.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.adaptive_sens_spin.setToolTip(
            'Greater values admit weaker contrast. Detects bar presence independently of the color map.'
        )
        sens_header.addWidget(self.adaptive_sens_label)
        sens_header.addStretch(1)
        sens_header.addWidget(self.adaptive_sens_spin)
        sens_block.addLayout(sens_header)

        self.adaptive_slider = NeedleSlider(minimum=0.1, maximum=4.0, value=1.0, log_scale=True)
        self.adaptive_slider.valueChanged.connect(self._on_adaptive_slider_moved)
        self.adaptive_slider.editingFinished.connect(self._on_adaptive_slider_committed)
        sens_block.addWidget(self.adaptive_slider)
        body.addLayout(sens_block)

        # Color tolerance / legacy sensitivity (needle slider + inline editable mono readout)
        tol_block = QVBoxLayout()
        tol_block.setContentsMargins(0, 2, 0, 0)
        tol_block.setSpacing(4)
        tol_header = QHBoxLayout()
        tol_header.setContentsMargins(0, 0, 0, 0)
        self.palette_tolerance_label = QLabel('Color tolerance')
        self.palette_tolerance_label.setStyleSheet(f'color: {INK_SECONDARY}; font-size: 11.5px;')
        self.delta_spin = self._make_spin('keyp_delta', 0, 255)
        self.delta_spin.setProperty('inlineValue', True)
        self.delta_spin.setAlignment(Qt.AlignRight)
        self.delta_spin.setFixedWidth(60)
        self.delta_spin.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        tol_header.addWidget(self.palette_tolerance_label)
        tol_header.addStretch(1)
        tol_header.addWidget(self.delta_spin)
        tol_block.addLayout(tol_header)

        self.delta_slider = NeedleSlider(minimum=0, maximum=255, value=30, power=0.55)
        self.delta_slider.valueChanged.connect(self._on_delta_slider_moved)
        self.delta_slider.editingFinished.connect(self._on_delta_slider_committed)
        tol_block.addWidget(self.delta_slider)
        body.addLayout(tol_block)

        # Strike / Region compact readout + collapsible inline editors
        region_row = QHBoxLayout()
        region_row.setContentsMargins(0, 2, 0, 0)
        region_lbl = QLabel('Strike / Region')
        region_lbl.setStyleSheet(f'color: {INK_MUTED}; font-size: 11.5px;')
        self.region_toggle = QPushButton('Auto')
        self.region_toggle.setFont(mono_font(11))
        self.region_toggle.setCursor(Qt.PointingHandCursor)
        self.region_toggle.setStyleSheet(
            f'QPushButton {{ color: {INK_SECONDARY}; padding: 1px 0; text-align: right; }}'
            f'QPushButton:hover {{ color: {ACCENT}; background: transparent; }}'
        )
        self.region_toggle.setToolTip('Click to edit Strike Y, Analysis top, and Analysis bottom')
        self.region_toggle.clicked.connect(self._toggle_region_editor)
        region_row.addWidget(region_lbl)
        region_row.addStretch(1)
        region_row.addWidget(self.region_toggle)
        body.addLayout(region_row)

        self.region_editor = QWidget()
        reg_grid = QGridLayout(self.region_editor)
        reg_grid.setContentsMargins(0, 2, 0, 2)
        reg_grid.setHorizontalSpacing(8)
        reg_grid.setVerticalSpacing(6)
        for row_idx, (name, label) in enumerate([
            ('strike_y', 'Strike Y (px)'),
            ('analysis_top', 'Analysis top'),
            ('analysis_bottom', 'Analysis bottom'),
        ]):
            ctrl = self._make_spin(name, -1, 1000000, 3)
            ctrl.setSpecialValueText('Auto')
            ctrl.setAlignment(Qt.AlignRight)
            lbl = QLabel(label)
            lbl.setStyleSheet(f'color: {INK_MUTED}; font-size: 11px;')
            reg_grid.addWidget(lbl, row_idx, 0)
            reg_grid.addWidget(ctrl, row_idx, 1)
        auto_reset = QPushButton('Reset to Auto')
        auto_reset.setProperty('muted', True)
        auto_reset.setFont(ui_font(10.5))
        auto_reset.setCursor(Qt.PointingHandCursor)
        auto_reset.setStyleSheet('text-align: right; padding: 2px 0;')
        auto_reset.clicked.connect(self._reset_region_auto)
        reg_grid.addWidget(auto_reset, 3, 0, 1, 2, Qt.AlignRight)
        self.region_editor.hide()
        body.addWidget(self.region_editor)

        # Inline adaptive diagnostics/error status (shown inline on error, hidden when healthy/legacy)
        self.adaptive_status = QLabel()
        self.adaptive_status.setWordWrap(True)
        self.adaptive_status.setFont(ui_font(11))
        self.adaptive_status.setStyleSheet(f'color: {PIN_INVALID};')
        self.adaptive_status.hide()
        body.addWidget(self.adaptive_status)

        self.content_layout.addWidget(self.detection_section)

    # ------------------------------------------------------------------
    # Section 3: COLOR MAP
    # ------------------------------------------------------------------
    def _build_color_map_section(self):
        self.color_section = AccordionSection('Color Map', expanded=True, parent=self._content)
        body = self.color_section.body_layout
        body.setContentsMargins(0, 2, 0, 12)
        body.setSpacing(2)

        self.color_rows: list[ColorMapRow] = []
        for idx in range(_PRIMARY_SLOTS):
            row = ColorMapRow(idx, self.color_section.body)
            row.selected.connect(self.select_color)
            row.channelChanged.connect(self._on_row_channel_changed)
            body.addWidget(row)
            self.color_rows.append(row)

        # Keep hidden synced palette/channel widgets for API compatibility
        self.palette = QComboBox(self.color_section.body)
        self.palette.currentIndexChanged.connect(self.select_color)
        self.palette.hide()

        self.channel = QSpinBox(self.color_section.body)
        self.channel.setRange(1, 16)
        commit_on_edit(self.channel, lambda: self.color_value('keyp_colors_channel', self.channel.value() - 1))
        self.channel.hide()

        # Action row: Pick color (iris-slate eyedropper) | Edit | Disable
        actions = QHBoxLayout()
        actions.setContentsMargins(14, 8, 14, 0)
        actions.setSpacing(10)

        self.pick_button = QPushButton('Pick color')
        self.pick_button.setIcon(svg_icon('eyedropper', ACCENT, 13, INK_DISABLED))
        self.pick_button.setIconSize(QSize(13, 13))
        self.pick_button.setProperty('accent', True)
        self.pick_button.setFont(ui_font(11.5))
        self.pick_button.setCursor(Qt.PointingHandCursor)
        self.pick_button.setStyleSheet('padding: 2px 2px;')
        self.pick_button.clicked.connect(self.pickRequested)
        actions.addWidget(self.pick_button)

        actions.addStretch(1)

        self.color_button = QPushButton('Edit')
        self.color_button.setFont(ui_font(11.5))
        self.color_button.setCursor(Qt.PointingHandCursor)
        self.color_button.setStyleSheet('padding: 2px 4px;')
        self.color_button.clicked.connect(self.edit_color)
        actions.addWidget(self.color_button)

        self.disable_button = QPushButton('Disable')
        self.disable_button.setProperty('muted', True)
        self.disable_button.setFont(ui_font(11.5))
        self.disable_button.setCursor(Qt.PointingHandCursor)
        self.disable_button.setStyleSheet('padding: 2px 4px;')
        self.disable_button.clicked.connect(lambda: self.color_value('keyp_colors', [0, 0, 0]))
        actions.addWidget(self.disable_button)

        body.addLayout(actions)
        self.content_layout.addWidget(self.color_section)

    # ------------------------------------------------------------------
    # Section 4: MIDI OUTPUT
    # ------------------------------------------------------------------
    def _build_output_section(self):
        self.output_section = AccordionSection('MIDI Output', expanded=True, parent=self._content)
        body = self.output_section.body_layout

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        tempo = self._make_spin('tempo', 1, 10000)
        tempo.setAlignment(Qt.AlignRight)
        fmt = self._make_combo('midi_file_format', ['Type 0', 'Type 1', 'Type 2'])
        min_dur = self._make_spin('minimal_duration', 0, 60, 3)
        min_dur.setSuffix('s')
        min_dur.setAlignment(Qt.AlignRight)
        snap = self._make_combo('snap_grid', ['Off', '1/32 s'], values=[0, 32])

        self._add_pair(grid, 0, 0, 'Tempo', tempo)
        self._add_pair(grid, 0, 1, 'Format', fmt)
        self._add_pair(grid, 1, 0, 'Min dur', min_dur)
        self._add_pair(grid, 1, 1, 'Snap', snap)
        body.addLayout(grid)

        # Output filename + Browse link
        dest_row = QHBoxLayout()
        dest_row.setContentsMargins(0, 4, 0, 0)
        dest_row.setSpacing(8)
        self.output_edit = PathLineEdit('')
        self.output_edit.setPlaceholderText('output.mid')
        self.output_browse = QPushButton('Browse')
        self.output_browse.setProperty('accent', True)
        self.output_browse.setFont(ui_font(11.5))
        self.output_browse.setCursor(Qt.PointingHandCursor)
        self.output_browse.setStyleSheet('padding: 2px 2px;')
        dest_row.addWidget(self.output_edit, 1)
        dest_row.addWidget(self.output_browse)
        body.addLayout(dest_row)

        self._make_check(body, 'autoclose', 'Close after export')

        self.content_layout.addWidget(self.output_section)

    # ------------------------------------------------------------------
    # Pinned Panel Footer (#0C0C0E)
    # ------------------------------------------------------------------
    def _build_footer(self, outer: QVBoxLayout):
        self.footer = QWidget(self)
        self.footer.setObjectName('PanelFooter')
        fl = QVBoxLayout(self.footer)
        fl.setContentsMargins(14, 10, 14, 10)
        fl.setSpacing(6)

        # Row 1: Calibration | Load · Save .ini
        cal_row = QHBoxLayout()
        cal_row.setContentsMargins(0, 0, 0, 0)
        cal_row.setSpacing(4)
        cal_lbl = QLabel('Calibration')
        cal_lbl.setFont(ui_font(11.5))
        cal_lbl.setStyleSheet(f'color: {INK_MUTED};')
        cal_row.addWidget(cal_lbl)
        cal_row.addStretch(1)

        self.footer_load_btn = QPushButton('Load')
        self.footer_load_btn.setFont(ui_font(11.5))
        self.footer_load_btn.setCursor(Qt.PointingHandCursor)
        self.footer_load_btn.setStyleSheet('padding: 0 2px;')
        self.footer_load_btn.clicked.connect(self.loadCalibrationRequested)
        cal_row.addWidget(self.footer_load_btn)

        self.footer_cal_dot = QLabel('·')
        self.footer_cal_dot.setStyleSheet(f'color: {INK_DISABLED};')
        cal_row.addWidget(self.footer_cal_dot)

        self.footer_save_btn = QPushButton('Save .ini')
        self.footer_save_btn.setFont(ui_font(11.5))
        self.footer_save_btn.setCursor(Qt.PointingHandCursor)
        self.footer_save_btn.setStyleSheet('padding: 0 2px;')
        self.footer_save_btn.clicked.connect(self.saveCalibrationRequested)
        cal_row.addWidget(self.footer_save_btn)
        fl.addLayout(cal_row)

        # Row 2: Advanced | Sparks · Per-ch › (or Shortcuts | F1 in empty state)
        adv_row = QHBoxLayout()
        adv_row.setContentsMargins(0, 0, 0, 0)
        adv_row.setSpacing(4)
        self.footer_row2_label = QLabel('Advanced')
        self.footer_row2_label.setFont(ui_font(11.5))
        self.footer_row2_label.setStyleSheet(f'color: {INK_MUTED};')
        adv_row.addWidget(self.footer_row2_label)
        adv_row.addStretch(1)

        self.footer_adv_btn = QPushButton('Sparks · Per-ch ›')
        self.footer_adv_btn.setFont(ui_font(11.5))
        self.footer_adv_btn.setCursor(Qt.PointingHandCursor)
        self.footer_adv_btn.setStyleSheet('padding: 0 2px;')
        self.footer_adv_btn.clicked.connect(self.open_advanced_dialog)
        adv_row.addWidget(self.footer_adv_btn)

        self.footer_shortcuts_btn = QPushButton('F1')
        self.footer_shortcuts_btn.setFont(mono_font(11))
        self.footer_shortcuts_btn.setCursor(Qt.PointingHandCursor)
        self.footer_shortcuts_btn.setStyleSheet('padding: 0 2px;')
        self.footer_shortcuts_btn.clicked.connect(self.shortcutsRequested)
        self.footer_shortcuts_btn.hide()
        adv_row.addWidget(self.footer_shortcuts_btn)
        fl.addLayout(adv_row)

        outer.addWidget(self.footer)

    # ------------------------------------------------------------------
    # Advanced Settings Dialog (all remaining Detection & MIDI Output options)
    # ------------------------------------------------------------------
    def _build_advanced_dialog(self):
        self.advanced_dialog = QDialog(self)
        self.advanced_dialog.setWindowTitle('Advanced settings — video2pianonotes')
        self.advanced_dialog.setMinimumWidth(460)
        self.advanced_dialog.setModal(False)

        dlg_layout = QVBoxLayout(self.advanced_dialog)
        dlg_layout.setContentsMargins(0, 0, 0, 12)
        dlg_layout.setSpacing(10)

        tabs = QTabWidget(self.advanced_dialog)

        # Tab 1: Advanced Detection
        det_tab = QWidget()
        det_form = QFormLayout(det_tab)
        det_form.setContentsMargins(16, 14, 16, 14)
        det_form.setHorizontalSpacing(14)
        det_form.setVerticalSpacing(10)
        det_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

        self._add_form_check(det_form, 'use_percolor_delta', 'Use per-color sensitivity')
        self.color_delta = QDoubleSpinBox()
        self.color_delta.setRange(0, 255)
        self.color_delta.setButtonSymbols(QAbstractSpinBox.NoButtons)
        commit_on_edit(self.color_delta, lambda: self.color_value('percolor_delta', self.color_delta.value()))
        det_form.addRow('Selected color sensitivity', self.color_delta)

        self._add_form_check(det_form, 'use_alternate_keys', 'Compare with unpressed reference colors')
        ref_btns_row = QHBoxLayout()
        capture = QPushButton('Capture selected')
        capture.setObjectName('DialogActionButton')
        capture.clicked.connect(lambda: self.captureRequested.emit(False))
        capture_all = QPushButton('Capture all pins')
        capture_all.setObjectName('DialogActionButton')
        capture_all.clicked.connect(lambda: self.captureRequested.emit(True))
        self.reference_buttons = (capture, capture_all)
        ref_btns_row.addWidget(capture)
        ref_btns_row.addWidget(capture_all)
        det_form.addRow('Reference colors', ref_btns_row)

        self.reference_delta = QDoubleSpinBox()
        self.reference_delta.setRange(-255, 255)
        self.reference_delta.setButtonSymbols(QAbstractSpinBox.NoButtons)
        commit_on_edit(self.reference_delta, self.change_reference_delta)
        det_form.addRow('Selected pin sensitivity offset', self.reference_delta)

        self._add_form_check(det_form, 'use_sparks', 'Use spark samples')
        det_form.addRow('Spark row offset (px)', self._make_spin('keyp_spark_y_pos', -10000, 10000))
        det_form.addRow('Spark sample height (px)', self._make_spin('spark_height', 1, 1000))

        self.spark_delta = QDoubleSpinBox()
        self.spark_delta.setRange(-255, 255)
        self.spark_delta.setButtonSymbols(QAbstractSpinBox.NoButtons)
        commit_on_edit(
            self.spark_delta,
            lambda: self.color_value('keyp_colors_sparks_sensitivity', self.spark_delta.value()),
        )
        det_form.addRow('Selected color spark threshold', self.spark_delta)

        self._add_form_check(det_form, 'rollcheck', 'Suppress neighboring key detections')
        det_form.addRow('Neighbor priority', self._make_combo('rollcheck_priority', ['Black keys', 'White keys']))
        tabs.addTab(det_tab, 'Detection')

        # Tab 2: Advanced MIDI Output
        midi_tab = QWidget()
        midi_form = QFormLayout(midi_tab)
        midi_form.setContentsMargins(16, 14, 16, 14)
        midi_form.setHorizontalSpacing(14)
        midi_form.setVerticalSpacing(10)
        midi_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

        self._add_form_check(midi_form, 'ignore_minimal_duration', 'Discard shorter notes (otherwise lengthen)')
        self._add_form_check(midi_form, 'notes_overlap', 'Split held notes when channel changes')
        self._add_form_check(midi_form, 'sync_notes_start_pos', 'Align nearby note starts')
        midi_form.addRow(
            'Alignment tolerance (ms)',
            self._make_spin(
                'sync_notes_start_pos_time_delta', 0, 60000, 1,
                read=lambda s: s.sync_notes_start_pos_time_delta * 1000,
                write=lambda v: v / 1000,
            ),
        )
        self.track = QLineEdit()
        self.track.editingFinished.connect(lambda: self.emit_change('miditrackname', self.track.text()))
        midi_form.addRow('Track name', self.track)

        self.program = QSpinBox()
        self.program.setRange(0, 127)
        self.program.setButtonSymbols(QAbstractSpinBox.NoButtons)
        commit_on_edit(self.program, lambda: self.color_value('keyp_colors_channel_prog', self.program.value()))
        midi_form.addRow('Selected color program (0–127)', self.program)

        self._add_form_check(midi_form, 'save_to_disk_per_channel', 'Export MIDI files per channel')

        self.split = QSpinBox()
        self.split.setRange(-1, 143)
        self.split.setSpecialValueText('Off')
        self.split.setButtonSymbols(QAbstractSpinBox.NoButtons)
        commit_on_edit(self.split, lambda: self.emit_change('split_key', self.split.value()))
        midi_form.addRow('Force channel split at pin index', self.split)

        self._add_form_check(midi_form, 'debug', 'Export debug frames to temporary folder')
        midi_form.addRow('Overlay guide length (px)', self._make_spin('line_height', 0, 2000))
        tabs.addTab(midi_tab, 'MIDI Output')

        dlg_layout.addWidget(tabs, 1)

        btn_box = QDialogButtonBox(QDialogButtonBox.Close)
        btn_box.rejected.connect(self.advanced_dialog.close)
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(16, 0, 16, 0)
        btn_row.addWidget(btn_box)
        dlg_layout.addLayout(btn_row)

    def open_advanced_dialog(self):
        enable_dark_titlebar(self.advanced_dialog)
        self.advanced_dialog.show()
        self.advanced_dialog.raise_()
        self.advanced_dialog.activateWindow()

    # ------------------------------------------------------------------
    # Control builders
    # ------------------------------------------------------------------
    def _add_pair(self, grid: QGridLayout, row: int, col: int, label_text: str, widget: QWidget):
        cell = QHBoxLayout()
        cell.setContentsMargins(0, 0, 0, 0)
        cell.setSpacing(6)
        lbl = QLabel(label_text)
        lbl.setStyleSheet(f'color: {INK_MUTED}; font-size: 11px;')
        lbl.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        cell.addWidget(lbl)
        cell.addWidget(widget, 1)
        grid.addLayout(cell, row, col)

    def emit_change(self, name, value):
        if self.settings is not None:
            if name == 'octave' and self.settings.auto_octave:
                self.changeRequested.emit({'octave': value, 'auto_octave': False}, 'Set base octave')
                return
            self.changeRequested.emit({name: value}, name.replace('_', ' '))

    def _make_spin(self, name, low, high, decimals=None, read=None, write=None):
        widget = QSpinBox() if decimals is None else QDoubleSpinBox()
        if decimals is not None:
            widget.setDecimals(decimals)
            widget.setSingleStep(10 ** (-min(decimals, 1)))
        widget.setRange(low, high)
        widget.setObjectName(name)
        widget.setKeyboardTracking(False)
        widget.setButtonSymbols(QAbstractSpinBox.NoButtons)
        widget.setMinimumWidth(0)
        widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        commit_on_edit(widget, lambda: self.emit_change(name, write(widget.value()) if write else widget.value()))
        self.controls[name] = (widget, read or (lambda s: getattr(s, name)))
        return widget

    def _make_check(self, layout, name, label):
        widget = QCheckBox(label)
        widget.setObjectName(name)
        widget.toggled.connect(lambda checked: self.emit_change(name, checked))
        self.controls[name] = (widget, lambda s: bool(getattr(s, name)))
        layout.addWidget(widget)
        return widget

    def _add_form_check(self, form: QFormLayout, name, label):
        widget = QCheckBox(label)
        widget.setObjectName(name)
        widget.toggled.connect(lambda checked: self.emit_change(name, checked))
        self.controls[name] = (widget, lambda s: bool(getattr(s, name)))
        form.addRow(widget)
        return widget

    def _make_combo(self, name, entries, values=None):
        widget = SwissComboBox()
        widget.setObjectName(name)
        widget.setMinimumWidth(0)
        widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        values = values or list(range(len(entries)))
        for text, value in zip(entries, values):
            widget.addItem(text, value)
        widget.currentIndexChanged.connect(lambda index: self.emit_change(name, widget.itemData(index)))
        self.controls[name] = (widget, lambda s: widget.findData(getattr(s, name)))
        return widget

    # ------------------------------------------------------------------
    # Interactive slider / mode / region callbacks
    # ------------------------------------------------------------------
    def _on_mode_toggle(self, mode: str):
        idx = self._mode_combo.findData(mode)
        if idx >= 0:
            self._mode_combo.setCurrentIndex(idx)

    def _on_adaptive_slider_moved(self, value: float):
        self.adaptive_sens_spin.blockSignals(True)
        self.adaptive_sens_spin.setValue(value)
        self.adaptive_sens_spin.setProperty('pendingEdit', True)
        self.adaptive_sens_spin.blockSignals(False)

    def _on_adaptive_slider_committed(self):
        self.emit_change('adaptive_sensitivity', round(self.adaptive_slider.value(), 3))

    def _on_delta_slider_moved(self, value: float):
        self.delta_spin.blockSignals(True)
        self.delta_spin.setValue(int(round(value)))
        self.delta_spin.setProperty('pendingEdit', True)
        self.delta_spin.blockSignals(False)

    def _on_delta_slider_committed(self):
        self.emit_change('keyp_delta', int(round(self.delta_slider.value())))

    def _toggle_region_editor(self):
        self.region_editor.setVisible(not self.region_editor.isVisible())

    def _reset_region_auto(self):
        if self.settings is not None:
            self.changeRequested.emit(
                {'strike_y': -1, 'analysis_top': -1, 'analysis_bottom': -1},
                'Reset analysis region to Auto',
            )

    def _on_row_channel_changed(self, row_index: int, channel_zero_based: int):
        self.palette_index = row_index
        self.color_value('keyp_colors_channel', channel_zero_based)

    # ------------------------------------------------------------------
    # State transitions & refresh
    # ------------------------------------------------------------------
    def set_empty_state(self, empty: bool):
        self._has_video = not empty
        if empty:
            self.keyboard_section.set_expanded(False)
            self.detection_section.set_expanded(False)
            self.color_section.set_expanded(False)
            self.output_section.set_expanded(False)
            self.footer_load_btn.setText('Load .ini')
            self.footer_cal_dot.hide()
            self.footer_save_btn.hide()
            self.footer_row2_label.setText('Shortcuts')
            self.footer_adv_btn.hide()
            self.footer_shortcuts_btn.show()
        else:
            self.keyboard_section.set_expanded(False)
            self.detection_section.set_expanded(True)
            self.color_section.set_expanded(True)
            self.output_section.set_expanded(True)
            self.footer_load_btn.setText('Load')
            self.footer_cal_dot.show()
            self.footer_save_btn.show()
            self.footer_row2_label.setText('Advanced')
            self.footer_adv_btn.show()
            self.footer_shortcuts_btn.hide()
        self._update_headers()

    def set_adaptive_diagnostics(self, diagnostics):
        if diagnostics is None:
            self._live_strike_y = None
            self._live_bar_count = None
            self.adaptive_status.clear()
            self.adaptive_status.hide()
        else:
            self._live_strike_y = diagnostics.region.strike_y
            self._live_bar_count = len(diagnostics.observations.candidates)
            self.adaptive_status.setText(
                f'Spatial preview: {self._live_bar_count} upcoming bar candidates. Export uses temporal tracking.'
            )
            self.adaptive_status.hide()
        self._update_headers()
        self._update_region_summary()

    def set_adaptive_error(self, message: str):
        self._live_bar_count = None
        self.adaptive_status.setText('Adaptive preview: ' + message)
        if self.settings and self.settings.detection_mode == 'adaptive':
            self.adaptive_status.show()
        self._update_headers()

    def _update_headers(self):
        s = self.settings
        if s is None:
            return
        # KEYBOARD header summary
        if self._has_video and s.keys_pos_cnt > 0:
            lo = midi_note_name(s.first_midi)
            hi = midi_note_name(s.first_midi + s.keys_pos_cnt - 1)
            suffix = ' · Auto oct' if s.auto_octave else ''
            self.keyboard_section.set_summary(f'{s.keys_pos_cnt} · {lo}–{hi}{suffix}')
        else:
            self.keyboard_section.set_summary('—')

        # DETECTION header summary
        if s.detection_mode == 'adaptive':
            if self._has_video and self._live_bar_count is not None:
                unit = 'bar' if self._live_bar_count == 1 else 'bars'
                self.detection_section.set_summary(f'{self._live_bar_count} {unit}', accent=True)
            else:
                self.detection_section.set_summary('Adaptive', accent=False)
        else:
            self.detection_section.set_summary('Legacy', accent=False)

        # COLOR MAP header summary
        if self._has_video:
            active = sum(1 for c in s.keyp_colors[:_PRIMARY_SLOTS] if list(c) != [0, 0, 0])
            self.color_section.set_summary(f'{active} active')
        else:
            self.color_section.set_summary('—')

        # MIDI OUTPUT header summary
        self.output_section.set_summary(f'{int(round(s.tempo))} BPM')

    def _update_region_summary(self):
        s = self.settings
        if s is None:
            return
        is_auto = (s.strike_y < 0 and s.analysis_top < 0 and s.analysis_bottom < 0)
        if s.strike_y >= 0:
            px_str = f'{int(round(s.strike_y))} px'
            suffix = 'Auto' if (s.analysis_top < 0 and s.analysis_bottom < 0) else 'Custom'
            self.region_toggle.setText(f'{px_str} · {suffix}')
        elif self._live_strike_y is not None:
            self.region_toggle.setText(f'{int(round(self._live_strike_y))} px · Auto')
        else:
            self.region_toggle.setText('Auto' if is_auto else 'Custom')

    def setEnabled(self, enabled: bool):
        super().setEnabled(enabled)
        self.advanced_dialog.setEnabled(enabled)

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

        self.mode_toggle.set_mode(settings.detection_mode)
        self.adaptive_slider.setValue(settings.adaptive_sensitivity)
        self.delta_slider.setValue(settings.keyp_delta)

        self.track.blockSignals(True)
        self.track.setText(settings.miditrackname)
        self.track.blockSignals(False)

        self.split.blockSignals(True)
        self.split.setValue(settings.split_key)
        self.split.setProperty('pendingEdit', False)
        self.split.blockSignals(False)

        self.palette.blockSignals(True)
        self.palette.clear()
        for index, color in enumerate(settings.keyp_colors):
            swatch = QPixmap(14, 14)
            swatch.fill(QColor(*color))
            label = f'Color {index + 1} · #{color[0]:02X}{color[1]:02X}{color[2]:02X}'
            self.palette.addItem(QIcon(swatch), label)
        self.palette_index = min(self.palette_index, len(settings.keyp_colors) - 1)
        self.palette.setCurrentIndex(self.palette_index)
        self.palette.blockSignals(False)

        self.refresh_color()

        adaptive = settings.detection_mode == 'adaptive'
        if not adaptive:
            self.adaptive_status.clear()
            self.adaptive_status.hide()
        for name in ('adaptive_sensitivity', 'strike_y', 'analysis_top', 'analysis_bottom'):
            self.controls[name][0].setEnabled(adaptive)
        self.adaptive_slider.setEnabled(adaptive)
        self.region_toggle.setEnabled(adaptive)
        self.adaptive_sens_label.setStyleSheet(
            f'color: {INK_SECONDARY if adaptive else INK_DISABLED}; font-size: 11.5px;'
        )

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

        self.palette_tolerance_label.setText('Color tolerance' if adaptive else 'Sensitivity')
        tolerance_tip = (
            'Optional color matching for stable MIDI channel assignment; bar presence uses Sensitivity.'
            if adaptive else 'RGB color tolerance for legacy note detection.'
        )
        for name in ('keyp_delta', 'use_percolor_delta'):
            self.controls[name][0].setToolTip(tolerance_tip)
        self.color_delta.setToolTip(tolerance_tip)
        self.delta_slider.setToolTip(tolerance_tip)

        self.controls['octave'][0].setToolTip(
            'Auto-determined from detected notes on export (falls back to 3). Edit to override manually.'
            if settings.auto_octave
            else 'Manual base octave override. Check Auto-detect base octave to determine from the song.'
        )

        self._update_headers()
        self._update_region_summary()

    def set_coordinate_context(self, calibration):
        size = (
            f'{calibration.reference_width} × {calibration.reference_height}' if calibration
            else 'the saved calibration reference size (source size when unset)'
        )
        tip = f'Coordinates use reference-image pixels: {size}. Auto estimates this value from pin positions. '
        for name in ('strike_y', 'analysis_top', 'analysis_bottom'):
            self.controls[name][0].setToolTip(tip + (
                'Strike is the physical impact / end of the falling field; it may be above a keyboard bezel or white-key tops.'
                if name == 'strike_y' else 'The analysis band must be above the strike line.'
            ))

    def select_color(self, index):
        if index >= 0:
            self.palette_index = index
            self.palette.blockSignals(True)
            if index < self.palette.count():
                self.palette.setCurrentIndex(index)
            self.palette.blockSignals(False)
            self.refresh_color()

    def refresh_color(self):
        s, i = self.settings, self.palette_index
        if s is None or not 0 <= i < len(s.keyp_colors):
            return
        for idx, row in enumerate(self.color_rows):
            if idx < len(s.keyp_colors):
                ch = s.keyp_colors_channel[idx] if idx < len(s.keyp_colors_channel) else 0
                row.update_row(s.keyp_colors[idx], ch, idx == i)
        self.palette.setToolTip('RGB: ' + ', '.join(str(value) for value in s.keyp_colors[i]))
        for widget, values in [
            (self.channel, s.keyp_colors_channel),
            (self.program, s.keyp_colors_channel_prog),
            (self.color_delta, s.percolor_delta),
            (self.spark_delta, s.keyp_colors_sparks_sensitivity),
        ]:
            widget.blockSignals(True)
            value = values[i] if i < len(values) else 0
            widget.setValue(value + 1 if widget is self.channel else value)
            widget.setProperty('pendingEdit', False)
            widget.blockSignals(False)
        self.reference_delta.blockSignals(True)
        index = min(self.selection) if self.selection else 0
        values = s.keyp_colors_alternate_sensitivity
        self.reference_delta.setValue(values[index] if index < len(values) else 0)
        self.reference_delta.setProperty('pendingEdit', False)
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
