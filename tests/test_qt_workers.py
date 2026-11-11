"""Workers own captures and finish threads without blocking the Qt event loop."""

import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import threading
import time

import numpy as np
import pytest

pytest.importorskip('PySide6')
from PySide6.QtCore import QTimer
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from video2midi.gui.workers import ConversionController, PreviewController


@pytest.fixture(scope='session')
def app():
    return QApplication.instance() or QApplication([])


def until(app, predicate, timeout=5000):
    deadline = time.monotonic() + timeout / 1000
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        QTest.qWait(2)
    assert predicate(), 'Qt worker did not reach the expected state'


@pytest.fixture
def video(tmp_path):
    import cv2
    path = tmp_path / 'frames.avi'
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'FFV1'), 10, (32, 24))
    assert writer.isOpened()
    for index in range(20):
        writer.write(np.full((24, 32, 3), index, np.uint8))
    writer.release()
    return path


def test_preview_owns_frame_indices_coalesces_seek_and_shuts_down(app, video):
    controller = PreviewController()
    frames, loaded, errors = QSignalSpy(controller.frameReady), QSignalSpy(controller.loaded), QSignalSpy(controller.error)
    try:
        controller.open(str(video))
        until(app, lambda: frames.count() == 1 or errors.count())
        assert errors.count() == 0
        assert loaded.at(0)[0].frame_count == 20
        controller.seek(3)
        controller.seek(6)
        controller.seek(11)
        until(app, lambda: frames.count() > 1 and frames.at(frames.count() - 1)[0] == 11)
        assert frames.at(frames.count() - 1)[1][0, 0, 0] == 11
        assert all(frames.at(i)[0] not in (3, 6) for i in range(1, frames.count()))
        controller.seek(12)
        until(app, lambda: frames.at(frames.count() - 1)[0] == 12)
        assert frames.at(frames.count() - 1)[1][0, 0, 0] == 12
    finally:
        controller.shutdown()
        until(app, lambda: not controller.is_running)


def test_preview_bad_source_is_reported_and_recovery_is_possible(app, video):
    controller = PreviewController()
    errors, loaded = QSignalSpy(controller.error), QSignalSpy(controller.loaded)
    try:
        controller.open(str(video.parent / 'missing.avi'))
        until(app, lambda: errors.count() == 1)
        controller.open(str(video))
        until(app, lambda: loaded.count() == 1)
    finally:
        controller.shutdown()
        until(app, lambda: not controller.is_running)


@pytest.mark.parametrize('mode', ['partial', 'cancel'])
def test_conversion_stop_is_thread_safe_and_gui_remains_responsive(app, monkeypatch, mode):
    import video2midi.engine as engine
    from types import SimpleNamespace
    entered = threading.Event()
    observed = []

    def conversion(request, report_progress, stop_requested):
        entered.set()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            stop = stop_requested()
            if stop:
                observed.append(stop)
                return SimpleNamespace(status=stop, outputs=(), note_count=0, message='')
            time.sleep(.001)
        raise RuntimeError('stop request never reached the conversion thread')

    monkeypatch.setattr(engine, 'convert_video', conversion)
    controller = ConversionController()
    finished = QSignalSpy(controller.finished)
    ticks = []
    timer = QTimer()
    timer.setInterval(1)
    timer.timeout.connect(lambda: ticks.append(True))
    timer.start()
    try:
        controller.start(SimpleNamespace())
        until(app, entered.is_set)
        controller.stop(mode)
        until(app, lambda: finished.count() == 1 and not controller.is_running)
        assert finished.at(0)[0].status == mode
        assert observed == [mode]
        assert ticks
    finally:
        timer.stop()
        controller.shutdown()
        until(app, lambda: not controller.is_running)


