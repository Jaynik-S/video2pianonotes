"""Canvas gestures against the actual Qt widget and calibration model."""

import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
import pytest

pytest.importorskip('PySide6')
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from video2midi.gui.preview import VideoPreview


def test_spark_filtered_match_is_visually_distinct_from_active_note(canvas):
    from video2midi.transcription import KeyDetection
    canvas.calibration.settings.detection_mode = 'legacy'
    point = canvas.view_point(0).toPoint()
    canvas.set_detections([KeyDetection(1, 0, (255, 0, 0))])
    active = canvas.grab().toImage().pixelColor(point)
    assert active.red() > 240 and active.green() < 10
    canvas.set_detections([KeyDetection(2, 0, (255, 0, 0))])
    filtered = canvas.grab().toImage().pixelColor(point)
    assert filtered != active


@pytest.fixture(scope='session')
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def canvas(app):
    from video2midi.calibration import Calibration
    from video2midi.prefs import VideoSettings
    settings = VideoSettings()
    settings.keys_pos_cnt = 4
    settings.xoffset_whitekeys = 0
    settings.yoffset_whitekeys = 0
    settings.keys_pos = [[20., 40.], [40., 40.], [60., 40.], [80., 40.]]
    widget = VideoPreview()
    widget.resize(432, 232)
    widget.set_calibration(Calibration(settings, 100, 50))
    widget.set_frame(0, np.zeros((50, 100, 3), np.uint8))
    widget.show()
    app.processEvents()
    yield widget
    widget.close()


def click_key(canvas, key, modifiers=Qt.NoModifier):
    QTest.mouseClick(canvas, Qt.LeftButton, modifiers, canvas.view_point(key).toPoint())


def test_selection_modifiers_and_selected_drag_preserve_group(canvas):
    click_key(canvas, 1)
    click_key(canvas, 3, Qt.ShiftModifier)
    assert canvas.selection == {1, 2, 3}
    click_key(canvas, 2, Qt.ControlModifier)
    assert canvas.selection == {1, 3}
    started, finished = QSignalSpy(canvas.editStarted), QSignalSpy(canvas.editFinished)
    before = canvas.calibration.point(1)
    position = canvas.view_point(1).toPoint()
    QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, position)
    QTest.mouseMove(canvas, position + QPoint(40, 0))
    QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, position + QPoint(40, 0))
    assert canvas.selection == {1, 3}
    assert canvas.calibration.point(1)[0] == pytest.approx(before[0] + 10)
    assert canvas.calibration.point(3)[0] == pytest.approx(90)
    assert started.count() == finished.count() == 1


@pytest.mark.parametrize('replace_model', [False, True])
def test_shorter_calibration_drops_invalid_shift_selection_anchor(canvas, replace_model):
    import copy
    from video2midi.calibration import Calibration
    click_key(canvas, 3)
    settings = copy.deepcopy(canvas.calibration.settings) if replace_model else canvas.calibration.settings
    settings.keys_pos_cnt = 1
    settings.keys_pos[:] = [[20., 40.]]
    calibration = Calibration(settings, 100, 50) if replace_model else canvas.calibration
    canvas.set_calibration(calibration)
    click_key(canvas, 0, Qt.ShiftModifier)
    assert canvas.selection == {0}
    QTest.keyClick(canvas, Qt.Key_Right)
    assert canvas.calibration.point(0)[0] == 21


def test_escape_restores_drag_and_emits_cancel(canvas):
    click_key(canvas, 1)
    before = [list(p) for p in canvas.calibration.settings.keys_pos]
    cancelled = QSignalSpy(canvas.editCancelled)
    position = canvas.view_point(1).toPoint()
    QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, position)
    QTest.mouseMove(canvas, position + QPoint(40, 0))
    QTest.keyClick(canvas, Qt.Key_Escape)
    QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, position + QPoint(40, 0))
    assert canvas.calibration.settings.keys_pos == before
    assert cancelled.count() == 1


def test_cancel_editing_is_safe_when_cancel_handler_replaces_calibration(canvas):
    click_key(canvas, 1)
    before = [list(p) for p in canvas.calibration.settings.keys_pos]
    cancelled = QSignalSpy(canvas.editCancelled)
    canvas.editCancelled.connect(lambda: canvas.set_calibration(canvas.calibration))
    position = canvas.view_point(1).toPoint()
    QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, position)
    QTest.mouseMove(canvas, position + QPoint(40, 0))
    canvas.cancel_editing()
    canvas.cancel_editing()
    QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, position + QPoint(40, 0))
    assert canvas.calibration.settings.keys_pos == before
    assert cancelled.count() == 1


