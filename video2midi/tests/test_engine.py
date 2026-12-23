"""Headless conversion boundaries and cancellation behavior."""

import importlib.util
from pathlib import Path
import subprocess
import sys

import pytest

from engine_cases import case_settings, create_source


@pytest.fixture
def conversion(tmp_path):
    assert importlib.util.find_spec('video2midi.engine') is not None, 'The headless conversion engine is missing'
    from video2midi.engine import ConversionRequest
    from video2midi.prefs import VideoSettings

    source = tmp_path / 'video.avi'
    create_source(source, 'plain')
    settings, runtime = case_settings('plain')
    return ConversionRequest(source, tmp_path / 'output.mid', VideoSettings(**settings, **runtime))


def test_engine_import_needs_no_display_libraries():
    script = """
import sys
from importlib.abc import MetaPathFinder
class NoDisplay(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in ('pygame', 'OpenGL', 'PySide6'):
            raise AssertionError('display import: ' + fullname)
sys.meta_path.insert(0, NoDisplay())
import video2midi.engine
"""
    result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_metadata_reads_source_dimensions_and_frame_count(conversion):
    from video2midi.engine import inspect_video
    info = inspect_video(conversion.source)
    assert (info.path, info.width, info.height, info.fps, info.frame_count) == (conversion.source, 160, 80, 25, 48)


def test_piano_starting_on_a0_exports_correct_pitches(conversion):
    import mido
    from video2midi.engine import convert_video
    conversion.settings.first_note = 9
    conversion.settings.octave = 1
    convert_video(conversion)
    notes = [msg.note for msg in mido.MidiFile(conversion.output) if msg.type == 'note_on' and msg.velocity]
    assert sorted(notes) == [21, 22, 23, 24]


def test_channel_only_success_message_names_a_generated_file(conversion):
    from dataclasses import replace
    from video2midi.engine import convert_video
    conversion.settings.save_to_disk_per_channel = True
    conversion.settings.keyp_colors_channel = [0]*len(conversion.settings.keyp_colors)
    result = convert_video(replace(conversion, explicit_output=False))
    assert len(result.outputs) == 1
    assert str(result.outputs[0]) in result.message
    assert not conversion.output.exists()


def test_cancel_before_start_creates_no_output_directory(conversion):
    from video2midi.engine import ConversionRequest, convert_video
    output = conversion.output.parent / 'not-created' / 'result.mid'
    result = convert_video(ConversionRequest(conversion.source, output, conversion.settings), stop_requested=lambda: 'cancel')
    assert (result.status, result.outputs, result.note_count) == ('cancelled', (), 0)
    assert not output.parent.exists()


def test_cancel_after_detecting_notes_preserves_existing_output(conversion):
    from video2midi.engine import convert_video
    conversion.output.write_bytes(b'previous output')
    polls = 0
    def stop():
        nonlocal polls
        polls += 1
        return 'cancel' if polls == 10 else None
    result = convert_video(conversion, stop_requested=stop)
    assert result.status == 'cancelled'
    assert result.outputs == ()
    assert conversion.output.read_bytes() == b'previous output'


def test_cancel_at_final_progress_preserves_existing_output(conversion):
    from video2midi.engine import convert_video
    conversion.output.write_bytes(b'previous output')
    stop = None
    def progress(processed, total):
        nonlocal stop
        if processed == total:
            stop = 'cancel'
    result = convert_video(conversion, report_progress=progress, stop_requested=lambda: stop)
    assert (result.status, result.outputs) == ('cancelled', ())
    assert conversion.output.read_bytes() == b'previous output'


def test_partial_at_final_progress_saves_completed_notes_as_partial(conversion):
    from video2midi.engine import convert_video
    stop = None
    def progress(processed, total):
        nonlocal stop
        if processed == total:
            stop = 'partial'
    result = convert_video(conversion, report_progress=progress, stop_requested=lambda: stop)
    assert (result.status, result.note_count) == ('partial', 4)
    assert conversion.output.exists()


def test_partial_before_start_has_no_notes_or_output_directory(conversion):
    from video2midi.engine import ConversionRequest, convert_video
    output = conversion.output.parent / 'not-created' / 'result.mid'
    result = convert_video(ConversionRequest(conversion.source, output, conversion.settings), stop_requested=lambda: 'partial')
    assert (result.status, result.outputs, result.note_count) == ('empty', (), 0)
    assert not output.parent.exists()


def test_partial_stop_flushes_after_last_processed_frame(conversion):
    from video2midi.engine import convert_video
    import pretty_midi
    # At 150 BPM every 25 FPS boundary has an integral MIDI tick.
    conversion.settings.tempo = 150
    polls = 0
    def stop():
        nonlocal polls
        polls += 1
        return 'partial' if polls == 8 else None
    result = convert_video(conversion, stop_requested=stop)
    notes = [note for instrument in pretty_midi.PrettyMIDI(str(conversion.output)).instruments for note in instrument.notes]
    assert (result.status, result.note_count, result.outputs) == ('partial', 3, (conversion.output,))
    assert sorted((note.pitch, round(note.start, 5), round(note.end, 5)) for note in notes) == [
        (48, .12, .32), (49, .12, .32), (50, .28, .32),
    ]


def test_empty_conversion_does_not_replace_existing_output(conversion):
    from video2midi.engine import convert_video
    conversion.settings.keyp_colors = [[0, 0, 0], [0, 0, 0]]
    conversion.output.write_bytes(b'previous output')
    result = convert_video(conversion)
    assert (result.status, result.outputs, result.note_count) == ('empty', (), 0)
    assert conversion.output.read_bytes() == b'previous output'


