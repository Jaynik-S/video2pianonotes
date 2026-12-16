"""Frozen, source-coordinate geometry derived from calibrated pins."""

from __future__ import annotations

from dataclasses import dataclass
import math
from statistics import median


@dataclass(frozen=True)
class DetectionRegion:
	"""Half-open source ROI and stable original key indexes; no automatic calibration.

	Construct with ``from_calibration`` after decoding source dimensions. Coordinates
	retain float calibration precision; ``top/bottom/left/right`` bound raster pixels.
	``local_spacings`` are robust nearby *white-key* spacings, one per valid pin.
	"""

	source_width: int
	source_height: int
	reference_width: int
	reference_height: int
	left: int
	top: int
	right: int
	bottom: int
	strike_y: float
	key_indices: tuple[int, ...]
	pin_x: tuple[float, ...]
	local_spacings: tuple[float, ...]
	black_indices: frozenset[int]

	@classmethod
	def from_calibration(cls, calibration):
		"""Validate adaptive geometry without tightening any legacy sampling rules."""
		options = calibration.settings
		width, height = calibration.reference_width, calibration.reference_height
		valid = []
		for index in range(len(options.keys_pos)):
			x, y = calibration.point(index)
			if not math.isfinite(x) or not math.isfinite(y):
				raise ValueError('Adaptive key positions must be finite')
			if 0 <= x < width and 0 <= y < height:
				valid.append((index, x, y))
		if any(right[1] <= left[1] for left, right in zip(valid, valid[1:])):
			raise ValueError('Adaptive valid pin x positions must be strictly increasing; correct collapsed or reversed pins')
		black_indices = frozenset(index for index, _, _ in valid if options.is_black(index))
		white = [pin for pin in valid if pin[0] not in black_indices]
		if len(white) < 2:
			raise ValueError('Adaptive region requires at least two in-image white-key pins to estimate spacing')
		spacings = []
		for left, right in zip(white, white[1:]):
			steps = sum(not options.is_black(index) for index in range(left[0] + 1, right[0] + 1))
			spacings.append(((left[1] + right[1]) / 2, (right[1] - left[1]) / steps))
		local = tuple(median(item[1] for item in sorted(spacings, key=lambda item: abs(item[0] - pin[1]))[:5])
					  for pin in valid)
		spacing = median(local)
		strike = _coordinate(options.strike_y, 'strike_y')
		if strike == -1:
			black = [pin for pin in valid if pin[0] in black_indices]
			white_row = median(pin[2] for pin in white)
			separation = white_row - median(pin[2] for pin in black) if black else 0
			if separation <= 0:
				raise ValueError('Set strike_y explicitly: manual white/black pin rows have no usable vertical separation')
			strike = white_row - 2 * separation
		if not 0 < strike < height:
			raise ValueError('strike_y must lie inside the reference image; adjust strike_y or manual pin rows')
		top, bottom = (_coordinate(getattr(options, name), name) for name in ('analysis_top', 'analysis_bottom'))
		if bottom == -1:
			bottom = strike - .75 * spacing
		if top == -1:
			top = max(0., bottom - 12 * spacing)
		if not 0 <= top < bottom < strike:
			raise ValueError('Require 0 <= analysis_top < analysis_bottom < strike_y in reference coordinates; adjust the analysis band')
		sx, sy = calibration.source_width / width, calibration.source_height / height
		pixel_top, pixel_bottom = math.ceil(top * sy), math.floor(bottom * sy)
		if pixel_bottom - pixel_top < 3:
			raise ValueError('analysis_top/analysis_bottom collapse at source resolution; enlarge the analysis band')
		return cls(calibration.source_width, calibration.source_height, width, height,
				   max(0, math.floor((valid[0][1] - local[0] / 2) * sx)), pixel_top,
				   min(calibration.source_width, math.ceil((valid[-1][1] + local[-1] / 2) * sx)), pixel_bottom,
				   strike * sy, tuple(pin[0] for pin in valid), tuple(pin[1] * sx for pin in valid),
				   tuple(value * sx for value in local), black_indices)

	def to_source(self, x, y):
		"""Transform absolute reference coordinates without legacy pixel truncation."""
		return x * self.source_width / self.reference_width, y * self.source_height / self.reference_height

	def from_source(self, x, y):
		"""Transform source coordinates back into the saved reference coordinate space."""
		return x * self.reference_width / self.source_width, y * self.reference_height / self.source_height


def _coordinate(value, name):
	if not isinstance(value, (float, int)) or not math.isfinite(value) or value < 0 and value != -1:
		raise ValueError(f'{name} must be finite, non-negative or -1 (unset)')
	return value
