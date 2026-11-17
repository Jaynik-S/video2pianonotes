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
