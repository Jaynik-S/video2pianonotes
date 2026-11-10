"""Run the actual GUI entrypoint with only its display and input devices stubbed."""

import copy
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace

import pytest

cv2 = pytest.importorskip('cv2')
np = pytest.importorskip('numpy')
pygame = pytest.importorskip('pygame')
gl = pytest.importorskip('OpenGL.GL')
pretty_midi = pytest.importorskip('pretty_midi')

from video2midi.prefs import prefs


@pytest.fixture
def convert(tmp_path, monkeypatch):
    saved = {k: copy.deepcopy(v) for k, v in vars(prefs).items() if not k.startswith('__')}
    monkeypatch.setenv('SDL_VIDEODRIVER', 'dummy')
    monkeypatch.setenv('SDL_AUDIODRIVER', 'dummy')
    for name in dir(gl):
        if name.startswith('gl') and callable(getattr(gl, name)):
            monkeypatch.setattr(gl, name, lambda *args, **kwargs: 1)
    monkeypatch.setattr(pygame.display, 'set_mode', lambda *args: pygame.Surface((256, 64)))
    monkeypatch.setattr(pygame.display, 'flip', lambda: None)
    monkeypatch.setattr(pygame.display, 'set_caption', lambda *args: None)
    monkeypatch.setattr(pygame.display, 'Info', lambda: SimpleNamespace(current_w=1024, current_h=768))
    calls = 0

    def run(*, held=False, overlap=False, end=None, stop_at=None, cancel=False, debug=False, short=False,
            format_value=None, disable_overlap=False, split_key=None, sync_delta=None, per_channel=False,
            start_frame=1, auto_close=True):
        nonlocal calls
        calls += 1
        video = tmp_path / f'video{calls}.avi'
        frame_count = 24 if short else 160
        writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*'FFV1'), 20, (256, 64))
        assert writer.isOpened(), 'FFV1 fixture codec is unavailable'
        for frame in range(frame_count):
            image = np.zeros((64, 256, 3), np.uint8)
            for key in [0, 16, 19, 24]:
                start = 12 if sync_delta is not None and key == 24 else 4
                until = frame_count if held and key == 24 else (14 if key == 24 else 10)
                if start <= frame < until:
                    left_color = key == 0 and not (disable_overlap and frame >= 7)
                    image[32, 8 + 8*key] = (50, 200, 100) if left_color else (200, 100, 50)
            writer.write(image)
        writer.release()
        config = tmp_path / 'test.ini'
        positions = ','.join(f'{8+8*k}:32' for k in range(25))
        config.write_text(
            f'[options]\noctave=4\nframe_start={start_frame}\nkeys_pos_count=25\nresize=0\n'
            'xoffset_whitekeys=0\nyoffset_whitekeys=0\nsensitivity=20\n'
            'keyp_colors=100:200:50,50:100:200\ncolor_channel_accordance=0,1\n'
            'channel_prog_accordance=0,0\nminimal_note_duration=0.01\n'
            f'notes_overlap={int(overlap)}\nkeys_pos={positions}\n'
            f'debug={int(debug)}\nuse_sparks=0\nrollcheck=0\nuse_alternate_keys=0\n',
        )
        output = tmp_path / f'video{calls}.mid'
        prefs.sync_notes_start_pos = sync_delta is not None
        prefs.sync_notes_start_pos_time_delta = sync_delta if sync_delta is not None else 1.0
        prefs.save_to_disk_per_channel = per_channel
        prefs.autoclose = auto_close
        monkeypatch.setattr(sys, 'argv', ['v2m', str(video), '--config', str(config), '--output-midi', str(output)])
        polls = 0

        def get_events():
            nonlocal polls
            polls += 1
            if format_value is not None:
                if polls == 1:
                    return [pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1)]
                if polls == 2:
                    return [pygame.event.Event(pygame.MOUSEBUTTONUP, button=1),
                            pygame.event.Event(pygame.KEYDOWN, key=pygame.K_q)]
                return []
            if polls == 1:
                if disable_overlap:
                    return [pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1),
                            pygame.event.Event(pygame.MOUSEBUTTONUP, button=1),
                            pygame.event.Event(pygame.KEYDOWN, key=pygame.K_q)]
                if split_key is not None:
                    return [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_p),
                            pygame.event.Event(pygame.KEYDOWN, key=pygame.K_q)]
                if cancel == 'quit':
                    return [pygame.event.Event(pygame.QUIT)]
                if end is not None:
                    return [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_e),
                            pygame.event.Event(pygame.KEYDOWN, key=pygame.K_q)]
                return [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE if cancel else pygame.K_q)]
            if stop_at is not None and polls == stop_at + 1:
                return [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE)]
            if not auto_close and start_frame >= frame_count:
                return [pygame.event.Event(pygame.QUIT)]
            return []

        monkeypatch.setattr(pygame.event, 'get', get_events)
        if format_value is not None:
            monkeypatch.setattr(pygame.mouse, 'get_pos', lambda: (300 + 120*format_value, 288))
        elif disable_overlap:
            monkeypatch.setattr(pygame.mouse, 'get_pos', lambda: (630, 197))
        elif split_key is not None:
            monkeypatch.setattr(pygame.mouse, 'get_pos', lambda: (8 + 8*split_key, 32))
        if end is not None:
            # The GUI's E shortcut reads the next frame position from VideoCapture.
            original_capture = cv2.VideoCapture
            class Capture:
                def __init__(self, path):
                    self.capture = original_capture(path)
                def get(self, prop):
                    return end if prop == cv2.CAP_PROP_POS_FRAMES else self.capture.get(prop)
                def __getattr__(self, name):
                    return getattr(self.capture, name)
            monkeypatch.setattr(cv2, 'VideoCapture', Capture)
        status = 0
        try:
            runpy.run_module('video2midi.v2m', run_name='__main__')
        except SystemExit as exc:
            status = exc.code or 0
        finally:
            pygame.quit()
        return status, output

    yield run
    for name in list(vars(prefs)):
        if not name.startswith('__') and name not in saved:
            delattr(prefs, name)
    for name, value in saved.items():
        setattr(prefs, name, value)


