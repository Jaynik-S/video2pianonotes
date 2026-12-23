"""Video recognition and MIDI export without a display or application event loop."""

from __future__ import annotations

import copy
from dataclasses import dataclass, replace
import math
from pathlib import Path
import tempfile
import time
from typing import Callable

import cv2

from video2midi.auto_calibration import determine_base_octave
from video2midi.calibration import Calibration
from video2midi.detection.session import AdaptiveSession, output_notes
from video2midi.midi import midinotes
from video2midi.prefs import VideoSettings
from video2midi.settings import validate_settings
from video2midi.transcription import KeyDetection, NoteTracker, classify_key, sample_colors
from video2midi.video_clock import PresentationClock


@dataclass(frozen=True)
class VideoInfo:
    path: Path
    width: int
    height: int
    fps: float
    frame_count: int


@dataclass(frozen=True)
class ConversionRequest:
    source: Path
    output: Path
    settings: VideoSettings
    explicit_output: bool = True


@dataclass(frozen=True)
class ConversionResult:
    status: str
    outputs: tuple[Path, ...]
    note_count: int
    message: str
    octave: int | None = None
    octave_source: str = 'manual'
    octave_reason: str = ''


def _video_info(capture, path, *, allow_unknown_count=False):
    if not capture.isOpened():
        raise OSError(f'Cannot open video: {path}')
    width = capture.get(cv2.CAP_PROP_FRAME_WIDTH)
    height = capture.get(cv2.CAP_PROP_FRAME_HEIGHT)
    fps = capture.get(cv2.CAP_PROP_FPS)
    count = capture.get(cv2.CAP_PROP_FRAME_COUNT)
    if not all(math.isfinite(value) and value > 0 for value in (width, height, fps)) or not (
        math.isfinite(count) and (count >= 0 if allow_unknown_count else count > 0)
    ):
        raise ValueError('Video must have a valid frame rate and frame count')
    return VideoInfo(Path(path), int(width), int(height), float(fps), int(count))


def inspect_video(path: Path) -> VideoInfo:
    """Inspect one source with a capture that is always released before returning."""
    capture = cv2.VideoCapture(str(path))
    try:
        info = _video_info(capture, path)
        success, image = capture.read()
        if not success or image is None:
            raise OSError(f'Cannot read the first video frame: {path}')
        return info
    finally:
        capture.release()


def classify_frame(image, settings: VideoSettings, calibration: Calibration, *, preview=False, debug=False):
    """Share the legacy sampler, palette precedence and roll suppression with preview."""
    detections = []
    for index in range(len(settings.keys_pos)):
        pixel = calibration.pixel(index)
        if pixel == (-1, -1):
            detections.append(KeyDetection(0, 0, (0, 0, 0)))
            continue
        spark_pixels = calibration.spark_pixels(index, settings.spark_height) if settings.use_sparks else ()
        key, sparks = sample_colors(image, pixel, spark_pixels)
        detection = classify_key(key, sparks, index, settings, preview=preview)
        if detection.state and not preview and settings.split_key != -1:
            detection = replace(detection, channel=0 if settings.split_key < index else 1)
        detections.append(detection)
        if debug:
            x, y = pixel
            if detection.state:
                cv2.rectangle(image, (x-5, y-5), (x+5, y+5), (128, 128, 255), -1)
                cv2.putText(image, str(detection.channel), (x-5, y-10), 0, .3, (64, 128, 255))
            cv2.rectangle(image, (x-1, y-1), (x+1, y+1), (255, 0, 255))
    if settings.rollcheck:
        for index in range(1, len(detections) - 1):
            black_key = settings.is_black(index)
            suppress = not black_key if settings.rollcheck_priority == 0 else black_key
            if suppress and (detections[index-1].state or detections[index+1].state):
                detections[index] = replace(detections[index], state=0, channel=0)
    return tuple(detections)


def _unused_output(path, channels=()):
    selected, index = path, 0
    while selected.exists() or any(
        selected.with_name(f'{selected.stem}_channel_{channel+1}{selected.suffix}').exists()
        for channel in channels
    ):
        selected = path.with_name(f'{path.stem}_{index}{path.suffix}')
        index += 1
        if index > 999:
            raise OSError('No unused MIDI output filename is available')
    return selected