def test_frame_is_owned_and_eyedropper_uses_rgb_once(canvas):
    frame = np.zeros((50, 100, 3), np.uint8)
    frame[20, 50] = [5, 25, 100]
    canvas.set_frame(7, frame)
    frame[:] = 0
    picked = QSignalSpy(canvas.colorPicked)
    canvas.eyedropper = True
    position = canvas.map_from_source(QPointF(50, 20)).toPoint()
    QTest.mouseClick(canvas, Qt.LeftButton, Qt.NoModifier, position)
    assert picked.count() == 1
    assert picked.at(0)[0] == (100, 25, 5)
    assert canvas.eyedropper is False


def test_clear_frame_prevents_eyedropper_from_reading_previous_video(canvas):
    frame = np.full((50, 100, 3), [5, 25, 100], np.uint8)
    canvas.set_frame(7, frame)
    position = canvas.map_from_source(QPointF(50, 20)).toPoint()
    picked = QSignalSpy(canvas.colorPicked)
    canvas.clear_frame()
    canvas.eyedropper = True
    QTest.mouseClick(canvas, Qt.LeftButton, Qt.NoModifier, position)
    assert picked.count() == 0


def test_keyboard_nudges_and_frame_shortcuts_are_canvas_scoped(canvas):
    click_key(canvas, 0)
    canvas.step_size = 5
    QTest.keyClick(canvas, Qt.Key_Right, Qt.AltModifier)
    assert canvas.calibration.point(0)[0] == pytest.approx(20.5)
    QTest.keyClick(canvas, Qt.Key_Down, Qt.ControlModifier)
    assert canvas.calibration.point(0)[1] == pytest.approx(90)
    frames, undo = QSignalSpy(canvas.stepRequested), QSignalSpy(canvas.undoRequested)
    QTest.keyClick(canvas, Qt.Key_Comma)
    QTest.keyClick(canvas, Qt.Key_Period)
    QTest.keyClick(canvas, Qt.Key_PageDown)
    QTest.keyClick(canvas, Qt.Key_PageUp)
    QTest.keyClick(canvas, Qt.Key_Z, Qt.ControlModifier)
    assert [frames.at(i)[0] for i in range(frames.count())] == [-1, 1, -100, 100]
    assert undo.count() == 1


def send_wheel(canvas, delta_y, modifiers=Qt.NoModifier, delta_x=0):
    pos = QPointF(canvas.width() / 2, canvas.height() / 2)
    event = QWheelEvent(pos, pos, QPoint(0, 0), QPoint(delta_x, delta_y),
                        Qt.NoButton, modifiers, Qt.NoScrollPhase, False)
    QApplication.sendEvent(canvas, event)


def test_ctrl_wheel_scales_pin_spacing_and_alt_wheel_zooms(canvas):
    canvas.select_all()
    left_before = canvas.calibration.point(0)[0]
    before_span = canvas.calibration.point(3)[0] - left_before
    before_zoom = canvas.zoom
    send_wheel(canvas, 120, Qt.ControlModifier)
    assert canvas.calibration.point(0)[0] == pytest.approx(left_before)
    wider_span = canvas.calibration.point(3)[0] - left_before
    assert wider_span == pytest.approx(before_span * 1.01)
    assert canvas.zoom == pytest.approx(before_zoom)
    send_wheel(canvas, -120, Qt.ControlModifier | Qt.ShiftModifier)
    assert canvas.calibration.point(0)[0] == pytest.approx(left_before)
    fine_span = canvas.calibration.point(3)[0] - left_before
    assert fine_span == pytest.approx(wider_span / 1.005)
    send_wheel(canvas, 120, Qt.AltModifier)
    zoomed_in = canvas.zoom
    assert zoomed_in > before_zoom
    # Windows/Qt swaps Alt+Wheel vertical scroll into angleDelta().x()
    send_wheel(canvas, 0, Qt.AltModifier, delta_x=120)
    assert canvas.zoom > zoomed_in
    send_wheel(canvas, 0, Qt.AltModifier, delta_x=-120)
    assert canvas.zoom == pytest.approx(zoomed_in)
    assert canvas.calibration.point(3)[0] - left_before == pytest.approx(fine_span)


