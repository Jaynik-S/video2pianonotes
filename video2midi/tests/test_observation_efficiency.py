"""Exact integer geometry shortcuts preserve interpolation and first-pin ties."""
import numpy as np
import pytest

from video2midi.detection import observations


@pytest.mark.parametrize('quarter', [1, 3])
def test_integer_quartile_matches_truncated_linear_percentile(quarter):
    rng = np.random.default_rng(134)
    for length in range(1, 180):
        values = rng.integers(0, 4096, length)
        assert observations._integer_quartile(values, quarter) == int(np.percentile(values, quarter*25))


def test_sorted_pin_lookup_preserves_nearest_pin_and_first_tie():
    pins = (1., 8., 12.5, 48.)
    for center in [-100., 1., 4.5, 8., 10.25, 30.25, 99.]:
        assert observations._nearest_pin(pins, center) == min(range(len(pins)), key=lambda i: abs(pins[i]-center))


def test_single_level_uncensored_contour_is_extracted_once(monkeypatch):
    from video2midi.tests.test_spatial_observations import background, bar, detector

    image = background(base=100)
    bar(image, (91, 40, 10, 55), (120, 120, 120))
    calls = []
    original = observations.cv2.findContours

    def measure(mask, *args):
        calls.append(bool(mask.any()))
        return original(mask, *args)

    monkeypatch.setattr(observations.cv2, 'findContours', measure)
    result = detector().observe(image, diagnostics=True)
    assert len(result.candidates) == 1
    assert calls == [True]


@pytest.mark.parametrize('level, visible', [(13.999, True), (14., True), (14.001, False)])
def test_fractional_threshold_preserves_inclusive_uint8_mask(level, visible):
    from video2midi.tests.test_spatial_observations import background, bar, detector

    image = background(base=100)
    bar(image, (91, 40, 10, 55), (114, 114, 114))
    observer = detector(sensitivity=14. / level)
    before = image.copy()
    result = observer.observe(image, timestamp=.75, diagnostics=True)
    row, col = 45 - observer.region.top, 96 - observer.region.left
    assert bool(result.mask[row, col]) is visible
    assert not result.mask.flags.writeable
    assert result.timestamp == .75
    np.testing.assert_array_equal(image, before)


@pytest.mark.parametrize('height,distance', [(7, 1), (8, 2), (21, 3), (32, 4)])
@pytest.mark.parametrize('side', [2, 13, 36])
def test_cached_side_measurement_preserves_local_float_gradient_median(height, distance, side):
    rng = np.random.default_rng(4698)
    crop = rng.integers(0, 256, (41, 40, 3), dtype=np.uint8)
    band, y = 5, 3
    strip = crop[y:y+height, max(0, side-band-distance):side+band+distance].astype(np.float32)
    if distance > 1:
        strip = observations.cv2.blur(strip, (distance, 1))
    gradient = np.abs(strip[:, 2*distance:] - strip[:, :-2*distance]).max(axis=2)
    expected = float(np.median(gradient, axis=0).max())
    assert observations._side_edge_strength(crop, y, height, side, band, distance) == expected
