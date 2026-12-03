"""Raw source-time events from independently specified falling geometry."""

from dataclasses import replace
import importlib
import math

import pytest

from video2midi.detection.observations import BarObservation, ObservationResult
from video2midi.detection.regions import DetectionRegion


REGION = DetectionRegion(200, 180, 200, 180, 0, 10, 200, 110, 130,
                         (0, 1, 2), (40., 70., 100.), (30., 30., 30.))


def tracker(**kwargs):
    assert importlib.util.find_spec('video2midi.detection.tracking') is not None, 'Temporal bar tracker is missing'
    return importlib.import_module('video2midi.detection.tracking').BarTracker(REGION, **kwargs)


def bar(time, onset=1., duration=.4, speed=100., key=0, rgb=(60, 190, 220)):
    bottom = 130 + speed * (time - onset)
    top = bottom - speed * duration
    y, end = max(10, top), min(110, bottom)
    if end - y < 3:
        return None
    return BarObservation(key, int(REGION.pin_x[key]-9), y, 18, end-y, rgb, .95,
                          top <= 10, bottom >= 110)


def update(subject, time, observations):
    return subject.process(ObservationResult(tuple(x for x in observations if x is not None), time))


def run(subject, events, *, end=2., fps=30, drop=()):
    notes = []
    for frame in range(round(end*fps)):
        time = frame/fps
        values = [] if frame in drop else [bar(time, **event) for event in events]
        notes.extend(update(subject, time, values).notes)
    notes.extend(subject.finish(end))
    return sorted(notes, key=lambda n: (n.start_sec, n.key))


def assert_note(note, key, start, duration, channel=0, tolerance=.015):
    assert (note.key, note.channel) == (key, channel)
    assert note.start_sec == pytest.approx(start, abs=tolerance)
    assert note.duration_sec == pytest.approx(duration, abs=tolerance)


def test_multiple_upcoming_same_lane_bars_keep_real_short_gap_and_chord():
    notes = run(tracker(), [dict(onset=.9, duration=.18), dict(onset=1.16, duration=.25),
                            dict(onset=.9, duration=.4, key=2)])
    assert len(notes) == 3
    assert_note(notes[0], 0, .9, .18)
    assert_note(notes[1], 2, .9, .4)
    assert_note(notes[2], 0, 1.16, .25)