def _adaptive_frames(capture, info, options, session, end, report_progress, stop_requested):
    """Sequential content identity plus actual presentation timestamps.

    Deliberately fails on unavailable/nonmonotonic PTS instead of silently
    falling back to frame/FPS. A one-frame lookahead supplies the exclusive end.
    Only EOF has no next PTS: use the last positive measured interval (nominal FPS
    for a one-frame source). Legacy seek and frame/FPS arithmetic stay unchanged.
    Spatial warm-up is bounded to two nominal seconds; earlier frames are only
    decoded to preserve ordinal selection on backends with inaccurate seeks.
    """
    total = max(1, info.frame_count-options.startframe) if end is None else end-options.startframe+1
    processed = 0
    warmup = max(0, options.startframe-math.ceil(2*info.fps))
    clock = PresentationClock(info.fps)
    last_reported, last_report_time = 0, time.monotonic()
    if report_progress is not None:
        report_progress(0, total)

    partial, boundary, frame = False, 0., 0
    while True:
        image, timestamp = clock.read(capture)
        if image is None:
            if processed == 0:
                raise OSError(f'Cannot read video at start frame {options.startframe}')
            boundary = clock.eof_boundary()
            if end is None:
                total = processed
            break
        if frame == options.startframe:
            session.select_start(timestamp)
        if frame >= warmup:
            session.process(image, timestamp)
        if frame >= options.startframe:
            processed += 1
            # An unknown EOF must not announce completion at a metadata estimate.
            if end is None:
                total = max(total, processed+1)
            now = time.monotonic()
            if report_progress is not None and now-last_report_time >= .1:
                report_progress(processed, total)
                last_report_time, last_reported = now, processed
        stop = stop_requested() if stop_requested is not None else None
        if stop == 'cancel':
            if report_progress is not None and last_reported != processed:
                report_progress(processed, total)
            return (), False, True
        if stop == 'partial' or frame == end:
            partial = stop == 'partial'
            _, next_time = clock.read(capture)
            boundary = next_time if next_time is not None else clock.eof_boundary()
            break
        frame += 1
    raw = session.finish(boundary)
    if report_progress is not None and (last_reported != processed or end is None and not partial):
        report_progress(processed, total)
    return raw, partial, False