def test_shift_left_right_selects_and_deselects_one_pin_at_a_time(canvas):
    # Mixed black & white selection steps through all pins
    canvas.select_all()
    assert canvas.selection == {0, 1, 2, 3}
    QTest.keyClick(canvas, Qt.Key_Left, Qt.ShiftModifier)
    assert canvas.selection == {0, 1, 2}
    QTest.keyClick(canvas, Qt.Key_Left, Qt.ShiftModifier)
    assert canvas.selection == {0, 1}
    QTest.keyClick(canvas, Qt.Key_Right, Qt.ShiftModifier)
    assert canvas.selection == {0, 1, 2}

    # White-only selection steps through white pins (0, 2)
    click_key(canvas, 0)
    assert canvas.selection == {0}
    QTest.keyClick(canvas, Qt.Key_Right, Qt.ShiftModifier)
    assert canvas.selection == {0, 2}
    QTest.keyClick(canvas, Qt.Key_Left, Qt.ShiftModifier)
    assert canvas.selection == {0}

    # Black-only selection steps through black pins (1, 3)
    click_key(canvas, 1)
    assert canvas.selection == {1}
    QTest.keyClick(canvas, Qt.Key_Right, Qt.ShiftModifier)
    assert canvas.selection == {1, 3}
    QTest.keyClick(canvas, Qt.Key_Left, Qt.ShiftModifier)
    assert canvas.selection == {1}


def test_ctrl_shift_left_right_selects_to_end_respecting_key_color(canvas):
    from video2midi.calibration import Calibration
    from video2midi.prefs import VideoSettings
    settings = VideoSettings()
    settings.keys_pos_cnt = 7
    settings.xoffset_whitekeys = 0
    settings.yoffset_whitekeys = 0
    # 0(W), 1(B), 2(W), 3(B), 4(W), 5(W), 6(B)
    settings.keys_pos = [[10. + i * 12., 40.] for i in range(7)]
    canvas.set_calibration(Calibration(settings, 100, 50))

    # White-only: from pin 2 to last white pin (5), and to first white pin (0)
    click_key(canvas, 2)
    QTest.keyClick(canvas, Qt.Key_Right, Qt.ControlModifier | Qt.ShiftModifier)
    assert canvas.selection == {2, 4, 5}
    QTest.keyClick(canvas, Qt.Key_Left, Qt.ControlModifier | Qt.ShiftModifier)
    assert canvas.selection == {0, 2}

    # Black-only: from pin 1 to last black pin (6)
    click_key(canvas, 1)
    QTest.keyClick(canvas, Qt.Key_Right, Qt.ControlModifier | Qt.ShiftModifier)
    assert canvas.selection == {1, 3, 6}

    # Mixed black & white: from {2, 3} to last pin (6)
    click_key(canvas, 2)
    click_key(canvas, 3, Qt.ControlModifier)
    QTest.keyClick(canvas, Qt.Key_Right, Qt.ControlModifier | Qt.ShiftModifier)
    assert canvas.selection == {2, 3, 4, 5, 6}


def test_shift_up_down_selects_black_and_white_keys(canvas):
    QTest.keyClick(canvas, Qt.Key_Up, Qt.ShiftModifier)
    assert canvas.selection == {1, 3}
    QTest.keyClick(canvas, Qt.Key_Down, Qt.ShiftModifier)
    assert canvas.selection == {0, 2}