def test_short_occlusion_and_three_frame_visual_duplicates_do_not_retrigger():
    subject, notes = tracker(), []
    for frame in range(72):
        # PTS advances normally while geometry repeats in groups of three.
        geometry_time = (frame // 3 * 3 + 1)/30
        values = [] if frame in (17, 18) else [bar(geometry_time, duration=.7)]
        notes.extend(update(subject, frame/30, values).notes)
    notes.extend(subject.finish(2.4))
    assert len(notes) == 1
    assert_note(notes[0], 0, 1., .7, tolerance=.05)


def test_two_sprite_advances_at_exit_do_not_establish_a_new_scroll_rate():
    subject, notes = tracker(), []
    end = 35/30 + .2
    # Irregular animation updates bracket the constant-speed motion. Three
    # presentations of each endpoint surround two distinct spatial advances.
    last_sprites = [25, 28, 31, 31, 31, 31.5, 33, 33, 33]
    for frame in range(64):
        sprite = last_sprites[frame-26] if 26 <= frame <= 34 else (frame//2)*2+.5
        item = bar(sprite/30, onset=end-.5, duration=.5)
        notes.extend(update(subject, frame/30, [item] if frame <= 34 else []).notes)
    notes.extend(subject.finish(64/30))
    assert len(notes) == 1
    assert notes[0].start_sec + notes[0].duration_sec == pytest.approx(end, abs=1/30)


def test_full_band_long_hold_keeps_censored_edges_out_of_motion_fit():
    notes = run(tracker(), [dict(onset=.8, duration=3.)], end=4.2)
    assert len(notes) == 1
    assert_note(notes[0], 0, .8, 3.)


def test_gradient_appearance_channel_is_locked_to_confirmed_bar():
    subject = tracker(channel_for=lambda key, rgb: 2 if rgb[0] < 100 else 5)
    notes = []
    for frame in range(60):
        notes.extend(update(subject, frame/30, [bar(frame/30, rgb=(30 if frame < 12 else 220, 190, 220))]).notes)
    notes.extend(subject.finish(2.))
    assert len(notes) == 1
    assert_note(notes[0], 0, 1., .4, channel=2)


def test_pending_strike_is_not_sounding_and_future_attack_is_not_flushed():
    subject = tracker()
    state = None
    for frame in range(27):
        state = update(subject, frame/30, [bar(frame/30)])
    assert state.tracks
    assert all(item.status != 'sounding' for item in state.tracks)
    assert subject.finish(.9) == ()


def test_exclusive_finish_truncates_raw_hold_without_minimum_extension():
    notes = run(tracker(), [dict(onset=.8, duration=3.)], end=.83, fps=100)
    assert len(notes) == 1
    assert_note(notes[0], 0, .8, .03, tolerance=.005)


def test_stationary_and_upward_candidates_are_not_attacks():
    subject = tracker()
    notes = []
    for frame in range(60):
        time = frame/30
        down = bar(time, onset=1.5, duration=.2)
        up = bar(1.9-time, onset=1.3, duration=.3, key=1)
        stationary = BarObservation(2, 91, 55, 18, 30, (200, 30, 40), .9, False, False)
        notes.extend(update(subject, time, [down, up, stationary]).notes)
    notes.extend(subject.finish(2.))
    assert len(notes) == 1
    assert_note(notes[0], 0, 1.5, .2)


def test_scene_disappearance_discards_unreached_attack():
    subject, notes = tracker(), []
    for frame in range(60):
        time = frame/30
        notes.extend(update(subject, time, [bar(time)] if time < .45 else []).notes)
    notes.extend(subject.finish(2.))
    assert notes == []


@pytest.mark.parametrize('bad', [None, math.nan, math.inf, -.1])
def test_invalid_timestamp_rejected_before_state_mutation(bad):
    subject = tracker()
    with pytest.raises(ValueError, match='timestamp'):
        update(subject, bad, [])
    assert update(subject, 0., []).timestamp == 0.


@pytest.mark.parametrize('bad', [0., -.01])
def test_repeated_or_decreasing_timestamp_is_explicit_error(bad):
    subject = tracker()
    update(subject, 0., [])
    with pytest.raises(ValueError, match='timestamp'):
        update(subject, bad, [])


def test_finish_cannot_move_source_clock_backwards():
    subject = tracker()
    update(subject, 1., [])
    with pytest.raises(ValueError, match='boundary'):
        subject.finish(.9)


def test_clipped_outline_gap_retains_supported_bar_until_trailing_cap_returns():
    notes = run(tracker(), [dict(onset=.9, duration=.5)],
                drop=range(23, 34))
    assert len(notes) == 1
    assert_note(notes[0], 0, .9, .5)


def displaced_bar(time, displacement, onset=.9, release=1.5, key=0):
    """Scroll distance defines edges independently of any fitted detector speed."""
    bottom = 130 + displacement(time)-displacement(onset)
    top = 130 + displacement(time)-displacement(release)
    y, end = max(10, top), min(110, bottom)
    if end-y < 3:
        return None
    return BarObservation(key, int(REGION.pin_x[key]-9), y, 18, end-y,
                          (60, 190, 220), .95, top <= 10, bottom >= 110)


def test_scroll_speed_change_refits_local_edges_without_splitting_object():
    subject, notes = tracker(), []
    displacement = lambda t: 100*t if t <= .55 else 55+180*(t-.55)
    for frame in range(66):
        time = frame/30
        notes.extend(update(subject, time, [displaced_bar(time, displacement)]).notes)
    notes.extend(subject.finish(2.2))
    assert len(notes) == 1
    assert_note(notes[0], 0, .9, .6, tolerance=.035)


@pytest.mark.parametrize('movement', ['freeze', 'reverse'])
def test_motion_that_stops_or_reverses_before_strike_cannot_use_stale_fit(movement):
    subject, notes = tracker(), []
    for frame in range(60):
        time = frame/30
        geometry_time = time if time <= .5 else .5 if movement == 'freeze' else 1.-time
        notes.extend(update(subject, time, [bar(geometry_time)]).notes)
    notes.extend(subject.finish(2.))
    assert notes == []


def test_very_distant_strike_has_no_unbounded_unsupported_prediction():
    from video2midi.detection.tracking import BarTracker
    subject = BarTracker(replace(REGION, strike_y=800))
    notes = run(subject, [dict(onset=.9, duration=.2)], end=10.)
    assert notes == []


def test_large_stair_steps_can_establish_motion_before_a_velocity_fit_exists():
    subject, notes = tracker(), []
    for frame in range(60):
        geometry_time = (frame//3*3+1)/30
        notes.extend(update(subject, frame/30, [bar(geometry_time, onset=.9, duration=.4, speed=400.)]).notes)
    notes.extend(subject.finish(2.))
    assert len(notes) == 1
    assert_note(notes[0], 0, .9, .4, tolerance=.05)


def test_single_merged_rim_at_band_bottom_does_not_split_returning_physical_bar():
    subject, notes = tracker(), []
    for frame in range(60):
        time = frame/30
        candidate = bar(time, onset=1.2, duration=.4)
        # A neighboring particle briefly joins the lower rim to the ROI edge.
        # The uncensored top and the prior measured length still locate the bar.
        if frame == 23:
            candidate = replace(candidate, width=24, height=110-candidate.y,
                                bottom_clipped=True)
        notes.extend(update(subject, time, [candidate]).notes)
    notes.extend(subject.finish(2.))
    assert len(notes) == 1
    assert_note(notes[0], 0, 1.2, .4)


@pytest.mark.parametrize('stop_at', [.1, .5, .79, .8, .85, .9, .95, .99])
@pytest.mark.parametrize('movement', ['freeze', 'reverse'])
@pytest.mark.parametrize('speed,duration', [(100., .4), (250., .2), (250., .4)])
def test_exposed_edge_contradiction_cannot_revive_hidden_motion(stop_at, movement, speed, duration):
    subject, notes = tracker(), []
    for frame in range(150):
        time = frame/60
        geometry_time = min(time, stop_at) if movement == 'freeze' else min(time, 2*stop_at-time)
        notes.extend(update(subject, time, [bar(geometry_time, speed=speed, duration=duration)]).notes)
    notes.extend(subject.finish(2.5))
    assert notes == []


def test_stopped_exposed_tail_keeps_established_sound_until_partial_boundary():
    subject, notes = tracker(), []
    for frame in range(75):
        time = frame/30
        notes.extend(update(subject, time, [bar(min(time, .9), onset=.8, duration=.8)]).notes)
    notes.extend(subject.finish(2.5))
    assert len(notes) == 1
    assert_note(notes[0], 0, .8, 1.7)


@pytest.mark.parametrize('onset,duration,stop_at,expected', [
    (1., .4, .85, (1.65, .4)),
    (.8, .8, .9, (.8, 1.4)),
])
def test_motion_can_resume_after_exposed_edge_rejected_old_fit(onset, duration, stop_at, expected):
    subject, notes = tracker(), []
    for frame in range(84):
        time = frame/30
        geometry_time = min(time, stop_at) if time < 1.5 else time-(1.5-stop_at)
        notes.extend(update(subject, time, [bar(geometry_time, onset=onset, duration=duration)]).notes)
    notes.extend(subject.finish(2.8))
    assert len(notes) == 1
    assert_note(notes[0], 0, *expected, tolerance=.04)

@pytest.mark.parametrize('speed', [90., 300.])
def test_top_entry_identity_cannot_steal_distant_bottom_censored_object(speed):
    subject = tracker()
    for frame in range(5):
        end = 30+speed*frame/30
        update(subject, frame/30, [BarObservation(0,31,10,18,end-10,(60,190,220),.95,True,False)])
    # For 300px/s use the next sample before its predicted edge enters the ROI;
    # the other exposed tail lies far below that prediction in either case.
    time = 5/30
    tail = BarObservation(0,31,105,18,5,(60,190,220),.95,False,True)
    assert subject._cost(subject._tracks[0], tail, time) is None


def test_unfitted_entry_identity_cannot_jump_to_exit_with_no_shared_exposed_edge():
    subject = tracker()
    update(subject,0.,[BarObservation(0,31,10,18,15,(60,190,220),.95,True,False)])
    tail = BarObservation(0,31,95,18,15,(60,190,220),.95,False,True)
    assert subject._cost(subject._tracks[0],tail,1/30) is None


@pytest.mark.parametrize('speed', [100.,250.,400.])
def test_short_body_keeps_ownership_while_a_future_long_body_enters_same_lane(speed):
    events=[dict(onset=.9,duration=.18,speed=speed),dict(onset=1.3,duration=.8,speed=speed)]
    notes=run(tracker(),events,end=2.6)
    assert len(notes)==2
    assert_note(notes[0],0,.9,.18)
    assert_note(notes[1],0,1.3,.8)


def test_track_keeps_measured_attack_when_glow_censors_the_leading_edge_early():
    subject, notes = tracker(), []
    for frame in range(72):
        time = frame / 30
        candidate = bar(time)
        if candidate is not None and .5 <= time < .8:
            candidate = replace(candidate, height=REGION.bottom - candidate.y, bottom_clipped=True)
        notes.extend(update(subject, time, [candidate]).notes)
    notes.extend(subject.finish(2.4))
    assert len(notes) == 1
    assert_note(notes[0], 0, 1., .4)


def test_full_band_composite_preserves_both_measured_same_lane_identities():
    subject, notes = tracker(), []
    events=[dict(onset=.9,duration=.18),dict(onset=1.5,duration=.8)]
    for frame in range(84):
        time=frame/30
        values=[bar(time,**event) for event in events]
        # A spatial envelope temporarily joins two bodies across the ROI.
        if .7<=time<=.85:
            values=[BarObservation(0,31,10,18,100,(60,190,220),.95,True,True)]
        notes.extend(update(subject,time,values).notes)
    notes.extend(subject.finish(2.8))
    notes.sort(key=lambda n:n.start_sec)
    assert len(notes)==2
    assert_note(notes[0],0,.9,.18)
    assert_note(notes[1],0,1.5,.8)


@pytest.mark.parametrize('reverse', [False, True])
def test_full_band_envelope_does_not_hide_exposed_motion_rejection(reverse):
    subject, notes = tracker(), []
    for frame in range(84):
        time = frame / 30
        geometry_time = min(time, .75)
        if reverse and time > .75:
            geometry_time = max(.45, .75 - (time - .75) / 2)
        values = [bar(geometry_time)]
        if .75 < time <= 1.4:
            values.append(BarObservation(0, 31, 10, 18, 100, (60, 190, 220), .8, True, True))
        notes.extend(update(subject, time, values).notes)
    notes.extend(subject.finish(2.8))
    assert notes == []


@pytest.mark.parametrize(('stop', 'hidden_frames'), [(.7, range(22, 25)), (.85, ())])
def test_stationary_body_keeps_ownership_when_a_full_band_envelope_overlaps(stop, hidden_frames):
    subject, notes = tracker(), []
    envelope = BarObservation(0, 31, 10, 18, 100, (60, 190, 220), .8, True, True)
    for frame in range(84):
        time = frame / 30
        visible = bar(min(time, stop))
        candidates = [visible]
        if stop < time <= 1.45:
            candidates = [envelope] if frame in hidden_frames else [visible, envelope]
        notes.extend(update(subject, time, candidates).notes)
    notes.extend(subject.finish(2.8))
    assert notes == []


def test_roi_tall_outline_can_lose_all_proposals_before_its_tail_enters_band():
    notes=run(tracker(),[dict(onset=1.,duration=1.,speed=250.)],
              drop=range(29,46),end=2.5)
    assert len(notes)==1
    assert_note(notes[0],0,1.,1.)

def test_partial_edges_retain_explicit_provenance_and_cannot_seed_a_track():
    from dataclasses import asdict
    item = replace(bar(.55), bottom_occluded=True)
    assert not item.bottom_measured and item.top_measured
    assert not item.bottom_clipped
    assert BarObservation(**asdict(item)) == replace(item)
    subject = tracker()
    for n in range(8):
        result = update(subject, n/30, [replace(item, y=item.y+n)])
        assert not result.tracks and not result.notes


def test_partial_cap_associates_with_the_measured_identity_only():
    subject = tracker()
    for n in range(12):
        t = .4+n/30
        update(subject, t, [bar(t, onset=1., duration=.3), bar(t, onset=1.25, duration=.16)])
    first, second = sorted(subject._tracks, key=lambda track: -track.last.y)
    measured = first.measured_length
    other_time = second.last_time
    t += 1/30
    candidate = bar(t, onset=1., duration=.3)
    result = update(subject, t, [replace(candidate, height=candidate.height+30, bottom_occluded=True)])
    assert len(result.tracks) == 2
    assert first.last_time == t and second.last_time == other_time
    assert first.measured_length == measured
    assert first.leading.points[-1][0] < t
    assert first.trailing.points[-1][0] == t


@pytest.mark.parametrize('partial_first', [False, True])
def test_complete_current_measurement_precedes_a_cheaper_history_partial(partial_first):
    subject = tracker()
    for n in range(6):
        t = .4+n/30
        update(subject, t, [bar(t, onset=1., duration=.3)])
    identity = subject._tracks[0]
    t += 1/30
    projected = bar(t, onset=1., duration=.3)
    partial = replace(projected, bottom_occluded=True)
    # Fresh raster geometry differs slightly from the old constant-speed fit.
    current = replace(projected, y=projected.y+2)
    candidates = [partial, current] if partial_first else [current, partial]
    update(subject, t, candidates)
    assert identity.last is current
    assert identity.leading.points[-1][0] == t
    assert len(subject._tracks) == 1


@pytest.mark.parametrize('partial_first', [False, True])
def test_rim_partial_cannot_reuse_a_current_cap_owned_by_the_complete_body(partial_first):
    subject, notes = tracker(), []
    for frame in range(60):
        t = frame/30
        body = bar(t, speed=200.)
        values = [body]
        if body is not None and .45 <= t < .9:
            # Two contrast contours briefly split one bar's lower halo. Once
            # the internal upper bound is hidden, only their SAME physical
            # bottom cap remains measured in the current source picture.
            rim = replace(body, x=42, width=10, y=body.y+body.height-12,
                          height=12, top_clipped=False, top_occluded=t>=.6)
            values = [rim, body] if partial_first else [body, rim]
        notes.extend(update(subject,t,values).notes)
    notes.extend(subject.finish(2.))
    assert len(notes) == 1
    assert_note(notes[0],0,1.,.4)


@pytest.mark.parametrize('second_onset', [1.05,1.34])
def test_current_cap_ownership_keeps_independently_capped_same_key_bodies(second_onset):
    # One overlap and one short-gap repeat: neither shares a physical leading
    # or trailing cap with its neighbor, despite their horizontal overlap.
    notes = run(tracker(), [dict(onset=1.,duration=.3,speed=200.),
                            dict(onset=second_onset,duration=.3,speed=200.)],end=2.)
    assert len(notes) == 2
    assert_note(notes[0],0,1.,.3)
    assert_note(notes[1],0,second_onset,.3)


def test_an_arriving_measurement_cannot_revive_an_already_expired_unexplained_gap():
    subject = tracker()
    for n in range(7):
        t = .4+n*.05
        update(subject,t,[bar(t,speed=200.)])
    old_identity = subject._tracks[0].identity
    for t in (.75,.8,.85,.9):
        update(subject,t,[])
    # The same existing .2s missing deadline would discard this identity if
    # no candidate arrived. Arrival must not bypass that established deadline.
    result = update(subject,.96,[bar(.96,speed=200.)])
    assert old_identity not in [track.track_id for track in result.tracks]
    assert len(result.tracks) == 1 and result.tracks[0].status == 'tentative'
