"""Run the headless converter through the existing MIDI-to-annotation regressions."""

import pytest

cv2 = pytest.importorskip('cv2')
np = pytest.importorskip('numpy')
pretty_midi = pytest.importorskip('pretty_midi')

from video2midi.engine import ConversionRequest, convert_video
from video2midi.prefs import VideoSettings


@pytest.fixture
def convert(tmp_path):
    calls = 0

    def run(*, held=False, overlap=False, end=None, stop_at=None, cancel=False, debug=False, short=False,
            format_value=None, disable_overlap=False, split_key=None, sync_delta=None, per_channel=False,
            start_frame=1):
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
        options = VideoSettings(
            octave=4, startframe=start_frame, endframe=-1 if end is None else end,
            keys_pos_cnt=25, resize=False, xoffset_whitekeys=0, yoffset_whitekeys=0,
            keys_pos=[[8 + 8*key, 32] for key in range(25)], keyp_delta=20,
            keyp_colors=[[100, 200, 50], [50, 100, 200]], keyp_colors_channel=[0, 1],
            keyp_colors_channel_prog=[0, 0], minimal_duration=.01,
            notes_overlap=bool(overlap and not disable_overlap), debug=debug,
            use_sparks=False, rollcheck=False, use_alternate_keys=False,
            sync_notes_start_pos=sync_delta is not None,
            sync_notes_start_pos_time_delta=sync_delta if sync_delta is not None else 1.,
            save_to_disk_per_channel=per_channel,
            midi_file_format=0 if format_value is None else format_value,
            split_key=-1 if split_key is None else split_key,
        )
        output = tmp_path / f'video{calls}.mid'
        polls = 0

        def stop_requested():
            nonlocal polls
            polls += 1
            if cancel:
                return 'cancel'
            if stop_at is not None and polls == stop_at + 1:
                return 'partial'
            return None

        try:
            result = convert_video(ConversionRequest(video, output, options), stop_requested=stop_requested)
            status = 0 if result.status in ('saved', 'partial') else 1
        except (ValueError, OSError):
            status = 1
        return status, output

    return run


def note_values(path):
    midi = pretty_midi.PrettyMIDI(str(path))
    return sorted((n.pitch, round(n.start, 6), round(n.end, 6))
                  for instrument in midi.instruments for n in instrument.notes)


def test_engine_preserves_mixed_hand_pipeline_baseline(convert, tmp_path):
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


@pytest.mark.parametrize('stop', ['end', 'partial'])
def test_selected_end_and_partial_stop_flush_after_last_processed_frame(convert, stop):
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
def test_selected_midi_format_controls_actual_file_type(convert, format_value):
    import mido
    status, path = convert(format_value=format_value)
    assert status == 0
    assert mido.MidiFile(path).type == format_value


def test_overlap_disabled_before_conversion_preserves_note_timing(convert):
    status, path = convert(overlap=True, disable_overlap=True)
    assert status == 0
    assert note_values(path) == [(48, .2, .5), (64, .2, .5), (67, .2, .5), (72, .2, .7)]


def test_forced_split_sets_per_key_channels_without_overlap_artifacts(convert):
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


def test_engine_rejects_invalid_start_range(convert):
    status, path = convert(start_frame=1000)
    assert status != 0
    assert not path.exists()