def convert_video(
    request: ConversionRequest,
    report_progress: Callable[[int, int], None] | None = None,
    stop_requested: Callable[[], str | None] | None = None,
) -> ConversionResult:
    """Convert an isolated settings snapshot, checking stop requests after each frame.

    Progress counts processed frames within the selected inclusive range. A partial
    stop flushes held notes at the next source-frame boundary; cancel writes nothing.
    """
    initial_stop = stop_requested() if stop_requested is not None else None
    if initial_stop == 'cancel':
        return ConversionResult('cancelled', (), 0, 'Conversion cancelled')
    if initial_stop == 'partial':
        return ConversionResult('empty', (), 0, 'No notes to save..')
    options = copy.deepcopy(request.settings)
    validate_settings(options)
    capture = cv2.VideoCapture(str(request.source))
    try:
        adaptive = options.detection_mode == 'adaptive'
        info = _video_info(capture, request.source, allow_unknown_count=adaptive)
        if adaptive:
            end = None if options.endframe < 0 else options.endframe
            valid_range = options.startframe >= 0 and (end is None or end >= options.startframe)
        else:
            end = info.frame_count - 1 if options.endframe < 0 else min(options.endframe, info.frame_count - 1)
            valid_range = 0 <= options.startframe < info.frame_count and end >= options.startframe
        if not valid_range:
            raise ValueError('Selected start/end frames are outside the video range')
        calibration = Calibration(options, info.width, info.height)
        tracker = NoteTracker(len(options.keys_pos), info.fps, options.minimal_duration,
                              options.ignore_minimal_duration, options.notes_overlap,
                              options.snap_grid or None)
        midi = midinotes(int(options.midi_file_format), normalize_note_overlaps=adaptive)
        midi.setup_track(0, options.miditrackname, options.tempo)
        for index, channel in enumerate(options.keyp_colors_channel):
            midi.addProgramChange(0, channel, options.keyp_colors_channel_prog[index])

        def emit(notes):
            for note in notes:
                pitch = options.first_midi + note.key
                if not 0 <= pitch <= 127:
                    raise ValueError(f'MIDI pitch {pitch} is outside 0..127; lower the base octave or key count')
                midi.addNote(0, note.channel, pitch, note.start_sec * options.tempo / 60.0,
                             note.duration_sec * options.tempo / 60.0, 100)

        detected_notes = []
        if options.detection_mode == 'adaptive':
            session = AdaptiveSession(options, info.width, info.height)
            raw, partial, cancelled = _adaptive_frames(capture, info, options, session, end,
                                                       report_progress, stop_requested)
            if cancelled:
                return ConversionResult('cancelled', (), 0, 'Conversion cancelled')
            detected_notes = list(output_notes(raw, options))
        else:
            frame = options.startframe
            total, processed, last_reported = end - frame + 1, 0, -1
            last_report_time = time.monotonic()
            if report_progress is not None:
                report_progress(0, total)
                last_reported = 0
            capture.set(cv2.CAP_PROP_POS_FRAMES, frame)
            success, image = capture.read()
            if not success or image is None:
                raise OSError(f'Cannot read video at start frame {frame}')
            partial = False
            while success and image is not None and frame <= end:
                detections = classify_frame(image, options, calibration, debug=bool(options.debug))
                detected_notes.extend(tracker.update(frame, [item.channel if item.state else None for item in detections]))
                if options.debug:
                    cv2.imwrite(str(Path(tempfile.gettempdir()) / f'frame{frame}.jpg'), image)
                frame += 1
                processed += 1
                now = time.monotonic()
                if report_progress is not None and now - last_report_time >= .1:
                    report_progress(processed, total)
                    last_report_time, last_reported = now, processed
                stop = stop_requested() if stop_requested is not None else None
                if stop == 'cancel':
                    if report_progress is not None and last_reported != processed:
                        report_progress(processed, total)
                    return ConversionResult('cancelled', (), 0, 'Conversion cancelled')
                if stop == 'partial':
                    partial = True
                    break
                if frame > end:
                    break
                success, image = capture.read()
            detected_notes.extend(tracker.finish(frame))
            if report_progress is not None and last_reported != processed:
                report_progress(processed, total)

        if options.auto_octave:
            octave_info = determine_base_octave((note.key for note in detected_notes), options.first_note)
            options.octave = octave_info.octave
            octave_source = octave_info.source
            octave_reason = octave_info.reason
        else:
            octave_source = 'manual'
            octave_reason = 'manual override'
        emit(detected_notes)
    finally:
        capture.release()

    # Completion progress can deliver a new stop request after the final frame poll.
    final_stop = stop_requested() if stop_requested is not None else None
    if final_stop == 'cancel':
        return ConversionResult('cancelled', (), 0, 'Conversion cancelled')
    partial = partial or final_stop == 'partial'
    if not midi.notes:
        return ConversionResult(
            'empty', (), 0, 'No notes to save..',
            octave=options.octave, octave_source=octave_source, octave_reason=octave_reason,
        )
    if options.sync_notes_start_pos:
        midi.sync_start_pos(options.sync_notes_start_pos_time_delta * options.tempo / 60.0, False)
    note_count = midi.serialized_note_count
    if not note_count:
        return ConversionResult(
            'empty', (), 0, 'No notes to save..',
            octave=options.octave, octave_source=octave_source, octave_reason=octave_reason,
        )
    output = Path(request.output)
    channels = midi.serialized_channels if options.save_to_disk_per_channel else ()
    if not request.explicit_output:
        output = _unused_output(output, channels)
    output.parent.mkdir(parents=True, exist_ok=True)
    outputs = []
    if request.explicit_output or not options.save_to_disk_per_channel:
        status, message = midi.save_to_disk(str(output))
        if status != 1:
            raise OSError(message)
        outputs.append(output)
    if options.save_to_disk_per_channel:
        status, message = midi.save_to_disk_per_channel(str(output))
        if status != 1:
            raise OSError(message)
        outputs.extend(output.with_name(f'{output.stem}_channel_{channel+1}{output.suffix}')
                       for channel in channels)
    destination = str(outputs[0]) if len(outputs) == 1 else f'{len(outputs)} MIDI files in {output.parent}'
    if octave_source == 'auto':
        octave_note = f' (base octave: {options.octave}, auto — {octave_reason})'
    elif octave_source == 'fallback':
        octave_note = f' (base octave: {options.octave}, fallback — {octave_reason})'
    else:
        octave_note = f' (base octave: {options.octave}, manual)'
    message = f'Saved {note_count} notes to {destination}{octave_note}'
    return ConversionResult(
        'partial' if partial else 'saved', tuple(outputs), note_count, message,
        octave=options.octave, octave_source=octave_source, octave_reason=octave_reason,
    )