def test_lock_and_unlock_pins_turns_green_and_prevents_movement(canvas):
    click_key(canvas, 0)
    click_key(canvas, 1, Qt.ControlModifier)
    QTest.keyClick(canvas, Qt.Key_L)
    assert canvas.locked == {0, 1}

    # Ctrl+A excludes locked pins
    QTest.keyClick(canvas, Qt.Key_A, Qt.ControlModifier)
    assert canvas.selection == {2, 3}

    # Verify locked pin renders green
    canvas._set_selection(set())
    pin0_color = canvas.grab().toImage().pixelColor(canvas.view_point(0).toPoint())
    assert pin0_color.green() > pin0_color.red() + 80 and pin0_color.green() > pin0_color.blue() + 50

    # Locked pins do not move via arrows, wheel scaling, or drag; unlocked pins still do
    canvas._set_selection({0, 1, 2, 3})
    before = [list(p) for p in canvas.calibration.settings.keys_pos]
    QTest.keyClick(canvas, Qt.Key_Right)
    assert canvas.calibration.settings.keys_pos[0] == before[0]
    assert canvas.calibration.settings.keys_pos[1] == before[1]
    assert canvas.calibration.settings.keys_pos[2][0] == pytest.approx(before[2][0] + 1)
    assert canvas.calibration.settings.keys_pos[3][0] == pytest.approx(before[3][0] + 1)

    send_wheel(canvas, 120, Qt.ControlModifier)
    assert canvas.calibration.settings.keys_pos[0] == before[0]
    assert canvas.calibration.settings.keys_pos[1] == before[1]

    # Dragging only locked pins is ignored
    click_key(canvas, 0)
    pos = canvas.view_point(0).toPoint()
    started = QSignalSpy(canvas.editStarted)
    QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, pos)
    QTest.mouseMove(canvas, pos + QPoint(40, 0))
    QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, pos + QPoint(40, 0))
    assert canvas.calibration.settings.keys_pos[0] == before[0]
    assert started.count() == 0

    # U unlocks selected pins; with nothing selected U unlocks remaining locked pins
    QTest.keyClick(canvas, Qt.Key_U)
    assert canvas.locked == {1}
    canvas._set_selection(set())
    QTest.keyClick(canvas, Qt.Key_U)
    assert canvas.locked == set()
    click_key(canvas, 0)
    QTest.keyClick(canvas, Qt.Key_Right)
    assert canvas.calibration.settings.keys_pos[0][0] == pytest.approx(before[0][0] + 1)


def test_mapping_roundtrip_and_fit_tracks_resize(canvas):
    point = QPointF(31.25, 19.5)
    assert canvas.map_to_source(canvas.map_from_source(point)) == point
    canvas.set_zoom(2)
    assert canvas.zoom == 2
    canvas.fit_video()
    canvas.resize(832, 432)
    mapped = canvas.map_from_source(QPointF(0, 0))
    assert mapped.x() == pytest.approx(16)
    assert mapped.y() == pytest.approx(16)


def test_read_only_canvas_cannot_change_calibration(canvas):
    canvas.select_all()
    before = [list(p) for p in canvas.calibration.settings.keys_pos]
    canvas.editing_enabled = False
    undo, redo = QSignalSpy(canvas.undoRequested), QSignalSpy(canvas.redoRequested)
    QTest.keyClick(canvas, Qt.Key_Left)
    QTest.keyClick(canvas, Qt.Key_Z, Qt.ControlModifier)
    QTest.keyClick(canvas, Qt.Key_Y, Qt.ControlModifier)
    canvas.transform_selection('scale_x', 1.1)
    assert canvas.calibration.settings.keys_pos == before
    assert undo.count() == redo.count() == 0


def test_drag_includes_small_motion_before_threshold(canvas):
    click_key(canvas, 0)
    position = canvas.view_point(0).toPoint()
    QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, position)
    QTest.mouseMove(canvas, position + QPoint(2, 0))
    QTest.mouseMove(canvas, position + QPoint(8, 0))
    QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, position + QPoint(8, 0))
    assert canvas.calibration.point(0)[0] == pytest.approx(22)


def test_control_rectangle_adds_keys_and_transforms_only_selection(canvas):
    click_key(canvas, 3)
    start = canvas.map_from_source(QPointF(10, 30)).toPoint()
    end = canvas.map_from_source(QPointF(50, 45)).toPoint()
    QTest.mousePress(canvas, Qt.LeftButton, Qt.ControlModifier, start)
    QTest.mouseMove(canvas, end)
    QTest.mouseRelease(canvas, Qt.LeftButton, Qt.ControlModifier, end)
    assert canvas.selection == {0, 1, 3}
    canvas.transform_selection('scale_x', 2, anchor=(0, 0))
    assert [canvas.calibration.point(i)[0] for i in range(4)] == [40, 80, 60, 160]


