import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import copy
import subprocess
import sys
import time

import pytest

QtWidgets = pytest.importorskip('PySide6.QtWidgets')
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest


@pytest.fixture
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(app):
    from video2midi.gui.window import MainWindow
    from video2midi.prefs import VideoSettings
    settings = VideoSettings(autoclose=False)
    instance = MainWindow(settings=settings)
    instance.show()
    QTest.qWait(20)
    yield instance
    instance.commit_focused_edit()
    instance.conversion_controller.stop('cancel')
    wait_until(lambda: not instance.conversion_controller.is_running and not instance._converting)
    instance.undo_stack.setClean()
    instance.close()
    for _ in range(100):
        app.processEvents()
        if not instance.isVisible():
            break
        QTest.qWait(10)


def test_module_import_does_not_open_video_or_qt():
    script = ('import video2midi.v2m; import sys; '
              'assert "PySide6.QtWidgets" not in sys.modules; print("safe import")')
    result = subprocess.run([sys.executable, '-B', '-c', script], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert 'safe import' in result.stdout


def test_empty_workspace_exposes_settings_and_disabled_export(window):
    assert not window.export_action.isEnabled()
    assert not window.sidebar.auto_place.isEnabled()
    assert window.sidebar.findChild(QtWidgets.QWidget, 'tempo') is not None
    assert window.sidebar.findChild(QtWidgets.QWidget, 'keyp_delta') is not None
    assert window.canvas.selection == set()


def test_engine_and_auto_region_edits_use_undo_and_saved_profile(window, tmp_path):
    from video2midi.settings import load_settings
    w = window
    engine = w.sidebar.findChild(QtWidgets.QComboBox, 'detection_mode')
    assert engine is not None
    assert engine.currentData() == 'adaptive'
    assert w.sidebar.controls['adaptive_sensitivity'][0].isEnabled()
    assert not w.sidebar.controls['use_sparks'][0].isEnabled()
    assert w.sidebar.controls['keyp_delta'][0].isEnabled()
    assert w.sidebar.channel.isEnabled()
    strike = w.sidebar.controls['strike_y'][0]
    assert strike.value() == -1 and strike.specialValueText() == 'Auto'
    strike.setValue(1138.125)
    strike.editingFinished.emit()
    assert w.settings.strike_y == 1138.125
    engine.setCurrentIndex(engine.findData('legacy'))
    assert w.settings.detection_mode == 'legacy'
    assert not w.sidebar.controls['adaptive_sensitivity'][0].isEnabled()
    w.undo_stack.undo()
    assert w.settings.detection_mode == 'adaptive'
    w.undo_stack.undo()
    assert w.settings.strike_y == -1
    w.undo_stack.redo()
    assert w.settings.strike_y == 1138.125
    w.calibration_path = tmp_path/'adaptive.ini'
    assert w.save_calibration()
    saved = load_settings(w.calibration_path)
    assert (saved.detection_mode, saved.strike_y, saved.analysis_top) == ('adaptive', 1138.125, -1)


def test_adaptive_render_preserves_saved_precision_and_large_values(window):
    w = window
    w.settings.strike_y = 100000.123456789
    w.settings.adaptive_sensitivity = 123.123456789
    w.restore_settings(w.settings)
    before = copy.deepcopy(w.settings)
    for name in ('strike_y', 'analysis_top', 'adaptive_sensitivity'):
        w.sidebar.controls[name][0].editingFinished.emit()
    assert w.settings == before
    assert w.undo_stack.isClean()
    assert w.sidebar.controls['strike_y'][0].value() == pytest.approx(100000.123456789, abs=.001)


def test_invalid_adaptive_roi_is_inline_and_recovers_without_modal(loaded_window, monkeypatch):
    w = loaded_window
    modals = []
    monkeypatch.setattr(QtWidgets.QMessageBox, 'warning', lambda *args: modals.append(args))
    w.apply_changes({'detection_mode': 'adaptive', 'keys_pos_cnt': 3,
        'keys_pos': [[8, 50], [16, 45], [24, 50]], 'strike_y': 40,
        'analysis_top': 35, 'analysis_bottom': 30}, 'Set invalid analysis band')
    wait_until(lambda: 'analysis_top' in w.sidebar.adaptive_status.text())
    assert w.canvas._adaptive is None and not w.canvas._detections
    for index in (3, 4, 5):
        w.seek(index)
        assert 'analysis_top' not in w.sidebar.adaptive_status.text()
        wait_until(lambda: w.frame_index == index)
        w.classify_preview()
        wait_until(lambda: not w.preview_controller._inflight)
    assert modals == []
    w.apply_changes({'analysis_top': 5}, 'Correct analysis band')
    wait_until(lambda: w.canvas._adaptive is not None)
    assert 'spatial' in w.sidebar.adaptive_status.text().lower()
    assert modals == []
    w.apply_changes({'detection_mode': 'legacy'}, 'Use legacy')
    assert w.canvas._adaptive is None
    assert not w.sidebar.adaptive_status.isVisible()


def test_invalid_adaptive_export_reports_geometry_without_legacy_fallback(loaded_window, monkeypatch):
    w = loaded_window
    errors = []
    monkeypatch.setattr(w, 'show_error', errors.append)
    w.apply_changes({'detection_mode': 'adaptive', 'keys_pos_cnt': 3,
        'keys_pos': [[8, 50], [16, 45], [24, 50]], 'strike_y': 40,
        'analysis_top': 35, 'analysis_bottom': 30}, 'Set invalid analysis band')
    w.start_conversion()
    wait_until(lambda: not w._converting)
    assert len(errors) == 1 and 'analysis_top' in errors[0]
    assert not w.output_path.exists()


@pytest.mark.parametrize('edit', ['settings', 'pins'])
def test_window_invalidates_adaptive_results_before_debounced_reclassification(loaded_window, monkeypatch, edit):
    import threading
    from video2midi.detection.observations import SpatialBarDetector
    w = loaded_window
    entered, release = threading.Event(), threading.Event()
    observe = SpatialBarDetector.observe
    def slow_observe(self, *args, **kwargs):
        entered.set()
        assert release.wait(3)
        return observe(self, *args, **kwargs)
    monkeypatch.setattr(SpatialBarDetector, 'observe', slow_observe)
    try:
        w.apply_changes({'detection_mode': 'adaptive', 'keys_pos_cnt': 3,
            'keys_pos': [[8, 50], [16, 45], [24, 50]], 'strike_y': 40,
            'analysis_top': 5, 'analysis_bottom': 30}, 'Use adaptive')
        wait_until(entered.is_set)
        revision = w.preview_controller._detection_revision
        w.sidebar.adaptive_status.setText('Obsolete spatial result')
        if edit == 'settings':
            w.apply_changes({'adaptive_sensitivity': 2.}, 'Change adaptive sensitivity')
        else:
            w.canvas.geometryChanged.emit()
        assert w.preview_controller._detection_revision > revision
        assert w.canvas._adaptive is None and not w.sidebar.adaptive_status.text()
        w.classify_timer.stop()
        release.set()
        wait_until(lambda: not w.preview_controller._inflight)
        assert w.canvas._adaptive is None and not w.sidebar.adaptive_status.text()
    finally:
        release.set()


def test_gui_engine_selection_exports_actual_adaptive_midi(app, monkeypatch, tmp_path):
    import pretty_midi
    from video2midi.gui.window import MainWindow
    from video2midi.tests.test_adaptive_conversion import options, source
    path = tmp_path/'falling.avi'
    source(path, [(0, 1., .4)])
    settings = options()
    settings.detection_mode, settings.autoclose = 'legacy', False
    w = MainWindow(path, settings=settings, output_path=tmp_path/'adaptive.mid')
    w.show()
    errors = []
    monkeypatch.setattr(w, 'show_error', errors.append)
    try:
        wait_until(lambda: w.image is not None)
        engine = w.sidebar.controls['detection_mode'][0]
        engine.setCurrentIndex(engine.findData('adaptive'))
        w.start_conversion()
        assert not engine.isEnabled()
        wait_until(lambda: not w._converting, timeout=10000)
        assert errors == []
        notes = [note for instrument in pretty_midi.PrettyMIDI(str(w.output_path)).instruments for note in instrument.notes]
        assert len(notes) == 1 and notes[0].pitch == 48
        assert (notes[0].start, notes[0].end) == pytest.approx((1., 1.4), abs=.045)
    finally:
        w.conversion_controller.stop('cancel')
        wait_until(lambda: not w.conversion_controller.is_running and not w._converting)
        w.undo_stack.setClean()
        w.close()
        wait_until(lambda: not w.isVisible())


def test_settings_edits_are_undoable_and_instances_are_independent(window):
    before = copy.deepcopy(window.settings)
    tempo = window.sidebar.findChild(QtWidgets.QSpinBox, 'tempo')
    tempo.setValue(137)
    tempo.editingFinished.emit()
    assert window.settings.tempo == 137
    window.undo_stack.undo()
    assert window.settings.tempo == before.tempo
    window.undo_stack.redo()
    assert window.settings.tempo == 137


def test_explicit_workflow_destination_is_binding(app, tmp_path):
    from video2midi.gui.window import MainWindow
    path = tmp_path/'staged.mid'
    instance = MainWindow(output_path=path)
    try:
        assert instance.output_edit.isReadOnly()
        assert instance.output_path == path
    finally:
        instance.close()


def test_text_field_retains_arrow_key_editing(window):
    tempo = window.sidebar.findChild(QtWidgets.QSpinBox, 'tempo')
    tempo.setFocus()
    previous = tempo.value()
    QTest.keyClick(tempo, Qt.Key_Up)
    assert tempo.value() == previous + 1
    assert not window.canvas.selection


@pytest.fixture
def clip(tmp_path):
    import cv2
    import numpy as np
    from video2midi.prefs import VideoSettings
    path = tmp_path/'piano.avi'
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'FFV1'), 20, (64, 64))
    assert writer.isOpened()
    for frame in range(24):
        image = np.zeros((64, 64, 3), np.uint8)
        for x, start, end in [(8, 4, 10), (16, 6, 14)]:
            if start <= frame < end:
                image[32, x] = [50, 200, 100]
        writer.write(image)
    writer.release()
    settings = VideoSettings(autoclose=False, detection_mode='legacy', octave=4, keys_pos_cnt=2,
        keys_pos=[[8, 32], [16, 32]], xoffset_whitekeys=0, yoffset_whitekeys=0,
        keyp_colors=[[100, 200, 50]], keyp_colors_channel=[0], keyp_colors_channel_prog=[0],
        keyp_delta=20, minimal_duration=.01)
    return path, settings


