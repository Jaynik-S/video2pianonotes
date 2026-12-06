"""Geometrically rendered lossless source -> public engine -> MIDI -> annotations."""

from dataclasses import replace

import cv2
import mido
import numpy as np
import pytest

from midi2annotations.main import run_pipeline, run_render_pipeline
from video2midi.engine import ConversionRequest, convert_video
from video2midi.prefs import VideoSettings
from video2midi.settings import load_settings, save_settings, validate_settings
from tools.benchmark_detection import read_midi


def options(**changes):
    assert 'detection_mode' in VideoSettings.__dataclass_fields__, 'Adaptive mode and real routing are missing'
    return VideoSettings(detection_mode='adaptive', octave=4, startframe=0,
                         xoffset_whitekeys=0, yoffset_whitekeys=0,
                         keys_pos=[[40, 150], [55, 140], [70, 150], [85, 140], [100, 150]],
                         keys_pos_cnt=5, strike_y=130, analysis_top=10, analysis_bottom=110,
                         minimal_duration=0., keyp_colors=[[230, 60, 90], [40, 190, 220]],
                         keyp_colors_channel=[2, 5], keyp_colors_channel_prog=[10, 42],
                         keyp_delta=20, **changes)


def source(path, events, *, duration=2.4, fps=30, style='filled', cadence=1, drop=()):
    """Each event is key, onset, duration; pixels follow independent physical geometry."""
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'FFV1'), fps, (160, 180))
    assert writer.isOpened(), 'FFV1 lossless fixture codec is unavailable'
    for frame in range(round(duration*fps)):
        image = np.full((180, 160, 3), 25, np.uint8)
        time = (frame//cadence*cadence+(cadence-1)/2)/fps
        if frame not in drop:
            for key, onset, length in events:
                bottom = round(130+100*(time-onset))
                top = round(130+100*(time-onset-length))
                x = [40, 55, 70, 85, 100][key]
                rgb = (230, 60, 90) if key == 0 else (40, 190, 220)
                if style == 'gradient':
                    rgb = (50+frame*2, 190, 220)
                color = tuple(reversed(rgb))
                if style == 'alpha':
                    color = tuple(round(.35*v+.65*25) for v in color)
                # Draw the complete falling rectangle; neither rendering nor truth
                # depends on analysis ROI, detection thresholds or sample pixels.
                if top < 180 and bottom > 0:
                    cv2.rectangle(image, (x-9, top), (x+8, bottom-1), color,
                                  2 if style == 'outline' else -1)
        writer.write(image)
    writer.release()


def request(tmp_path, events=((0, 1., .4),), *, style='filled', duration=2.4,
            cadence=1, drop=(), settings=None):
    video = tmp_path/'falling.avi'
    source(video, events, duration=duration, style=style, cadence=cadence, drop=drop)
    return ConversionRequest(video, tmp_path/'notes.mid', settings or options())


def test_mode_roundtrip_and_old_profiles_default_to_adaptive(tmp_path):
    chosen = options()
    path = tmp_path/'profile.ini'
    save_settings(path, chosen)
    assert load_settings(path).detection_mode == 'adaptive'
    assert load_settings(path).detection_version == 1
    chosen.detection_mode = 'legacy'
    save_settings(path, chosen)
    assert load_settings(path).detection_mode == 'legacy'
    path.write_text('[options]\nmidi_track_name=Old\n')
    chosen.tempo = 151
    loaded = load_settings(path, chosen)
    assert loaded.detection_mode == 'adaptive'
    assert loaded.tempo == 151
    assert chosen.detection_mode == 'legacy'
    assert load_settings(tmp_path/'absent.ini', chosen).detection_mode == 'adaptive'
    assert VideoSettings().detection_mode == 'adaptive'


@pytest.mark.parametrize('name,value', [('detection_mode', 'auto'), ('detection_version', 2),
                                       ('detection_version', 1.5), ('detection_version', float('nan'))])
def test_invalid_mode_version_rejected(name, value):
    chosen = options()
    setattr(chosen, name, value)
    with pytest.raises(ValueError, match='detection'):
        validate_settings(chosen)


@pytest.mark.parametrize('style', ['filled', 'outline', 'alpha', 'gradient'])
def test_actual_adaptive_video_path_recognizes_geometry_and_exports_annotations(tmp_path, style):
    job = request(tmp_path, [(0, .9, .2), (4, .9, .5), (0, 1.2, .18)], style=style)
    result = convert_video(job)
    assert (result.status, result.note_count) == ('saved', 3)
    # Independently measured edges can differ by a MIDI tick within a chord.
    # Match by pitch then source time; parser onset ordering is not musical truth.
    notes = sorted(read_midi(job.output), key=lambda note: (note.pitch, note.start))
    assert [n.pitch for n in notes] == [48, 48, 52]
    assert [n.start for n in notes] == pytest.approx([.9, 1.2, .9], abs=.045)
    assert [n.end for n in notes] == pytest.approx([1.1, 1.38, 1.4], abs=.045)
    payload = run_pipeline(job.output, tmp_path/'notes.json')
    assert len(payload['notes']) == 3
    rendered = run_render_pipeline(tmp_path/'notes.json', tmp_path/'notes.txt', tmp_path/'notes.html')
    assert 'LH:' in rendered['ascii']
    assert '<html' in rendered['html']


def test_cadence_occlusion_channel_program_and_per_channel_files(tmp_path):
    job = request(tmp_path, [(0, .9, .65), (4, .9, .4)], cadence=3, drop=(16, 17),
                  settings=options(save_to_disk_per_channel=True))
    result = convert_video(job)
    assert result.note_count == 2
    assert len(result.outputs) == 3
    assert [n.channel for n in read_midi(job.output)] == [2, 5]
    programs = {message.channel: message.program for track in mido.MidiFile(job.output).tracks
                for message in track if message.type == 'program_change'}
    assert programs[2] == 10
    assert programs[5] == 42


def test_selected_mid_note_clips_to_actual_source_start_and_preserves_full_band_hold(tmp_path):
    chosen = replace(options(), startframe=60)
    job = request(tmp_path, [(0, .8, 3.)], duration=4.2, settings=chosen)
    result = convert_video(job)
    assert result.note_count == 1
    note = read_midi(job.output)[0]
    assert (note.start, note.end) == pytest.approx((2., 3.8), abs=.025)


@pytest.mark.parametrize('stop', ['range', 'partial', 'eof'])
def test_hold_flushes_at_selected_exclusive_boundary(tmp_path, stop):
    chosen = options()
    if stop == 'range':
        chosen.endframe = 35
    job = request(tmp_path, [(0, .8, 3.)], duration=1.2 if stop == 'eof' else 2.4, settings=chosen)
    calls = 0
    def poll():
        nonlocal calls
        calls += 1
        return 'partial' if stop == 'partial' and calls == 37 else None
    result = convert_video(job, stop_requested=poll)
    assert result.status == ('partial' if stop == 'partial' else 'saved')
    note = read_midi(job.output)[0]
    assert (note.start, note.end) == pytest.approx((.8, 1.2), abs=.025)


@pytest.mark.parametrize('stop', ['cancel', 'partial'])
def test_stop_from_final_progress_is_honored(tmp_path, stop):
    job = request(tmp_path)
    job.output.write_bytes(b'old MIDI remains')
    requested = None
    def progress(done, total):
        nonlocal requested
        if done == total:
            requested = stop
    result = convert_video(job, progress, lambda: requested)
    assert result.status == ('cancelled' if stop == 'cancel' else 'partial')
    if stop == 'cancel':
        assert job.output.read_bytes() == b'old MIDI remains'
    else:
        assert len(read_midi(job.output)) == 1


def test_cancel_during_warmup_preserves_existing_output(tmp_path):
    job = request(tmp_path, settings=replace(options(), startframe=60))
    job.output.write_bytes(b'old MIDI remains')
    count, progress = 0, []
    def poll():
        nonlocal count
        count += 1
        return 'cancel' if count == 6 else None
    result = convert_video(job, lambda done, total: progress.append(done), poll)
    assert result.status == 'cancelled'
    assert job.output.read_bytes() == b'old MIDI remains'
    assert progress == [0]


def test_adaptive_error_does_not_silently_run_legacy(tmp_path):
    job = request(tmp_path)
    job.settings.analysis_bottom = 140
    with pytest.raises(ValueError, match='analysis'):
        convert_video(job)
    assert not job.output.exists()


def test_force_register_split_overrides_appearance(tmp_path):
    job = request(tmp_path, [(0, .9, .4), (4, .9, .4)], settings=options(split_key=2))
    assert convert_video(job).note_count == 2
    assert [(n.pitch, n.channel) for n in read_midi(job.output)] == [(48, 1), (52, 0)]


def test_scene_cut_discards_pending_attack_and_closes_sounding_hold(tmp_path):
    from video2midi.detection.session import AdaptiveSession
    job = request(tmp_path, [(0, .8, .6), (4, 1.1, .4)], duration=1.4)
    capture = cv2.VideoCapture(str(job.source))
    session = AdaptiveSession(options(), 160, 180)
    session.select_start(0.)
    for frame in range(42):
        ok, image = capture.read()
        assert ok
        # A new shot replaces both falling objects and the complete backdrop.
        if frame >= 30:
            image[:] = 170
        result = session.process(image, frame/30)
        assert result.scene_cut == (frame == 30)
    capture.release()
    notes = session.finish(1.4)
    assert len(notes) == 1
    assert (notes[0].key, notes[0].start_sec, notes[0].duration_sec) == pytest.approx((0, .8, .2), abs=.025)


def test_gradual_backdrop_and_local_glow_changes_preserve_bar_identity(tmp_path):
    from video2midi.detection.session import AdaptiveSession
    job = request(tmp_path, [(0, .9, .5)], duration=1.8)
    capture = cv2.VideoCapture(str(job.source))
    session = AdaptiveSession(options(), 160, 180)
    session.select_start(0.)
    for frame in range(54):
        ok, image = capture.read()
        assert ok
        image = np.minimum(image.astype(np.int16)+frame, 255).astype(np.uint8)
        # A localized glow pulse is deliberately abrupt but occupies little ROI.
        if 18 <= frame < 24:
            image[30:50, 105:145] = 240
        result = session.process(image, frame/30)
        assert not result.scene_cut
    capture.release()
    notes = session.finish(1.8)
    assert len(notes) == 1
    assert (notes[0].start_sec, notes[0].duration_sec) == pytest.approx((.9, .5), abs=.03)


def test_unmoving_full_band_rims_do_not_invent_a_note(tmp_path):
    from video2midi.detection.session import AdaptiveSession
    session = AdaptiveSession(options(), 160, 180)
    session.select_start(0.)
    image = np.full((180, 160, 3), 25, np.uint8)
    cv2.rectangle(image, (31, -10), (48, 200), (90, 60, 230), 2)
    for frame in range(60):
        result = session.process(image, frame/30)
        assert all(track.status == 'tentative' for track in result.tracks)
    assert session.finish(2.) == ()


@pytest.mark.parametrize('style', ['filled', 'outline'])
def test_selected_start_inside_hold_longer_than_warmup_uses_visible_tail_evidence(tmp_path, style):
    job = request(tmp_path, [(0, .8, 6.)], duration=7., style=style,
                  settings=replace(options(), startframe=150))
    result = convert_video(job)
    assert result.note_count == 1
    note = read_midi(job.output)[0]
    assert (note.start, note.end) == pytest.approx((5., 6.8), abs=.04)


@pytest.mark.parametrize('mode', ['absolute', 'stretched'])
def test_converter_uses_decoder_source_timestamps_instead_of_frame_fps(tmp_path, monkeypatch, mode):
    import video2midi.engine as engine
    job = request(tmp_path)
    real_capture = cv2.VideoCapture
    class ClockCapture:
        def __init__(self, path):
            self.capture = real_capture(path)
        def get(self, prop):
            value = self.capture.get(prop)
            if prop == cv2.CAP_PROP_POS_MSEC:
                return value+100000 if mode == 'absolute' else value*1.5
            return value
        def read(self): return self.capture.read()
        def isOpened(self): return self.capture.isOpened()
        def release(self): self.capture.release()
    monkeypatch.setattr(engine.cv2, 'VideoCapture', ClockCapture)
    assert convert_video(job).note_count == 1
    note = read_midi(job.output)[0]
    assert (note.start, note.end) == pytest.approx((101., 101.4) if mode == 'absolute' else (1.5, 2.1), abs=.03)


@pytest.mark.parametrize('bad', [float('nan'), -1., 0.])
def test_bad_decoder_clock_raises_without_output_overwrite(tmp_path, monkeypatch, bad):
    import video2midi.engine as engine
    job = request(tmp_path)
    job.output.write_bytes(b'old MIDI remains')
    real_capture = cv2.VideoCapture
    class BrokenClock:
        def __init__(self, path): self.capture = real_capture(path)
        def get(self, prop): return bad if prop == cv2.CAP_PROP_POS_MSEC else self.capture.get(prop)
        def read(self): return self.capture.read()
        def isOpened(self): return self.capture.isOpened()
        def release(self): self.capture.release()
    monkeypatch.setattr(engine.cv2, 'VideoCapture', BrokenClock)
    with pytest.raises(ValueError, match='timestamp'):
        convert_video(job)
    assert job.output.read_bytes() == b'old MIDI remains'


def test_output_policy_is_separate_from_raw_and_uses_earliest_onset():
    from video2midi.detection.session import output_notes
    from video2midi.transcription import TimedNote
    raw = (TimedNote(4, 5, 3.2, .04), TimedNote(0, 2, 2., 2.))
    chosen = replace(options(), snap_grid=4, minimal_duration=.1)
    assert output_notes(raw, chosen) == (TimedNote(4, 5, 2., .1), TimedNote(0, 2, 1., 2.))
    assert raw[0].start_sec == 3.2 and raw[0].duration_sec == .04
    chosen.ignore_minimal_duration = True
    assert output_notes(raw, chosen) == (TimedNote(0, 2, 1., 2.),)
    chosen.minimal_duration = 0.
    assert output_notes(raw, chosen) == (TimedNote(0, 2, 1., 2.),)


@pytest.mark.parametrize('stop_at', [.1, .5, .79, .8, .85, .9, .95, .99])
@pytest.mark.parametrize('movement', ['freeze', 'reverse'])
def test_actual_observer_session_rejects_stopped_or_reversed_prestrike_motion(stop_at, movement):
    from video2midi.detection.session import AdaptiveSession
    session = AdaptiveSession(options(), 160, 180)
    session.select_start(0.)
    for frame in range(75):
        timestamp = frame/30
        geometry_time = min(timestamp, stop_at) if movement == 'freeze' else min(timestamp, 2*stop_at-timestamp)
        image = np.full((180, 160, 3), 25, np.uint8)
        bottom = round(130+100*(geometry_time-1.))
        top = round(130+100*(geometry_time-1.-.4))
        cv2.rectangle(image, (31, top), (48, bottom-1), (90, 60, 230), -1)
        session.process(image, timestamp)
    assert session.finish(2.5) == ()


@pytest.mark.parametrize('onset,duration,stop_at,speed,count', [
    (1., .4, .95, 100., 0), (.8, .8, .9, 100., 1), (1., .4, .99, 250., 0),
])
def test_frozen_geometry_public_converter_preserves_only_established_sound(tmp_path, onset, duration, stop_at, speed, count):
    video = tmp_path/'frozen.avi'
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*'FFV1'), 30, (160, 180))
    assert writer.isOpened()
    for frame in range(75):
        geometry_time = min(frame/30, stop_at)
        image = np.full((180, 160, 3), 25, np.uint8)
        bottom = round(130+speed*(geometry_time-onset))
        top = round(130+speed*(geometry_time-onset-duration))
        cv2.rectangle(image, (31, top), (48, bottom-1), (90, 60, 230), -1)
        writer.write(image)
    writer.release()
    output = tmp_path/'frozen.mid'
    result = convert_video(ConversionRequest(video, output, options()))
    assert result.note_count == count
    if count:
        note = read_midi(output)[0]
        assert (note.start, note.end) == pytest.approx((.8, 2.5), abs=.025)
    else:
        assert result.status == 'empty'
        assert not output.exists()
