import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import copy
import subprocess
import sys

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
    assert window.sidebar.findChild(QtWidgets.QWidget, 'tempo') is not None
    assert window.sidebar.findChild(QtWidgets.QWidget, 'keyp_delta') is not None
    assert window.canvas.selection == set()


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
    settings = VideoSettings(autoclose=False, octave=4, keys_pos_cnt=2,
        keys_pos=[[8, 32], [16, 32]], xoffset_whitekeys=0, yoffset_whitekeys=0,
        keyp_colors=[[100, 200, 50]], keyp_colors_channel=[0], keyp_colors_channel_prog=[0],
        keyp_delta=20, minimal_duration=.01)
    return path, settings


def wait_until(predicate, timeout=5000):
    for _ in range(timeout//10):
        if predicate():
            return
        QTest.qWait(10)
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
    payload = json.loads((tmp_path/'data/annotations/piano.json').read_text())
    assert midi.exists()
    assert [n['pitch_midi'] for n in payload['notes']] == [48, 49]
    assert (tmp_path/'data/annotations/piano.txt').exists()
    assert (tmp_path/'data/annotations/piano.html').exists()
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