def wait_until(predicate, timeout=5000):
    deadline = time.monotonic() + timeout/1000
    while time.monotonic() < deadline:
        if predicate():
            return
        QtWidgets.QApplication.processEvents()
        # Let Python conversion workers acquire the GIL while Qt events drain.
        time.sleep(.001)
    assert predicate(), 'Qt operation did not finish'


@pytest.fixture
def loaded_window(app, clip, tmp_path):
    from video2midi.gui.window import MainWindow
    source, settings = clip
    instance = MainWindow(source, settings=settings, output_path=tmp_path/'output.mid')
    instance.show()
    wait_until(lambda: instance.image is not None)
    yield instance
    instance.commit_focused_edit()
    instance.conversion_controller.stop('cancel')
    wait_until(lambda: not instance.conversion_controller.is_running and not instance._converting)
    instance.undo_stack.setClean()
    instance.close()
    wait_until(lambda: not instance.isVisible())


def test_numeric_selection_span_and_position_preserve_unselected_pins(loaded_window):
    w = loaded_window
    w.canvas.select_all()
    w.selection_changed()
    w.span_spin.setValue(16)
    w.span_spin.editingFinished.emit()
    assert w.settings.keys_pos == [[4, 32], [20, 32]]
    w.canvas.selection = {0}
    w.selection_changed()
    w.x_spin.setValue(5.5)
    w.x_spin.editingFinished.emit()
    assert w.settings.keys_pos == [[5.5, 32], [20, 32]]
    w.undo_stack.undo()
    assert w.settings.keys_pos == [[4, 32], [20, 32]]