def test_classification_snapshots_edits_and_discards_seek_stale_results(app, video, monkeypatch):
    from video2midi.calibration import Calibration
    from video2midi.prefs import VideoSettings
    import video2midi.engine as engine
    settings = VideoSettings()
    settings.keys_pos_cnt = 1
    settings.keys_pos = [[10, 10]]
    settings.xoffset_whitekeys = settings.yoffset_whitekeys = 0
    settings.keyp_colors = [[1, 1, 1]]
    settings.keyp_delta = 2
    calibration = Calibration(settings, 32, 24)
    entered, release, fail = threading.Event(), threading.Event(), threading.Event()
    classify = engine.classify_frame

    def slow_classify(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        if fail.is_set():
            raise ValueError('obsolete classification request')
        return classify(*args, **kwargs)

    monkeypatch.setattr(engine, 'classify_frame', slow_classify)
    controller = PreviewController()
    frames, detections = QSignalSpy(controller.frameReady), QSignalSpy(controller.detectionReady)
    errors = QSignalSpy(controller.error)
    try:
        controller.open(str(video))
        until(app, lambda: frames.count() == 1)
        controller.classify(calibration)
        until(app, entered.is_set)
        settings.keyp_colors[0][:] = [200, 200, 200]
        release.set()
        until(app, lambda: detections.count() == 1)
        assert detections.at(0)[0][0].color == (1, 1, 1)
        assert detections.at(0)[0][0].state == 1
        entered.clear()
        release.clear()
        fail.set()
        controller.classify(calibration)
        until(app, entered.is_set)
        controller.seek(11)
        release.set()
        until(app, lambda: frames.at(frames.count() - 1)[0] == 11)
        assert detections.count() == 1
        assert errors.count() == 0
    finally:
        release.set()
        controller.shutdown()
        until(app, lambda: not controller.is_running)


def test_conversion_error_still_finishes_thread_and_allows_restart(app, monkeypatch):
    import video2midi.engine as engine
    from types import SimpleNamespace

    def fail(*args):
        raise ValueError('controlled decoder failure')

    monkeypatch.setattr(engine, 'convert_video', fail)
    controller = ConversionController()
    errors = QSignalSpy(controller.error)
    controller.start(SimpleNamespace())
    until(app, lambda: errors.count() == 1 and not controller.is_running)
    assert 'controlled decoder failure' in errors.at(0)[0]
    controller.start(SimpleNamespace())
    until(app, lambda: errors.count() == 2 and not controller.is_running)


def test_failed_replacement_preserves_loaded_capture(app, video):
    controller = PreviewController()
    frames, errors = QSignalSpy(controller.frameReady), QSignalSpy(controller.error)
    try:
        controller.open(str(video))
        until(app, lambda: frames.count() == 1)
        controller.open(str(video.parent / 'missing.avi'))
        until(app, lambda: errors.count() == 1)
        controller.seek(8)
        until(app, lambda: frames.at(frames.count() - 1)[0] == 8)
        assert frames.at(frames.count() - 1)[1][0, 0, 0] == 8
        assert errors.count() == 1
    finally:
        controller.shutdown()
        until(app, lambda: not controller.is_running)


def test_stale_success_then_latest_open_failure_restores_committed_source(app, tmp_path, monkeypatch):
    import cv2
    import video2midi.engine as engine
    old, stale = tmp_path / 'old.avi', tmp_path / 'stale.avi'
    for path, value in [(old, 10), (stale, 200)]:
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'FFV1'), 10, (32, 24))
        assert writer.isOpened()
        for _ in range(6):
            writer.write(np.full((24, 32, 3), value, np.uint8))
        writer.release()
    entered, release = threading.Event(), threading.Event()
    inspect = engine.inspect_video

    def slow_inspect(path):
        if str(path) == str(stale):
            entered.set()
            assert release.wait(3)
        return inspect(path)

    monkeypatch.setattr(engine, 'inspect_video', slow_inspect)
    controller = PreviewController()
    loaded = QSignalSpy(controller.loaded)
    frames, errors = QSignalSpy(controller.frameReady), QSignalSpy(controller.error)
    try:
        controller.open(str(old))
        until(app, lambda: frames.count() == 1)
        assert frames.at(0)[1][0, 0, 0] == 10
        controller.open(str(stale))
        until(app, entered.is_set)
        controller.open(str(tmp_path / 'missing.avi'))
        release.set()
        until(app, lambda: errors.count() == 1)
        controller.seek(5)
        until(app, lambda: frames.at(frames.count() - 1)[0] == 5)
        assert frames.at(frames.count() - 1)[1][0, 0, 0] == 10
        assert loaded.count() == 1
        assert str(loaded.at(0)[0].path) == str(old)
    finally:
        release.set()
        controller.shutdown()
        until(app, lambda: not controller.is_running)


def test_repeated_quick_conversions_wait_for_native_thread_cleanup(app, monkeypatch):
    import video2midi.engine as engine
    from types import SimpleNamespace
    monkeypatch.setattr(engine, 'convert_video', lambda *args: SimpleNamespace(status='complete'))
    controller = ConversionController()
    finished = QSignalSpy(controller.finished)
    for count in range(25):
        controller.start(SimpleNamespace())
        until(app, lambda: not controller.is_running)
        assert finished.count() == count + 1