def test_native_zoom_and_first_last_transform_anchors(canvas):
    canvas.set_zoom_native(1)
    start = canvas.map_from_source(QPointF(20, 20))
    end = canvas.map_from_source(QPointF(21, 20))
    assert (end - start).x() == pytest.approx(1)
    click_key(canvas, 0)
    click_key(canvas, 1, Qt.ControlModifier)
    changed = QSignalSpy(canvas.geometryChanged)
    canvas.transform_selection('scale_x', 2, anchor='first')
    assert [canvas.calibration.point(i)[0] for i in range(2)] == [20, 60]
    canvas.transform_selection('scale_x', .5, anchor='last')
    assert [canvas.calibration.point(i)[0] for i in range(2)] == [40, 60]
    assert changed.count() == 2


def test_spark_and_pin_guides_are_painted_from_calibration(canvas):
    settings = canvas.calibration.settings
    settings.detection_mode = 'legacy'
    settings.line_height = 0
    settings.use_sparks = False
    pin = canvas.map_from_source(QPointF(20, 30)).toPoint()
    spark = canvas.map_from_source(QPointF(20, 8)).toPoint()
    canvas.update()
    before = canvas.grab().toImage()
    assert before.pixelColor(pin).red() == 0
    assert before.pixelColor(spark).red() == 0
    settings.line_height = 10
    settings.use_sparks = True
    settings.keyp_spark_y_pos = 10
    settings.spark_height = 5
    canvas.update()
    after = canvas.grab().toImage()
    assert after.pixelColor(pin).red() > 0
    assert after.pixelColor(spark).red() > 0


def test_spatial_overlay_draws_source_bounds_without_active_legacy_pins(canvas):
    from video2midi.detection.regions import DetectionRegion
    from video2midi.detection.observations import BarObservation, ObservationResult
    from video2midi.gui.workers import AdaptivePreview
    from video2midi.transcription import KeyDetection
    settings = canvas.calibration.settings
    settings.detection_mode = 'adaptive'
    settings.line_height = 0
    settings.strike_y, settings.analysis_top, settings.analysis_bottom = 35, 5, 30
    region = DetectionRegion.from_calibration(canvas.calibration)
    observation = BarObservation(2, 57, 10, 6, 12, (255, 0, 0), .9, False, False)
    payload = AdaptivePreview(region, ObservationResult((observation,)))
    pin = canvas.view_point(2).toPoint()
    baseline = canvas.grab().toImage().pixelColor(pin)
    canvas.set_adaptive(payload)
    canvas.set_detections([KeyDetection(1, 0, (255, 0, 0))]*4)
    painted = canvas.grab().toImage()
    assert painted.pixelColor(pin) == baseline
    assert canvas._detections == ()
    edge = canvas.map_from_source(QPointF(57, 18)).toPoint()
    assert painted.pixelColor(edge).red() > 100
    strike = canvas.map_from_source(QPointF(50, 35)).toPoint()
    assert painted.pixelColor(strike).red() > 100
    canvas.set_frame(1, np.zeros((50, 100, 3), np.uint8))
    assert canvas._adaptive is None


def test_auto_adaptive_guides_follow_reference_scale_zoom_and_resize(canvas):
    from video2midi.calibration import Calibration
    from video2midi.detection.regions import DetectionRegion
    from video2midi.detection.observations import ObservationResult
    from video2midi.gui.workers import AdaptivePreview
    settings = canvas.calibration.settings
    settings.detection_mode = 'adaptive'
    settings.keys_pos = [[40, 80], [60, 70], [80, 80], [100, 70]]
    settings.calibration_width, settings.calibration_height = 200, 100
    settings.strike_y = settings.analysis_top = settings.analysis_bottom = -1
    settings.line_height = 0
    canvas.set_calibration(Calibration(settings, 100, 50))
    region = DetectionRegion.from_calibration(canvas.calibration)
    assert region.strike_y == 30 and region.top == 0 and region.bottom == 15
    canvas.set_adaptive(AdaptivePreview(region, ObservationResult(())))
    for size, zoom in [((432, 232), 1), ((832, 432), 1.5)]:
        canvas.resize(*size)
        canvas.set_zoom(zoom)
        point = canvas.map_from_source(QPointF(35, 30)).toPoint()
        image = canvas.grab().toImage()
        assert image.pixelColor(point).red() > 100
    assert (settings.strike_y, settings.analysis_top, settings.analysis_bottom) == (-1, -1, -1)
    canvas.set_calibration(canvas.calibration)
    assert canvas._adaptive is None