def test_actual_qt_export_preserves_engine_and_downstream_baseline(loaded_window, tmp_path):
    import pretty_midi
    from midi2annotations.main import run_pipeline, run_render_pipeline
    w = loaded_window
    w.start_conversion()
    wait_until(lambda: not w._converting)
    midi = pretty_midi.PrettyMIDI(str(w.output_path))
    assert [(n.pitch, round(n.start, 3), round(n.end, 3)) for inst in midi.instruments for n in inst.notes] == [(48, .2, .5), (49, .3, .7)]
    payload = run_pipeline(w.output_path, tmp_path/'notes.json')
    assert [n['pitch_midi'] for n in payload['notes']] == [48, 49]
    result = run_render_pipeline(tmp_path/'notes.json', tmp_path/'notes.txt', tmp_path/'notes.html')
    assert result['ascii']
    assert 'html' in result


def test_resizing_and_zoom_do_not_change_calibration_samples(loaded_window):
    w = loaded_window
    before = [w.calibration.pixel(i) for i in range(2)]
    w.resize(1050, 680)
    w.canvas.set_zoom(2)
    w.splitter.setSizes([600, 400])
    QTest.qWait(30)
    assert [w.calibration.pixel(i) for i in range(2)] == before


def test_undo_during_drag_keeps_one_shared_settings_model(loaded_window):
    w = loaded_window
    w.apply_changes({'tempo': 137}, 'Change tempo')
    point = w.canvas.view_point(0).toPoint()
    QTest.mousePress(w.canvas, Qt.LeftButton, pos=point)
    QTest.mouseMove(w.canvas, point+QPoint(20, 0))
    assert w._before_edit is not None
    QTest.keyClick(w.canvas, Qt.Key_Z, Qt.ControlModifier)
    assert w.settings is w.calibration.settings is w.canvas.calibration.settings
    assert w.settings.tempo == 120
    QTest.mouseRelease(w.canvas, Qt.LeftButton, pos=point+QPoint(20, 0))