def note_values(path):
    midi = pretty_midi.PrettyMIDI(str(path))
    return sorted((n.pitch, round(n.start, 6), round(n.end, 6))
                  for instrument in midi.instruments for n in instrument.notes)


def test_real_entrypoint_preserves_mixed_hand_pipeline_baseline(convert, tmp_path):
    from midi2annotations.main import run_pipeline, run_render_pipeline
    status, path = convert()
    assert status == 0
    assert note_values(path) == [(48, .2, .5), (64, .2, .5), (67, .2, .5), (72, .2, .7)]
    payload = run_pipeline(path, tmp_path/'notes.json')
    assert [(n['pitch_midi'], n['hand']) for n in payload['notes']] == [(48, 'LH'), (64, 'LH'), (67, 'RH'), (72, 'RH')]
    outputs = run_render_pipeline(tmp_path/'notes.json', tmp_path/'notes.txt', tmp_path/'notes.html')
    assert outputs['ascii'] == 'RH:|---gc|\nLH:|---ce| 0:00'
    assert 'background:#ffffff' in outputs['html']
    assert 'background:#6d9eeb' in outputs['html']
    assert 'background:#8e7cc3' in outputs['html']


def test_held_note_is_flushed_and_repeated_conversion_is_identical(convert):
    status, first = convert(held=True)
    second_status, second = convert(held=True)
    expected = [(48, .2, .5), (64, .2, .5), (67, .2, .5), (72, .2, 8.0)]
    assert status == second_status == 0
    assert note_values(first) == note_values(second) == expected


def test_stationary_colors_do_not_create_overlap_notes(convert):
    status, path = convert(overlap=True)
    assert status == 0
    assert note_values(path) == [(48, .2, .5), (64, .2, .5), (67, .2, .5), (72, .2, .7)]


@pytest.mark.parametrize('stop', ['end', 'space'])
def test_selected_end_and_space_flush_after_last_processed_frame(convert, stop):
    status, path = convert(held=True, **({'end': 7} if stop == 'end' else {'stop_at': 7}))
    assert status == 0
    assert note_values(path) == [(48, .2, .4), (64, .2, .4), (67, .2, .4), (72, .2, .4)]


@pytest.mark.parametrize('cancel', [True, 'quit'])
def test_cancel_before_conversion_is_not_success(convert, cancel):
    status, path = convert(cancel=cancel)
    assert status != 0
    assert not path.exists()


def test_short_video_can_initialize_and_convert(convert):
    status, path = convert(short=True)
    assert status == 0
    assert note_values(path) == [(48, .2, .5), (64, .2, .5), (67, .2, .5), (72, .2, .7)]


def test_debug_conversion_uses_valid_sample_positions(convert):
    status, path = convert(debug=True)
    assert status == 0
    assert note_values(path) == [(48, .2, .5), (64, .2, .5), (67, .2, .5), (72, .2, .7)]


@pytest.mark.parametrize('format_value', [1, 2])
def test_midi_format_slider_controls_actual_file_type(convert, format_value):
    import mido
    status, path = convert(format_value=format_value)
    assert status == 0
    assert mido.MidiFile(path).type == format_value


def test_loaded_overlap_toggle_can_be_disabled_before_conversion(convert):
    status, path = convert(overlap=True, disable_overlap=True)
    assert status == 0
    assert note_values(path) == [(48, .2, .5), (64, .2, .5), (67, .2, .5), (72, .2, .7)]


def test_forced_split_shortcut_sets_per_key_channels_without_overlap_artifacts(convert):
    import mido
    status, path = convert(overlap=True, split_key=16)
    assert status == 0
    midi = mido.MidiFile(path)
    channels = {message.note: message.channel for track in midi.tracks for message in track
                if message.type == 'note_on' and message.velocity}
    assert channels == {48: 1, 64: 1, 67: 0, 72: 0}
    assert note_values(path) == [(48, .2, .5), (64, .2, .5), (67, .2, .5), (72, .2, .7)]


def test_sync_seconds_are_converted_to_midi_beats(convert):
    status, path = convert(sync_delta=.5)
    assert status == 0
    assert note_values(path) == [(48, .2, .5), (64, .2, .5), (67, .2, .5), (72, .2, .3)]


def test_per_channel_mode_also_produces_explicit_aggregate_path(convert):
    status, path = convert(per_channel=True)
    assert status == 0
    assert note_values(path) == [(48, .2, .5), (64, .2, .5), (67, .2, .5), (72, .2, .7)]
    assert note_values(path.with_name(path.stem + '_channel_1.mid')) == [(48, .2, .5)]
    assert note_values(path.with_name(path.stem + '_channel_2.mid')) == [(64, .2, .5), (67, .2, .5), (72, .2, .7)]


def test_selected_start_preserves_absolute_source_timing(convert):
    status, path = convert(start_frame=7)
    assert status == 0
    assert note_values(path) == [(48, .35, .5), (64, .35, .5), (67, .35, .5), (72, .35, .7)]


def test_invalid_start_keeps_manual_gui_preview_usable(convert):
    status, path = convert(start_frame=1000, auto_close=False)
    assert status != 0
    assert not path.exists()
