"""Known physical caps under independently moving foreground particles."""
from dataclasses import replace

import cv2
import numpy as np
import pytest

from video2midi.detection.session import AdaptiveSession
from video2midi.tests.test_adaptive_conversion import options


def _scene(t, events, *, spray, travel=None):
    image = np.full((220, 250, 3), 17, np.uint8)
    # Screen-space positions are analytic and independent of recognition.
    distance = t * 96 if travel is None else travel
    for key, onset, length, style in events:
        x = 54 + key * 18
        bottom = round(177 + distance - onset * 96)
        top = round(177 + distance - (onset + length) * 96)
        if style == 'outline':
            cv2.rectangle(image, (x-6, top), (x+6, bottom-1), (76, 76, 135), 3)
            cv2.rectangle(image, (x-6, top), (x+6, bottom-1), (120, 120, 225), 1)
        elif style == 'gradient':
            for y in range(max(0, top), min(220, bottom)):
                cv2.line(image, (x-6, y), (x+6, y), (145+y//5, 120, 70))
        else:
            cv2.rectangle(image, (x-6, top), (x+6, bottom-1), (180, 180, 180), -1)
    if spray and .7 <= t <= 2.35:
        # Scattered luminous droplets rise and drift sideways through two rims.
        for i in range(40):
            y = 181 - ((t * (48+i%5*9) + i*31) % 67)
            x = 90 + round(15*np.sin(t*4.2+i*.73) + (y-151)*.16)
            cv2.ellipse(image, (x, round(y)), (2+i%4, 2+i%3), 30, 0, 360, (90, 95, 115+i%4*18), -1)
    return image


_EVENTS = [(2, 1.72, .25, 'outline'), (2, 2.11, .21, 'outline'),
           (0, 1.38, .24, 'fill'), (0, 2.33, .18, 'fill'),
           (5, 1.49, .42, 'gradient'), (7, 1.94, .33, 'fill'),
           (5, 2.5, .24, 'gradient')]


def _session():
    settings = replace(options(), keys_pos=[[54+k*18, 200] for k in range(8)],
                       keys_pos_cnt=8, strike_y=177, analysis_top=12, analysis_bottom=162)
    return AdaptiveSession(settings, 250, 220)


@pytest.mark.parametrize('spray', [False, True])
def test_hollow_repeats_and_independent_neighbors_cross_at_physical_caps(spray):
    session = _session()
    session.select_start(0.)
    for n in range(92):
        t = n/30 + (.0015 if n%2 else 0)
        session.process(_scene(t, _EVENTS, spray=spray), t)
    notes = sorted(session.finish(92/30), key=lambda note: (note.key, note.start_sec))
    # OpenCV centers the three-pixel rim on the nominal rectangle; its
    # raster extends two pixels at each cap (the actual falling edges).
    expected = [(key, start-2/96, duration+4/96) if style == 'outline' else (key, start, duration)
                for key, start, duration, style in sorted(_EVENTS)]
    assert [n.key for n in notes] == [key for key, _, _ in expected]
    assert [n.start_sec for n in notes] == pytest.approx([start for _, start, _ in expected], abs=.035)
    assert [n.duration_sec for n in notes] == pytest.approx([duration for _, _, duration in expected], abs=.035)


def test_old_letter_disappears_over_current_vertical_texture_without_a_crossing():
    session = _session()
    session.select_start(0.)
    controls = [event for event in _EVENTS if event[0] != 2]
    old = (2, 1.55, .26, 'outline')
    after_loss = []
    observe = session._motion.observe
    def verified(frame, raw):
        measured = observe(frame, raw)
        if raw.timestamp >= 1.12:
            after_loss.extend(c for c in measured.candidates if c.key_index == 2
                              and (c.top_measured or c.bottom_measured))
        return measured
    session._motion.observe = verified
    for n in range(92):
        t = n/30
        image = _scene(t, controls + ([old] if t < 1.0 else []), spray=False)
        if t >= 1.0:
            # The lane has fresh contrast at every row but no horizontal cap.
            for x in range(83, 98, 3):
                image[:, x] = 70 + 25*(n%3)
        session.process(image, t)
    notes = session.finish(92/30)
    assert not after_loss
    assert sorted(n.key for n in notes) == sorted(event[0] for event in controls)


def test_scene_cut_discards_registered_samples_before_observing_the_new_picture():
    session = _session()
    for n in range(27):
        session.process(_scene(n/30, _EVENTS, spray=False), n/30)
    assert len(session._motion.samples) >= 2
    t = .9
    result = session.process(np.full((220,250,3), 188, np.uint8), t)
    assert result.scene_cut and not result.tracks
    assert [s.time for s in session._motion.samples] == [t]


def test_reversed_and_stopped_scroll_resumes_only_at_the_new_physical_crossings():
    session = _session()
    session.select_start(0.)
    events = [(2,1.65,.24,'outline'), (0,1.48,.22,'fill'), (6,1.76,.19,'gradient')]
    notes = []
    for n in range(115):
        t = n/30
        if t < .8:
            distance = 96*t
        elif t < 1:
            distance = 96*.8
        elif t < 1.25:
            distance = 96*(.8-(t-1))
        else:
            distance = 96*.55 + 128*(t-1.25)
        notes.extend(session.process(_scene(t, events, spray=False, travel=distance), t).notes)
    notes = sorted(session.finish(115/30), key=lambda n:n.key)
    assert [n.key for n in notes] == [0,2,6]
    expected = [1.25+(96*(start-.55)-(2 if style=='outline' else 0))/128
                for _,start,_,style in sorted(events)]
    assert [n.start_sec for n in notes] == pytest.approx(expected, abs=.04)

def test_history_enforces_count_age_and_combined_array_budget_on_irregular_pts():
    session = _session()
    evidence = session._motion
    evidence.max_bytes = 280_000
    peak = 0
    for n in range(41):
        t = n/30 + (.002 if n%3 else 0.)
        session.process(_scene(t, _EVENTS, spray=False), t)
        retained = sum(sample.pixels.nbytes + sample.edges.nbytes for sample in evidence.samples)
        retained += evidence._anchor.nbytes if evidence._anchor is not None else 0
        peak = max(peak, len(evidence.samples))
        assert retained <= evidence.max_bytes
        assert len(evidence.samples) <= evidence.max_samples
        assert t-evidence.samples[0].time <= evidence.max_age
    assert 2 <= peak < evidence.max_samples
    t += evidence.max_age + 1
    session.process(_scene(t, _EVENTS, spray=False), t)
    assert [sample.time for sample in evidence.samples] == [t]


def test_short_cropped_region_returns_the_current_spatial_observations():
    session = _session()
    from video2midi.detection.motion import MotionEvidence
    from video2midi.detection.observations import ObservationResult
    small = MotionEvidence(replace(session.region, bottom=session.region.top + 9))
    frame = _scene(.5, _EVENTS, spray=False)
    observation = ObservationResult((), .5)
    assert small.observe(frame, observation) is observation
    assert not small.samples


@pytest.mark.parametrize('reverse', [False, True])
def test_local_pause_or_reversal_in_otherwise_scrolling_field_does_not_sound(reverse):
    session = _session()
    session.select_start(0.)
    target = [(2,1.55,.36,'outline')]
    controls = [event for event in _EVENTS if event[0] != 2]
    for n in range(100):
        t = n/30
        image = _scene(t, controls, spray=True)
        travel = 96*(min(t,1.27) - (max(0,t-1.27) if reverse else 0))
        held = _scene(t, target, spray=False, travel=travel)
        np.maximum(image, held, out=image)
        session.process(image, t)
    notes = session.finish(100/30)
    assert sorted(n.key for n in notes) == sorted(event[0] for event in controls)


@pytest.mark.parametrize('visible', [True, False])
def test_independent_single_caps_recover_only_a_fresh_visible_partial(visible):
    from video2midi.detection.motion import _Sample
    session = _session()
    evidence = session._motion
    r = session.region

    def picture(top):
        frame = np.full((220,250,3), 17, np.uint8)
        cv2.rectangle(frame, (84,top), (96,top+44), (76,76,135), 3)
        cv2.rectangle(frame, (84,top), (96,top+44), (120,120,225), 1)
        return frame

    # The physical top caps co-move. Independent spray corrupts the two
    # spatial lower bounds, so complete-envelope agreement is unavailable.
    heights = []
    for t, top, end, position in ((0., 30, 88, 0.), (.1, 40, 115, 10.)):
        frame = picture(top)
        cv2.rectangle(frame, (84,top+28), (96,end), (120,120,225), -1)
        raw = session.detector.observe(frame,t)
        assert len(raw.candidates) == 1 and raw.candidates[0].y == top-2
        heights.append(raw.candidates[0].height)
        pixels = frame[r.top:r.bottom,r.left:r.right].max(axis=2)
        evidence.samples.append(_Sample(t, position, pixels,
                                        cv2.dilate(cv2.Canny(pixels,25,50),None), raw.candidates))
    assert heights == [61,78]
    frame = picture(80) if visible else np.full_like(frame, 17)
    # Current independently moving foreground produces novel clutter and hides
    # the lower edge, while the upper cap and its paired sides remain exposed.
    cv2.rectangle(frame, (77,110), (103,149), (110,110,110), -1)
    roi = frame[r.top:r.bottom,r.left:r.right]
    gray = roi.max(axis=2)
    current = session.detector.observe(frame,.5)
    measured = evidence._resolve(roi, gray, cv2.Canny(gray,25,50), 50., current)
    caps = [c for c in measured.candidates if c.key_index == 2 and c.top_measured]
    if visible:
        assert caps
        assert all(c.y == pytest.approx(78, abs=1) and c.bottom_occluded
                   and not c.bottom_clipped for c in caps)
    else:
        assert not caps
    # Neither reconstructed output nor the new timestamp enters raw history.
    assert [s.time for s in evidence.samples] == [0., .1]


def test_one_curved_raster_cap_has_different_bounds_in_its_rim_and_whole_views():
    from video2midi.detection.observations import SpatialBarDetector
    from video2midi.detection.motion import MotionEvidence
    from video2midi.detection.tracking import BarTracker
    region = replace(_session().region, key_indices=(2,), pin_x=(90.,), local_spacings=(36.,))
    detector = SpatialBarDetector(region)
    source = np.full((220,250,3),17,np.uint8)
    cv2.rectangle(source,(72,60),(108,89),(160,160,200),-1)
    cv2.ellipse(source,(90,89),(18,11),0,0,180,(160,160,200),-1)
    rim_source = np.full_like(source,17)
    rim_source[:,100:109] = source[:,100:109]
    whole, = detector.observe(source,0.).candidates
    rim, = detector.observe(rim_source,0.).candidates
    # Bounds come from the real curved source raster, not a scoring tolerance.
    assert whole.y+whole.height == 101 and rim.y+rim.height == 99
    gray = source[region.top:region.bottom,region.left:region.right].max(axis=2)
    old = rim_source[region.top:region.bottom,region.left:region.right].max(axis=2)
    measured = MotionEvidence(region)._cap(old,gray,rim,True,0.)
    assert measured is not None and measured[0] == 99
    partial = replace(rim,top_occluded=True)
    assert BarTracker._shares_cap(partial,whole)
    # Same-lane overlapping bodies with distinct exposed caps keep ownership.
    assert not BarTracker._shares_cap(partial,replace(whole,y=whole.y+4))


@pytest.mark.parametrize('short_repeat', [False, True])
@pytest.mark.parametrize('spray', [False, True])
def test_one_body_rim_cannot_steal_an_independently_capped_short_repeat(short_repeat,spray):
    session = _session()
    events = [event for event in _EVENTS if event[0] != 2]
    events.append((2,1.72,.25,'outline'))
    if short_repeat:
        events.append((2,2.11,.10,'fill'))
    session.select_start(0.)
    for n in range(92):
        t = n/30
        frame = _scene(t,events,spray=spray)
        if 1.4 <= t <= 1.95:
            bottom = round(177+96*(t-1.72))
            top = round(177+96*(t-1.97))
            cv2.rectangle(frame,(80,top-3),(100,bottom+3),(17,17,17),-1)
            # The leading cap is hidden. Current faint side rails and the
            # bright upper rim remain; the rim's two contrast edges cannot
            # become both caps of an independent body.
            for x in (84,96):
                cv2.line(frame,(x,top),(x,bottom-1),(25,25,27),3)
            cv2.rectangle(frame,(85,top-1),(95,top+6),(200,200,220),-1)
            if not spray:
                # Novel clutter stays below the rim and outside the target
                # lane, leaving the independent short repeat unoccluded.
                for i in range(6):
                    cv2.circle(frame,(106+3*i,top+10+(n*3+i*5)%16),1,(150,150,180),-1)
        session.process(frame,t)
    notes = sorted((note for note in session.finish(92/30) if note.key==2),
                   key=lambda note:note.start_sec)
    expected = [(1.72-2/96,.25+4/96)]
    if short_repeat:
        expected.append((2.11,.10))
    assert len(notes) == len(expected)
    assert [note.start_sec for note in notes] == pytest.approx([x for x,_ in expected],abs=.035)
    assert [note.duration_sec for note in notes] == pytest.approx([x for _,x in expected],abs=.035)