def test_export_stays_locked_until_worker_is_fully_idle(loaded_window):
    w = loaded_window
    observed = []
    def finished(result):
        observed.append(w._converting)
    w.conversion_controller.finished.connect(finished)
    w.start_conversion()
    wait_until(lambda: not w._converting and not w.conversion_controller.is_running)
    assert observed == [True]


def test_preview_error_does_not_unlock_running_conversion(loaded_window, monkeypatch):
    w = loaded_window
    monkeypatch.setattr(w, 'show_error', lambda message: None)
    w.start_conversion()
    w.preview_controller.error.emit('Preview failed')
    assert w._converting
    assert not w.export_action.isEnabled()
    wait_until(lambda: not w._converting)


def test_rapid_frame_steps_accumulate_from_pending_target(loaded_window, monkeypatch):
    w = loaded_window
    requested = []
    monkeypatch.setattr(w.preview_controller, 'seek', requested.append)
    w.frame_index = 10
    w.seek(10)
    for _ in range(3):
        w.step_frame(1)
    assert requested == [10, 11, 12, 13]


def test_playback_preview_classification_is_throttled_not_starved(loaded_window, monkeypatch):
    w = loaded_window
    classified = []
    monkeypatch.setattr(w.preview_controller, 'classify', lambda calibration: classified.append(calibration))
    w.classify_timer.stop()
    for frame in range(15):
        w.frame_ready(frame, w.image)
        QTest.qWait(15)
    assert len(classified) >= 3


def test_save_as_establishes_destination_for_later_save(loaded_window, monkeypatch, tmp_path):
    from video2midi.settings import load_settings
    w = loaded_window
    target = tmp_path/'custom.ini'
    monkeypatch.setattr(QtWidgets.QFileDialog, 'getSaveFileName', lambda *a, **k: (str(target), ''))
    assert w.save_calibration(True)
    w.apply_changes({'tempo': 137}, 'Change tempo')
    assert w.save_calibration()
    assert load_settings(target).tempo == 137
    assert not (tmp_path/'piano.avi.ini').exists()
    assert not (tmp_path/'configs/piano.avi.ini').exists()


