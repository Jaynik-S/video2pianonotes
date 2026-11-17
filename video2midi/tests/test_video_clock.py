"""Decoder metadata is an estimate; actual samples define adaptive ranges."""
from dataclasses import replace

import cv2
import pytest

from video2midi.engine import convert_video
from video2midi.tests.test_adaptive_conversion import options, request
from tools.benchmark_detection import read_midi


def reported_count(monkeypatch, count):
    import video2midi.engine as engine
    real_capture = cv2.VideoCapture

    class MetadataCapture:
        def __init__(self, path):
            self.capture = real_capture(path)
        def get(self, prop):
            return count if prop == cv2.CAP_PROP_FRAME_COUNT else self.capture.get(prop)
        def read(self): return self.capture.read()
        def set(self, *args): return self.capture.set(*args)
        def isOpened(self): return self.capture.isOpened()
        def release(self): self.capture.release()
    monkeypatch.setattr(engine.cv2, 'VideoCapture', MetadataCapture)


@pytest.mark.parametrize('count', [0, 18, 200])
@pytest.mark.parametrize('end', [-1, 71])
def test_adaptive_decodes_requested_samples_despite_inaccurate_reported_count(tmp_path, monkeypatch, count, end):
    job = request(tmp_path, [(0, .8, 3.)], settings=replace(options(), endframe=end))
    reported_count(monkeypatch, count)
    progress = []
    result = convert_video(job, lambda done, total: progress.append((done, total)))
    assert result.note_count == 1
    note = read_midi(job.output)[0]
    assert (note.start, note.end) == pytest.approx((.8, 2.4), abs=.025)
    assert progress[-1] == (72, 72)
    assert all(done <= total for done, total in progress)


@pytest.mark.parametrize('count', [10, 200])
def test_explicit_end_is_inclusive_without_metadata_clamping(tmp_path, monkeypatch, count):
    job = request(tmp_path, [(0, .8, 3.)], settings=replace(options(), startframe=30, endframe=35))
    reported_count(monkeypatch, count)
    progress = []
    assert convert_video(job, lambda done, total: progress.append((done, total))).note_count == 1
    note = read_midi(job.output)[0]
    assert (note.start, note.end) == pytest.approx((1., 1.2), abs=.025)
    assert progress[-1] == (6, 6)


def test_explicit_overreported_range_preserves_unprocessed_progress(tmp_path, monkeypatch):
    job = request(tmp_path, [(0, .8, 3.)], settings=replace(options(), endframe=100))
    reported_count(monkeypatch, 200)
    progress = []
    assert convert_video(job, lambda done, total: progress.append((done, total))).note_count == 1
    assert progress[-1] == (72, 101)
    assert read_midi(job.output)[0].end == pytest.approx(2.4, abs=.025)


@pytest.mark.parametrize('count', [0, 10, 200])
def test_selected_start_beyond_actual_eof_fails_without_output(tmp_path, monkeypatch, count):
    job = request(tmp_path, settings=replace(options(), startframe=90))
    reported_count(monkeypatch, count)
    with pytest.raises(OSError, match='start frame 90'):
        convert_video(job)
    assert not job.output.exists()


@pytest.mark.parametrize('stop', ['cancel', 'partial'])
def test_stop_while_skipping_unprocessed_frames_never_reports_completion(tmp_path, monkeypatch, stop):
    job = request(tmp_path, settings=replace(options(), startframe=90))
    reported_count(monkeypatch, 200)
    progress, polls = [], 0
    def poll():
        nonlocal polls
        polls += 1
        return stop if polls == 6 else None
    result = convert_video(job, lambda done, total: progress.append((done, total)), poll)
    assert result.status == ('cancelled' if stop == 'cancel' else 'empty')
    assert progress == [(0, 110)]
    assert not job.output.exists()

@pytest.mark.parametrize('milliseconds', [None, float('nan'), float('inf'), -1., 0., 999.])
def test_clock_rejects_missing_nonfinite_duplicate_and_backward_samples(milliseconds):
    from video2midi.video_clock import PresentationClock
    class Samples:
        def read(self): return True, object()
        def get(self, prop): return milliseconds
    clock = PresentationClock(30.)
    clock.previous = 1.
    with pytest.raises(ValueError, match='timestamp.*presentation clock'):
        clock.read(Samples())


@pytest.mark.parametrize('timestamps,boundary', [([7.], 7.1), ([7., 7.03, 7.11], 7.19)])
def test_clock_eof_tail_uses_last_actual_positive_interval(timestamps, boundary):
    from video2midi.video_clock import PresentationClock
    class Samples:
        def __init__(self): self.index = -1
        def read(self):
            self.index += 1
            return (True, object()) if self.index < len(timestamps) else (False, None)
        def get(self, prop): return timestamps[self.index]*1000
    capture, clock = Samples(), PresentationClock(10.)
    for timestamp in timestamps:
        assert clock.read(capture)[1] == pytest.approx(timestamp)
    assert clock.read(capture) == (None, None)
    assert clock.eof_boundary() == pytest.approx(boundary)


@pytest.mark.parametrize('mode', ['adaptive', 'legacy'])
def test_zero_count_is_adaptive_only_without_changing_inspection_contract(tmp_path, monkeypatch, mode):
    from video2midi.engine import inspect_video
    job = request(tmp_path, duration=1/30, settings=replace(options(), detection_mode=mode))
    reported_count(monkeypatch, 0)
    with pytest.raises(ValueError, match='frame count'):
        inspect_video(job.source)
    if mode == 'legacy':
        with pytest.raises(ValueError, match='frame count'):
            convert_video(job)
    else:
        progress = []
        assert convert_video(job, lambda done,total: progress.append((done,total))).status == 'empty'
        assert progress[-1] == (1, 1)