def test_conversion_reports_throttled_progress_and_completion(conversion, monkeypatch):
    from video2midi import engine
    elapsed = 0
    def monotonic():
        nonlocal elapsed
        elapsed += .01
        return elapsed
    monkeypatch.setattr(engine.time, 'monotonic', monotonic)
    progress = []
    result = engine.convert_video(conversion, report_progress=lambda processed, total: progress.append((processed, total)))
    assert result.status == 'saved'
    assert progress[-1] == (47, 47)
    assert all(total == 47 for _, total in progress)
    assert [processed for processed, _ in progress] == sorted(set(processed for processed, _ in progress))
    assert 2 <= len(progress) <= 8


def test_nonexplicit_output_avoids_existing_name_and_preserves_per_channel_only_semantics(conversion):
    from video2midi.engine import ConversionRequest, convert_video
    conversion.output.write_bytes(b'previous output')
    conversion.settings.save_to_disk_per_channel = True
    result = convert_video(ConversionRequest(conversion.source, conversion.output, conversion.settings, explicit_output=False))
    assert result.status == 'saved'
    assert [path.name for path in result.outputs] == ['output_0_channel_3.mid', 'output_0_channel_6.mid']
    assert conversion.output.read_bytes() == b'previous output'
    assert not (conversion.output.parent / 'output_0.mid').exists()


def test_nonexplicit_per_channel_output_avoids_existing_channel_files(conversion):
    from video2midi.engine import ConversionRequest, convert_video
    existing = conversion.output.with_name('output_channel_3.mid')
    existing.write_bytes(b'previous channel output')
    conversion.settings.save_to_disk_per_channel = True
    result = convert_video(ConversionRequest(conversion.source, conversion.output, conversion.settings, explicit_output=False))
    assert [path.name for path in result.outputs] == ['output_0_channel_3.mid', 'output_0_channel_6.mid']
    assert existing.read_bytes() == b'previous channel output'


def test_bad_start_releases_capture_and_creates_no_outputs(conversion, monkeypatch):
    from video2midi import engine
    conversion.settings.startframe = 1000
    original = engine.cv2.VideoCapture
    captures = []
    def capture(path):
        value = original(path)
        captures.append(value)
        return value
    monkeypatch.setattr(engine.cv2, 'VideoCapture', capture)
    with pytest.raises(ValueError, match='start/end'):
        engine.convert_video(conversion)
    assert all(not capture.isOpened() for capture in captures)
    assert not conversion.output.exists()


def test_missing_source_raises_readable_error(tmp_path):
    assert importlib.util.find_spec('video2midi.engine') is not None, 'The headless conversion engine is missing'
    from video2midi.engine import inspect_video
    with pytest.raises((ValueError, OSError), match='open|exist'):
        inspect_video(tmp_path / 'missing.avi')


def test_shared_classifier_preserves_preview_spark_state_and_export_split(conversion):
    from video2midi.calibration import Calibration
    from video2midi.engine import classify_frame
    import numpy as np
    image = np.zeros((80, 160, 3), dtype=np.uint8)
    image[40, 12] = (50, 200, 100)
    conversion.settings.use_sparks = True
    conversion.settings.split_key = 1
    calibration = Calibration(conversion.settings, 160, 80)
    preview = classify_frame(image, conversion.settings, calibration, preview=True)
    export = classify_frame(image, conversion.settings, calibration)
    assert (preview[0].state, preview[0].channel) == (2, 2)
    assert export[0].state == 0
    image[16, 12] = (255, 255, 255)
    export = classify_frame(image, conversion.settings, calibration)
    assert (export[0].state, export[0].channel) == (1, 1)


def test_auto_octave_detects_or_falls_back_and_respects_manual_override(conversion):
    import mido
    from video2midi.engine import convert_video

    # Manual override stays exact (plain case has 4 notes at keys 0, 1, 2, 3).
    conversion.settings.octave = 1
    conversion.settings.auto_octave = False
    manual = convert_video(conversion)
    assert (manual.octave, manual.octave_source) == (1, 'manual')
    assert sorted(m.note for m in mido.MidiFile(conversion.output) if m.type == 'note_on' and m.velocity) == [12, 13, 14, 15]

    # Auto mode picks octave placing keys [0, 1, 2, 3] near Middle C (octave 5 -> MIDI 60..63).
    conversion.settings.octave = 3
    conversion.settings.auto_octave = True
    auto = convert_video(conversion)
    assert auto.octave_source == 'auto'
    assert auto.octave == 5
    assert 'auto' in auto.message
    assert sorted(m.note for m in mido.MidiFile(conversion.output) if m.type == 'note_on' and m.velocity) == [60, 61, 62, 63]

    # With fewer than 4 notes (partial stop after 3 notes), falls back to 3.
    polls = 0
    def stop():
        nonlocal polls
        polls += 1
        return 'partial' if polls == 8 else None
    conversion.settings.octave = 3
    conversion.settings.auto_octave = True
    fallback = convert_video(conversion, stop_requested=stop)
    assert (fallback.octave, fallback.octave_source) == (3, 'fallback')
    assert 'fallback' in fallback.message
    assert sorted(m.note for m in mido.MidiFile(conversion.output) if m.type == 'note_on' and m.velocity) == [36, 37, 38]