def test_default_save_and_choose_calibration_use_configs_subfolder(loaded_window, monkeypatch, tmp_path):
    from pathlib import Path
    from video2midi.settings import load_settings
    w = loaded_window
    w.apply_changes({'tempo': 144}, 'Change tempo')
    assert w.save_calibration()
    expected = tmp_path/'configs/piano.avi.ini'
    assert expected.is_file()
    assert not (tmp_path/'piano.avi.ini').exists()
    assert load_settings(expected).tempo == 144

    seen_defaults = []
    def fake_open(parent, title, default, filt):
        seen_defaults.append(Path(default))
        return ('', '')
    monkeypatch.setattr(QtWidgets.QFileDialog, 'getOpenFileName', fake_open)
    w.choose_calibration()
    assert seen_defaults == [expected.resolve()]


def test_visiting_numeric_fields_preserves_unrounded_settings(loaded_window):
    w = loaded_window
    w.settings.whitekey_width = 25.7554
    w.settings.keys_pos[0][0] = 8.12509
    w.restore_settings(w.settings)
    before = copy.deepcopy(w.settings)
    w.sidebar.findChild(QtWidgets.QDoubleSpinBox, 'whitekey_width').editingFinished.emit()
    w.x_spin.editingFinished.emit()
    assert w.settings == before
    assert w.undo_stack.isClean()


def test_new_video_result_cancels_active_drag_before_replacing_models(loaded_window, monkeypatch, tmp_path):
    from dataclasses import replace
    w = loaded_window
    w.apply_changes({'tempo': 137}, 'Change tempo')
    point = w.canvas.view_point(0).toPoint()
    QTest.mousePress(w.canvas, Qt.LeftButton, pos=point)
    QTest.mouseMove(w.canvas, point+QPoint(20, 0))
    assert w._before_edit is not None
    monkeypatch.setattr(w.preview_controller, 'seek', lambda index: None)
    w.video_loaded(replace(w.info, path=tmp_path/'another.avi'))
    assert w.settings is w.calibration.settings is w.canvas.calibration.settings
    assert w._before_edit is None
    QTest.mouseRelease(w.canvas, Qt.LeftButton, pos=point+QPoint(20, 0))


def test_new_source_cannot_sample_previous_video_frame(loaded_window, monkeypatch, tmp_path):
    from dataclasses import replace
    w = loaded_window
    monkeypatch.setattr(w.preview_controller, 'seek', lambda index: None)
    w.video_loaded(replace(w.info, path=tmp_path/'larger.avi', width=128, height=128))
    assert w._loading
    assert w.image is None
    assert not w.sidebar.isEnabled()
    w.capture_reference(True)
    w.pick_color()
    assert not w.canvas.eyedropper


def test_save_commits_pending_numeric_text(loaded_window, monkeypatch, tmp_path):
    from video2midi.settings import load_settings
    w = loaded_window
    tempo = w.sidebar.findChild(QtWidgets.QSpinBox, 'tempo')
    tempo.setFocus()
    tempo.lineEdit().selectAll()
    QTest.keyClicks(tempo, '137')
    target = tmp_path/'pending.ini'
    w.calibration_path = target
    assert w.save_calibration()
    assert load_settings(target).tempo == 137


def test_reference_sensitivity_follows_pin_selection(loaded_window):
    w = loaded_window
    w.apply_changes({'use_alternate_keys': True}, 'Use reference colors')
    assert not w.sidebar.reference_delta.isEnabled()
    w.canvas.select_all()
    assert w.sidebar.reference_delta.isEnabled()
    w.canvas.selection.clear()
    w.selection_changed()
    assert not w.sidebar.reference_delta.isEnabled()


def test_channel_midi_extension_collision_requires_confirmation(loaded_window, monkeypatch, tmp_path):
    w = loaded_window
    w.output_path = tmp_path/'score.midi'
    w.output_edit.setText(str(w.output_path))
    w.settings.save_to_disk_per_channel = True
    channel = tmp_path/'score_channel_1.midi'
    channel.write_bytes(b'previous MIDI')
    prompts = []
    def decline(*args):
        prompts.append(args[2])
        return QtWidgets.QMessageBox.No
    monkeypatch.setattr(QtWidgets.QMessageBox, 'question', decline)
    w.start_conversion()
    if w._converting:
        w.conversion_controller.stop('cancel')
        wait_until(lambda: not w._converting)
    assert prompts and str(channel) in prompts[0]
    assert channel.read_bytes() == b'previous MIDI'
    assert not w.output_path.exists()


