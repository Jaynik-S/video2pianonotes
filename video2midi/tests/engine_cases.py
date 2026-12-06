"""Lossless synthetic conversion inputs shared by legacy capture and engine tests."""

from pathlib import Path

import cv2
import mido
import numpy as np


CASES = (
    'plain', 'resized_fractional', 'sparks', 'sparks_outside', 'alternate',
    'per_color', 'roll_black', 'roll_white', 'overlap', 'split_sync_snap',
    'minimum_ignore', 'debug', 'per_channel',
)


def case_settings(name):
    values = dict(
        detection_mode='legacy',
        octave=4, startframe=1, keys_pos_cnt=4,
        keys_pos=[[12, 40], [30, 40], [48, 40], [66, 40]],
        resize=False, resize_width=80, resize_height=40,
        xoffset_whitekeys=0, yoffset_whitekeys=0, keyp_delta=20,
        keyp_colors=[[100, 200, 50], [50, 100, 200]],
        keyp_colors_channel=[2, 5], keyp_colors_channel_prog=[11, 42],
        minimal_duration=.01, use_sparks=False, keyp_spark_y_pos=16,
        keyp_colors_sparks_sensitivity=[20, 20],
        use_alternate_keys=False, keyp_colors_alternate=[[10, 10, 10]] * 4,
        keyp_colors_alternate_sensitivity=[0] * 4,
        rollcheck=False, rollcheck_priority=0, notes_overlap=False,
        use_percolor_delta=False, percolor_delta=[20, 20],
        sync_notes_start_pos=False, sync_notes_start_pos_time_delta=.5,
        save_to_disk_per_channel=False, debug=False, tempo=137,
        midi_file_format=1, miditrackname='Legacy baseline',
        ignore_minimal_duration=False,
    )
    runtime = dict(endframe=-1, spark_height=1, snap_grid=0, split_key=-1)
    if name == 'resized_fractional':
        values.update(resize=True, xoffset_whitekeys=.75, yoffset_whitekeys=.8,
                      keys_pos=[[5.9, 19.9], [14.9, 19.9], [23.9, 19.9], [32.9, 19.9]])
    elif name.startswith('sparks'):
        values.update(use_sparks=True)
        runtime['spark_height'] = 3
        if name == 'sparks_outside':
            values['keyp_spark_y_pos'] = 1
    elif name == 'alternate':
        values.update(use_alternate_keys=True)
    elif name == 'per_color':
        values.update(keyp_colors=[[100, 200, 50], [105, 205, 55]],
                      use_percolor_delta=True, percolor_delta=[1, 20])
    elif name.startswith('roll_'):
        values.update(rollcheck=True, rollcheck_priority=int(name == 'roll_white'))
    elif name == 'overlap':
        values.update(notes_overlap=True)
    elif name == 'split_sync_snap':
        values.update(notes_overlap=True, sync_notes_start_pos=True)
        runtime.update(split_key=1, snap_grid=32, endframe=20)
    elif name == 'minimum_ignore':
        values.update(minimal_duration=.2, ignore_minimal_duration=True)
    elif name == 'debug':
        values.update(debug=True)
    elif name == 'per_channel':
        values.update(save_to_disk_per_channel=True)
    return values, runtime


def create_source(path: Path, name: str, frame_count=48):
    """Paint at hand-selected source pixels, independent of Calibration."""
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'FFV1'), 25, (160, 80))
    assert writer.isOpened(), 'FFV1 fixture codec is unavailable'
    for frame in range(frame_count):
        image = np.zeros((80, 160, 3), np.uint8)
        if name == 'alternate':
            image[:] = 10
        for key, (x, y) in enumerate([(12, 40), (30, 40), (48, 40), (66, 40)]):
            if name == 'resized_fractional':
                x, y = [12, 30, 48, 66][key], 40
            start, end = [(3, 13), (3, 17), (7, 8), (11, frame_count)][key]
            if start <= frame < end:
                color = (50, 200, 100) if key % 2 == 0 else (200, 100, 50)
                if name == 'overlap' and key == 0 and frame >= 8:
                    color = (200, 100, 50)
                if name == 'per_color':
                    color = (50, 200, 100)
                image[y, x] = color
                if name.startswith('sparks') and (key != 1 or frame < 10):
                    spark_y = 1 if name == 'sparks_outside' else 16
                    for offset in range(3):
                        if spark_y - offset >= 0:
                            image[spark_y-offset, x] = (255, 255, 255)
        writer.write(image)
    writer.release()


def normalized_midi(path):
    score = mido.MidiFile(path)
    tracks = []
    for track in score.tracks:
        absolute, messages = 0, []
        for message in track:
            absolute += message.time
            values = message.dict()
            values['time'] = absolute
            messages.append(values)
        tracks.append(messages)
    return {'type': score.type, 'ticks_per_beat': score.ticks_per_beat, 'tracks': tracks}