def test_central_full_workflow_runs_real_qt_export_and_annotations(clip, monkeypatch, tmp_path):
    from pathlib import Path
    import json
    import main as cli
    import workflows
    from video2midi.settings import save_settings
    source, settings = clip
    settings.autoclose = True
    config = tmp_path/'video2midi/.v2m.ini'
    config.parent.mkdir()
    save_settings(config, settings)
    monkeypatch.setattr(cli, 'ROOT', tmp_path)
    monkeypatch.setenv('PYTHONPATH', str(Path(workflows.__file__).parent))
    original_run = subprocess.run
    driver = '''
import sys
from PySide6.QtCore import QTimer
from video2midi.gui.window import MainWindow
from video2midi.v2m import main
original = MainWindow.frame_ready
def ready(self, index, image):
    original(self, index, image)
    if not getattr(self, '_export_queued', False):
        self._export_queued = True
        QTimer.singleShot(0, self.export_action.trigger)
MainWindow.frame_ready = ready
raise SystemExit(main(sys.argv[1:]))
'''
    def run(command, **kwargs):
        assert command[1:3] == ['-m', 'video2midi.v2m']
        return original_run([command[0], '-B', '-c', driver, *command[3:]], timeout=30, **kwargs)
    monkeypatch.setattr(workflows.subprocess, 'run', run)
    assert cli.main(['full', str(source)]) == 0
    midi = tmp_path/'data/midi/piano.mid'
    payload = json.loads((tmp_path/'data/annotations/artifacts/piano.json').read_text())
    assert midi.exists()
    assert [n['pitch_midi'] for n in payload['notes']] == [48, 49]
    assert (tmp_path/'data/annotations/artifacts/piano.txt').exists()
    assert (tmp_path/'data/annotations/piano.html').exists()
    assert not (tmp_path/'data/annotations/piano.json').exists()
    assert not (tmp_path/'data/annotations/piano.txt').exists()
    assert not list(midi.parent.glob('.v2m-*'))


@pytest.mark.parametrize('per_channel', [False, True])
def test_repeated_default_exports_keep_original_filename_stem(loaded_window, tmp_path, per_channel):
    w = loaded_window
    w.binding_output = w._custom_output = False
    w.output_edit.setReadOnly(False)
    w.output_path = tmp_path/'repeated.mid'
    w.output_edit.setText(str(w.output_path))
    w.settings.save_to_disk_per_channel = per_channel
    for _ in range(3):
        w.start_conversion()
        wait_until(lambda: not w._converting)
    suffix = '_channel_1' if per_channel else ''
    for stem in ['repeated', 'repeated_0', 'repeated_1']:
        assert (tmp_path/f'{stem}{suffix}.mid').is_file()

@pytest.mark.parametrize('done,total,value', [(1000, 1001, 99), (1001, 1001, 100), (0, 0, 0), (50, 100, 50)])
def test_progress_display_reserves_completion_for_processed_total(window, done, total, value):
    window.update_progress(done, total)
    assert window.progress.value() == value
    assert window.progress.format() == f'{done} / {total} frames · %p%'


def test_locked_pins_resist_window_transforms_and_show_in_status(loaded_window):
    w = loaded_window
    w.canvas.select_all()
    w.canvas.lock_selection()
    assert '2 locked' in w.selection_label.text()
    assert not w.x_spin.isEnabled()
    before = copy.deepcopy(w.settings.keys_pos)
    w.transform('scale', 1.5)
    w.move_coordinate('x', 50)
    assert w.settings.keys_pos == before
    w.canvas.unlock_selection()
    assert 'locked' not in w.selection_label.text()
    assert w.x_spin.isEnabled()


def test_auto_placement_leaves_locked_or_unclear_layout_alone(loaded_window):
    w = loaded_window
    before = copy.deepcopy(w.settings)
    w.canvas.select_all()
    w.canvas.lock_selection()
    QTest.mouseClick(w.sidebar.auto_place, Qt.LeftButton)
    assert 'Unlock' in w.statusBar().currentMessage()
    assert w.canvas.locked == {0, 1}
    w.canvas.unlock_selection()
    QTest.mouseClick(w.sidebar.auto_place, Qt.LeftButton)
    assert 'No clear keyboard' in w.statusBar().currentMessage()
    assert w.settings == before and w.undo_stack.count() == 0


def test_auto_placement_on_video_undo_profile_and_export(window, tmp_path, monkeypatch):
    import cv2
    import mido
    import numpy as np
    from video2midi.detection import DetectionRegion
    from video2midi.settings import load_settings

    w = window
    path = tmp_path/'keyboard.avi'
    image = np.zeros((360, 1040, 3), np.uint8)
    image[200:340] = 240
    for boundary in range(1, 52):
        if boundary % 7 not in (2, 5):
            x = boundary * 20
            image[200:280, x-6:x+6] = 10
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'FFV1'), 20, (1040, 360))
    assert writer.isOpened()
    for i in range(20):
        frame = image.copy()
        if 4 <= i < 12:
            # A0, A#0, middle C, C8.
            for x, y in [(10, 310), (20, 240), (470, 310), (1030, 310)]:
                frame[y-20:y+20, x-5:x+5] = (50, 200, 100)
        writer.write(frame)
    writer.release()
    w.settings.calibration_width, w.settings.calibration_height = 520, 180
    w.settings.keyp_colors[0] = [100, 200, 50]
    w.settings.keyp_delta = 5
    w.settings.detection_mode = 'legacy'
    w.open_video(path)
    wait_until(lambda: w.image is not None)
    before = copy.deepcopy(w.settings)
    w.canvas.set_zoom_native(2)
    w.toggle_play()
    QTest.mouseClick(w.sidebar.auto_place, Qt.LeftButton)
    assert not w.play_timer.isActive()
    assert w.undo_stack.count() == 1
    assert w.settings.keys_pos_cnt == len(w.settings.keys_pos) == 88
    assert w.settings.first_midi == 21
    assert w.sidebar.controls['first_note'][0].currentText() == 'A'
    assert w.calibration.pixel(39) == pytest.approx((470, 300), abs=3)
    assert DetectionRegion.from_calibration(w.calibration).strike_y == pytest.approx(200, abs=2)
    w.select_row(True)
    assert len(w.canvas.selection) == 36 and 3 not in w.canvas.selection
    assert 'MIDI 22–106' in w.selection_label.text()
    w.undo_stack.undo()
    assert w.settings == before
    w.undo_stack.redo()
    w.calibration_path = tmp_path/'keyboard.ini'
    assert w.save_calibration()
    assert load_settings(w.calibration_path) == w.settings
    errors = []
    monkeypatch.setattr(w, 'show_error', errors.append)
    w.output_path = tmp_path/'auto.mid'
    w.output_edit.setText(str(w.output_path))
    w.start_conversion()
    assert not w.sidebar.auto_place.isEnabled()
    wait_until(lambda: not w._converting)
    assert not errors
    notes = [msg.note for msg in mido.MidiFile(w.output_path) if msg.type == 'note_on' and msg.velocity]
    assert sorted(notes) == [21, 22, 60, 108]


def test_shortcuts_dialog_lists_reconfigured_shortcuts(window, monkeypatch):
    shown = []
    monkeypatch.setattr(QtWidgets.QMessageBox, 'information', lambda parent, title, text: shown.append((title, text)))
    window.show_shortcuts()
    assert len(shown) == 1
    title, text = shown[0]
    assert title == 'Shortcuts'
    for expected in ('Ctrl + Wheel', 'Alt + Wheel', 'Shift + ← / →', 'Ctrl + Shift + ← / →', 'Shift + ↑ / ↓', 'L / U'):
        assert expected in text


def test_branding_empty_state_and_panel_collapse(window, loaded_window):
    # Empty state: video2pianonotes branding, empty overlay active, all accordions collapsed
    assert window.windowTitle() == 'video2pianonotes[*]'
    assert not window.windowIcon().isNull()
    assert window.stage_stack.currentWidget() is window.empty_overlay
    assert not window.sidebar.keyboard_section.is_expanded()
    assert not window.sidebar.detection_section.is_expanded()
    assert not window.sidebar.color_section.is_expanded()
    assert not window.sidebar.output_section.is_expanded()

    # Loaded state: filename + video2pianonotes title, canvas active, Detection/Color/Output expanded, Keyboard collapsed
    assert loaded_window.windowTitle() == 'piano.avi — video2pianonotes[*]'
    assert loaded_window.stage_stack.currentWidget() is loaded_window.canvas
    assert not loaded_window.sidebar.keyboard_section.is_expanded()
    assert loaded_window.sidebar.detection_section.is_expanded()
    assert loaded_window.sidebar.color_section.is_expanded()
    assert loaded_window.sidebar.output_section.is_expanded()

    # Right panel collapse toggle hides/restores inspector cleanly
    loaded_window.panel_toggle_button.setChecked(False)
    assert not loaded_window.sidebar.isVisible()
    loaded_window.panel_toggle_button.setChecked(True)
    assert loaded_window.sidebar.isVisible()


def test_obsidian_controls_mode_toggle_color_rows_and_needle_slider(loaded_window):
    w = loaded_window
    # Mode toggle switches between legacy (clip default) and adaptive via undo stack
    assert w.settings.detection_mode == 'legacy'
    w.sidebar.mode_toggle.modeChanged.emit('adaptive')
    assert w.settings.detection_mode == 'adaptive'
    w.undo_stack.undo()
    assert w.settings.detection_mode == 'legacy'
    w.undo_stack.redo()
    assert w.settings.detection_mode == 'adaptive'

    # Color map row selection & inline channel combo commit through undo stack
    row0 = w.sidebar.color_rows[0]
    row0.channel_combo.setCurrentIndex(2)  # Ch 3 -> 0-based channel 2
    assert w.settings.keyp_colors_channel[0] == 2
    w.undo_stack.undo()
    assert w.settings.keyp_colors_channel[0] == 0

    # Needle slider commits sensitivity edits through undo stack
    w.sidebar.delta_slider.setValue(42)
    w.sidebar.delta_slider.editingFinished.emit()
    assert w.settings.keyp_delta == 42
    w.undo_stack.undo()
    assert w.settings.keyp_delta == 20


def test_auto_octave_gui_summary_manual_override_and_config_save(loaded_window, tmp_path):
    from video2midi.engine import ConversionResult
    from video2midi.settings import SHARED_DEFAULT_CONFIG, load_settings, save_settings

    w = loaded_window
    per_video_cfg = tmp_path/'song.mp4.ini'
    save_settings(per_video_cfg, w.settings)
    w.calibration_path = per_video_cfg

    # Enable auto-detect base octave and verify header summary cue.
    w.apply_changes({'auto_octave': True, 'octave': 3}, 'Enable auto octave')
    w.undo_stack.setClean()
    assert w.sidebar.auto_octave_check.isChecked()
    assert 'Auto oct' in w.sidebar.keyboard_section.summary_label.text()

    # Auto-detected result updates spinbox/summary and persists to per-video config.
    result = ConversionResult(
        'saved', (tmp_path/'out.mid',), 24,
        'Saved 24 notes (base octave: 2, auto — 24 notes, MIDI 36–84, median 60.0)',
        octave=2, octave_source='auto', octave_reason='24 notes, MIDI 36–84, median 60.0',
    )
    w.complete_conversion(result)
    assert w.settings.octave == 2
    assert w.settings.auto_octave is True
    assert w.sidebar.controls['octave'][0].value() == 2
    saved = load_settings(per_video_cfg)
    assert saved.octave == 2 and saved.auto_octave is True

    # Shared default .v2m.ini is never overwritten by auto-detection.
    before_shared = SHARED_DEFAULT_CONFIG.read_bytes()
    w.calibration_path = SHARED_DEFAULT_CONFIG
    w.complete_conversion(result)
    assert SHARED_DEFAULT_CONFIG.read_bytes() == before_shared

    # Editing Oct spinbox directly switches to manual override in one undo step.
    w.calibration_path = per_video_cfg
    w.sidebar.emit_change('octave', 4)
    assert w.settings.octave == 4
    assert w.settings.auto_octave is False
    assert 'Auto oct' not in w.sidebar.keyboard_section.summary_label.text()
    w.undo_stack.undo()
    assert w.settings.octave == 2
    assert w.settings.auto_octave is True
