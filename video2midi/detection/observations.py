"""Palette-independent spatial falling-bar proposals, without temporal/MIDI state."""

from __future__ import annotations

from dataclasses import dataclass, field
from bisect import bisect_left
from functools import cache, partial
import math

import cv2
import numpy as np

from .regions import DetectionRegion


@dataclass(frozen=True)
class BarObservation:
	"""One visible bar bound in source pixels; bottom leads, top trails downward.

	Clipped edges are censored measurements: a tracker must not treat an ROI edge
	as a stationary attack/release edge. RGB appearance summarizes foreground only.
	"""

	key_index: int
	x: int
	y: int
	width: int
	height: int
	rgb: tuple[int, int, int]
	confidence: float
	top_clipped: bool
	bottom_clipped: bool
	# In-band occlusion is unknown, unlike the one-sided bound at an ROI border.
	top_occluded: bool = False
	bottom_occluded: bool = False

	@property
	def top_measured(self):
		return not (self.top_clipped or self.top_occluded)

	@property
	def bottom_measured(self):
		return not (self.bottom_clipped or self.bottom_occluded)


@dataclass(frozen=True)
class ObservationResult:
	"""Immutable candidates and optional read-only ROI-sized union mask."""

	candidates: tuple[BarObservation, ...]
	timestamp: float | None = None
	mask: np.ndarray | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class _ShapeEvidence:
	fill: float
	parallel_edges: float


class SpatialBarDetector:
	"""Observe independent BGR uint8 source frames in a frozen calibrated region.

	There is no frame history or palette learning. Multiple upcoming bars in a lane
	are retained. Motion-based particle rejection and event timing belong to tracking.
	"""

	def __init__(self, region: DetectionRegion, sensitivity: float = 1.0):
		if not isinstance(sensitivity, (float, int)) or not math.isfinite(sensitivity) or sensitivity <= 0:
			raise ValueError('adaptive_sensitivity must be finite and greater than zero')
		self.region, self.sensitivity = region, float(sensitivity)
		self._minimum_spacing = min(region.local_spacings)
		spacing = float(np.median(region.local_spacings))
		self._kernel = np.ones((1, max(3, int(round(2.5 * spacing)) | 1)), np.uint8)
		self._maximum_width = dict(zip(region.key_indices, (1.3 * value for value in region.local_spacings)))

	def observe(self, frame: np.ndarray, timestamp: float | None = None, *, diagnostics: bool = False) -> ObservationResult:
		"""Return spatial candidates only; never emit MIDI or mutate the frame."""
		region = self.region
		if not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or frame.shape != (region.source_height, region.source_width, 3):
			raise ValueError('Expected BGR uint8 frame matching calibrated source dimensions')
		if timestamp is not None and (not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp)):
			raise ValueError('timestamp must be finite or None')
		crop = frame[region.top:region.bottom, region.left:region.right]
		# Horizontal morphology removes smooth backgrounds but preserves neutral and
		# colored narrow objects of either polarity. No chord-joining binary closing.
		kernel = self._kernel
		bright = cv2.subtract(crop, cv2.morphologyEx(crop, cv2.MORPH_OPEN, kernel))
		dark = cv2.subtract(cv2.morphologyEx(crop, cv2.MORPH_CLOSE, kernel), crop)
		bright_channels, dark_channels = cv2.split(bright), cv2.split(dark)
		bright_max, dark_max = (_channel_max(channels) for channels in (bright_channels, dark_channels))
		contrast = cv2.max(bright_max, dark_max)
		noise = float(np.median(cv2.absdiff(crop, cv2.medianBlur(crop, 3))))
		base_threshold = max(14., 5 * noise)
		threshold = base_threshold / self.sensitivity
		union = np.zeros(crop.shape[:2], np.uint8) if diagnostics else None
		proposals = []
		shape_support = {}
		# The cache exists for one frame only: repeated contour/mask evidence is exact.
		candidate_cache = {}
		side_strength = cache(partial(_side_edge_strength, crop))
		context_color = cache(partial(_context_color, crop))
		# Per-channel, multilevel regions retain distinct color boundaries hidden by
		# low-threshold halos. The union also closes rims with differently colored sides.
		# Keep polarities separate: taking abs contrast first fills the dark valley
		# between two bright notes (and the bright valley between two dark notes).
		planes = []
		for strongest, channels in ((bright_max, bright_channels), (dark_max, dark_channels)):
			for plane in (strongest, *channels):
				_add_plane(planes, plane, threshold)
		# Continue through the available contrast range: stopping after a few weak
		# levels can leave a strong hollow rim hidden inside an oversized bloom.
		levels = sorted({threshold, *(base_threshold * 2**power for power in range(5)
										 if threshold <= base_threshold * 2**power <= 255)})

		def measure(source_planes, neighbors=()):
			for plane, peak in source_planes:
				for level in levels:
					if level > peak:
						break
					# Integer pixels meet a fractional level exactly at its ceiling.
					mask = cv2.inRange(plane, math.ceil(level), 255)
					if union is not None and level == levels[0]:
						# Higher levels on this plane are subsets of the first.
						cv2.bitwise_or(union, mask, dst=union)
					for contour in self._censored_contours(mask):
						x, y, width, height = cv2.boundingRect(contour)
						if width < max(3, .24 * self._minimum_spacing) or height < max(4, .18 * self._minimum_spacing):
							continue
						if neighbors and not any(
								n.x < x+width+region.left and x+region.left < n.x+n.width
								and n.y < y+height+region.top and y+region.top < n.y+n.height
								for n in neighbors):
							continue
						key = (contour.tobytes(), mask[y:y+height, x:x+width].tobytes())
						if key not in candidate_cache:
							candidate_cache[key] = self._candidate(crop, contrast, mask, contour, threshold, side_strength, context_color)
						if candidate_cache[key] is not None:
							yield candidate_cache[key]

		for candidate, shape in measure(planes):
			proposals.append(candidate)
			shape_support[candidate] = shape
		selected = self._select(proposals, shape_support, threshold)
		# A shared bright RGB channel can merge differently colored neighbors
		# across two pins. Channel differences recover the obscured boundary.
		pins = region.pin_x
		wide = [item for item in selected if bisect_left(pins, item.x+item.width) - bisect_left(pins, item.x) >= 2]
		if wide:
			blue, green, red = cv2.split(crop)
			chromatic = []
			for axis in (cv2.absdiff(red, green), cv2.absdiff(red, blue), cv2.absdiff(green, blue)):
				plane = cv2.subtract(axis, cv2.morphologyEx(axis, cv2.MORPH_OPEN, kernel))
				_add_plane(chromatic, plane, threshold)
			extras = {item: shape for item, shape in measure(chromatic, wide)
					  if item.width <= self._maximum_width[item.key_index] and shape.parallel_edges >= .75}
			for item, shape in extras.items():
				shape_support.setdefault(item, shape)
			for item in sorted(extras, key=lambda proposal: proposal.confidence, reverse=True):
				if not any(_overlap(item, neighbor) > .5
						   and _independent_neighbor(item, neighbor, shape_support, threshold) for neighbor in wide):
					continue
				duplicates = [other for other in selected if _duplicates(item, other, shape_support, threshold)]
				# Preserve resolved RGB bodies. A small interior fragment can give
				# way to an independently resolved body with the same appearance.
				if any(other.key_index != item.key_index or other.width > item.width*.8
					   or other.height > item.height*.5 or _overlap(item, other) < .9
					   or max(abs(a-b) for a, b in zip(item.rgb, other.rgb)) >= threshold
					   for other in duplicates):
					continue
				selected = [other for other in selected if other not in duplicates]
				selected.append(item)
		selected = [item for item in selected if not self._borrowed_cap(frame, item, selected, threshold)]
		selected = self._occluded_bodies(frame, selected, threshold)
		selected.sort(key=lambda item: (item.key_index, item.y, item.x))
		if diagnostics:
			union.flags.writeable = False
		return ObservationResult(tuple(selected), timestamp, union)

	def _borrowed_cap(self, frame, item, neighbors, threshold):
		"""Check the exposed part of a wider cap beside a resolved narrow body."""
		caps = [y for y, clipped in ((item.y, item.top_clipped),
				(item.y+item.height, item.bottom_clipped)) if not clipped]
		if not caps:
			return False
		radius = max(2, round(self._maximum_width[item.key_index]*.1))
		# A closing can also fill the whole valley between two flanking bars.
		# Both sides and both ends of that valley coincide with their outlines.
		flanks = [c for c in neighbors if c.key_index != item.key_index
				  and abs(c.y-item.y) <= radius and abs(c.y+c.height-item.y-item.height) <= radius]
		if (any(abs(c.x+c.width-item.x) <= radius for c in flanks)
				and any(abs(c.x-item.x-item.width) <= radius for c in flanks)
				and self._flat_caps(frame, caps, radius, item.x, item.x+item.width, threshold)):
			return True
		for other in neighbors:
			if (item.key_index == other.key_index or other.width > item.width*.75
					or other.height < item.height*.65 or _overlap(item, other) < .75):
				continue
			# Inspect columns the narrower body cannot explain. A genuine hollow
			# rim has a cap transition here too. One visible cap is sufficient.
			left, right = item.x, item.x+item.width
			if other.x+other.width/2 < left+item.width/2:
				left = max(left, other.x+other.width)
			else:
				right = min(right, other.x)
			if right-left < item.width*.25:
				continue
			if self._flat_caps(frame, caps, radius, left, right, threshold):
				return True
		return False

	def _flat_caps(self, frame, caps, radius, left, right, threshold):
		inset = max(1, (right-left)//4)
		for y in caps:
			strip = frame[max(self.region.top, y-radius):min(self.region.bottom, y+radius+1),
						  left+inset:right-inset]
			if not strip.size or np.median(np.ptp(strip, axis=0).max(axis=1)) >= threshold*.5:
				return False
		return True

	def _occluded_bodies(self, frame, selected, threshold):
		"""Resolve a rear surface where it widens below an overlapping front cap."""
		result = list(selected)
		tolerance = max(12, round(1.5*threshold))
		for front in sorted(selected, key=lambda item: (item.key_index, item.y, item.x)):
			spacing = self.region.local_spacings[_nearest_pin(self.region.pin_x, front.x+front.width/2)]
			if front.bottom_clipped or front.height < spacing*.75:
				continue
			band = max(2, round(spacing*.2))
			for rear in self._rear_surfaces(frame, front, spacing, band, tolerance, threshold):
				if any(c.key_index == rear.key_index and abs(c.y-rear.y) <= band
					   and abs(c.y+c.height-rear.y-rear.height) <= band
					   and c.width >= rear.width*.8 for c in result):
					continue
				result = [c for c in result if not _surface_fragment(frame, c, rear, front, spacing, tolerance)]
				result.append(rear)
		return result

	def _rear_surfaces(self, frame, front, spacing, band, tolerance, threshold):
		region = self.region
		left = max(region.left, front.x-math.ceil(spacing))
		right = min(region.right, front.x+front.width+math.ceil(spacing))
		patch = frame[region.top:region.bottom, left:right]
		color = np.asarray(front.rgb[::-1])
		surface = cv2.inRange(patch, np.maximum(0, color-tolerance).astype(np.uint8),
							  np.minimum(255, color+tolerance).astype(np.uint8))
		_, labels, stats, _ = cv2.connectedComponentsWithStats(surface)
		bounds = [tuple(map(int, row[:4])) for row in stats[1:]]
		cap = front.y+front.height
		for label, (x, y, width, height) in enumerate(bounds, 1):
			if not .24*spacing <= width <= 1.3*spacing or height < spacing:
				continue
			ax, top = x+left, y+region.top
			bottom = top+height
			if x == 0 or x+width == patch.shape[1] or not front.y-band <= top < cap-band or bottom < cap+band:
				continue
			center = ax+width/2
			key = region.key_indices[_nearest_pin(region.pin_x, center)]
			if key == front.key_index:
				continue
			on_right = center > front.x+front.width/2
			side = front.x+front.width if on_right else front.x
			if not ax+1 < side < ax+width-1:
				continue
			component = labels[y:y+height, x:x+width] == label
			# Near the front bar, only the outer strip of the rear is visible.
			# The same connected pixels widen behind the front below its cap.
			behind = slice(0, side-ax) if on_right else slice(side-ax, width)
			over = component[max(0, front.y-top):cap-top-band, behind]
			under = component[cap-top+band:, behind]
			if (not over.size or not under.size or np.mean(over) > .25
					or np.mean(under.any(axis=1)) < .6 or np.max(under.sum(axis=1)) < 2):
				continue
			tip = self._surface_tip(frame, labels, bounds, left, ax, width, top, bottom, spacing, band, threshold)
			pixels = patch[y:y+height, x:x+width][component]
			rgb = tuple(int(round(v)) for v in np.median(pixels, axis=0)[::-1])
			# Only originally exposed color pixels determine this body's appearance.
			confidence = float(component.any(axis=1).mean()+component.mean())/2
			yield BarObservation(key, ax, top, width, tip-top, rgb, confidence,
								 top == region.top, tip == region.bottom)

	def _surface_tip(self, frame, labels, bounds, left, x, width, top, bottom, spacing, band, threshold):
		# Text may interrupt the surface. Join aligned segments only across
		# observed foreground. Empty space, including thin guides, separates repeats.
		for label, (dx, dy, other_width, other_height) in enumerate(bounds, 1):
			other_x, other_y = left+dx, self.region.top+dy
			gap = other_y-bottom
			if (not -band < gap <= spacing or other_height < band*.5
					or abs(other_x-x) > band or abs(other_x+other_width-x-width) > band):
				continue
			component = labels[dy:dy+other_height, dx:dx+other_width] == label
			independent_cap = (other_y+other_height == self.region.bottom
							   or self._matching_caps(component))
			if self._ink_between(frame, x, width, min(bottom, other_y), max(bottom+1, other_y),
								 threshold, overlapping=gap <= 0, caps=(top, other_y+other_height),
								 independent_cap=independent_cap):
				return other_y+other_height
		if (0 < self.region.bottom-bottom <= spacing
				and self._ink_between(frame, x, width, bottom, self.region.bottom, threshold)):
			return self.region.bottom
		return bottom

	def _matching_caps(self, component):
		# Compare original surface occupancy with the opposite exposed cap.
		# A cut through a rounded fill or open hollow sides lacks its closing shape.
		depth = min(max(2, component.shape[1]//4), component.shape[0]//2)
		if not depth:
			return True
		near = component[:depth].sum(axis=1)
		far = component[-depth:][::-1].sum(axis=1)
		return np.max(np.abs(near-far)) <= 2

	def _ink_between(self, frame, x, width, top, bottom, threshold, *, overlapping=False, caps=(),
					 independent_cap=False):
		band = max(2, width//3)
		inside = frame[top:bottom, x+width//4:x+width-width//4]
		outside = np.concatenate((frame[top:bottom, max(self.region.left, x-2*band):max(self.region.left, x-band)],
								  frame[top:bottom, x+width+band:min(self.region.right, x+width+2*band)]), axis=1)
		if not inside.size or not outside.size:
			return False
		backdrop = np.median(outside, axis=1, keepdims=True)
		contrast = np.max(np.abs(inside-backdrop), axis=2)
		if not np.all(np.median(contrast, axis=1) > threshold):
			return False
		# A contrasting lane or material in the flanking lanes says nothing
		# about ownership of the gap. Look for actual strokes between the two
		# components: variation across the body and down its interior columns.
		# Overlapping projections have no intervening row for the second test.
		across = np.ptp(inside, axis=1).max(axis=1)
		down = np.ptp(inside, axis=0).max(axis=1)
		if np.max(across) >= 2*threshold and (overlapping or np.median(down) >= 2*threshold):
			return True
		if independent_cap:
			return False
		# A flat overprint has no internal strokes. Its material must end along
		# the lane: a shaded gap instead reappears beyond an exposed body cap.
		contexts = []
		if caps:
			for start, end in ((max(self.region.top, caps[0]-band), caps[0]),
							   (caps[1], min(self.region.bottom, caps[1]+band))):
				if end > start:
					contexts.append(np.median(frame[start:end, x+width//4:x+width-width//4], axis=0))
		return bool(contexts) and all(np.all(np.median(np.max(np.abs(inside-context), axis=2), axis=1)
										 > threshold) for context in contexts)

	def _select(self, proposals, shape_support, threshold):
		# Different channels/levels frequently propose the exact same geometry.
		# Keep its strongest evidence before the geometric containment comparison.
		unique = {}
		for candidate in proposals:
			bounds = (candidate.key_index, candidate.x, candidate.y, candidate.width, candidate.height)
			if bounds not in unique or candidate.confidence > unique[bounds].confidence:
				unique[bounds] = candidate
		proposals = list(unique.values())
		maximum_width = self._maximum_width
		# A connected neighbor may move an integer envelope just over the fractional
		# width cap. Admit that rounding margin only with a separately resolved lane;
		# an unsupported oversized bloom must still satisfy the ordinary cap.
		proposals = [item for item in proposals if item.width <= maximum_width[item.key_index] or any(
			other.width <= maximum_width[other.key_index] and _overlap(item, other) > .5
			and _independent_neighbor(item, other, shape_support, threshold) for other in proposals)]
		selected = []
		# A low-threshold halo/union must not suppress two separately visible colors.
		if not proposals:
			return []
		bin_width = max(item.width for item in proposals)
		neighbors = {}
		for item in proposals:
			# Index every bin where an overlapping parent's left edge could be.
			# One extra pixel includes the staggered-containment tolerance.
			for bucket in range((item.x-bin_width)//bin_width, (item.x+item.width)//bin_width+1):
				neighbors.setdefault(bucket, []).append(item)
		proposals = [item for item in proposals if not _contains_distinct_bars(item, neighbors[item.x//bin_width])
					 and not _contains_staggered_bars(item, neighbors[item.x//bin_width], shape_support, threshold)]
		# Once an enclosing bar is resolved, its hollow center is not another note.
		proposals = [item for item in proposals if not any(
			other.key_index == item.key_index and other.width > item.width * 1.15
			and other.height >= item.height and _overlap(other, item) > .95
			for other in proposals)]
		for candidate in sorted(proposals, key=lambda item: item.confidence, reverse=True):
			if not any(_duplicates(candidate, other, shape_support, threshold) for other in selected):
				selected.append(candidate)
		return selected

	def _censored_contours(self, mask):
		"""Cap supported paired sides at the ROI border for contour geometry only.

		The original mask still supplies row support and appearance; artificial caps
		never become measured edges. A wholly band-spanning pair is spatially
		ambiguous with stationary rails, so temporal motion remains required.
		"""
		contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
		closed = None
		height = mask.shape[0]
		rails = []
		for contour in contours:
			x, y, width, span = cv2.boundingRect(contour)
			if y > 0 and y+span < height:
				continue
			position = _nearest_pin(self.region.pin_x, x+width/2+self.region.left)
			spacing = self.region.local_spacings[position]
			if width <= max(2., spacing*.22) and y == 0 and span == height:
				rails.append((x, width))
			if not .24*spacing <= width <= 1.3*spacing:
				continue
			for row in (0, height-1):
				if y <= row < y+span:
					edge = mask[row, x:x+width] > 0
					# Both sides belong to this same connected U-shaped contour.
					if edge[0] and edge[-1] and not edge.all():
						if closed is None:
							closed = mask.copy()
						closed[row, x:x+width] = 255
		pairs = []
		for i, (left, left_width) in enumerate(rails):
			for j, (right, right_width) in enumerate(rails):
				if right <= left+left_width:
					continue
				width = right+right_width-left
				center = left+width/2+self.region.left
				position = _nearest_pin(self.region.pin_x, center)
				spacing = self.region.local_spacings[position]
				distance = abs(self.region.pin_x[position]-center)
				if .24*spacing <= width <= 1.3*spacing and distance <= .2*spacing:
					pairs.append((distance/spacing, i, j, left, right+right_width))
		used = set()
		for _, i, j, left, right in sorted(pairs):
			if i not in used and j not in used:
				if closed is None:
					closed = mask.copy()
				closed[0, left:right] = closed[-1, left:right] = 255
				used.update((i, j))
		if closed is None:
			return contours
		return cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]

	def _candidate(self, crop, contrast, mask, contour, threshold, side_strength, context_color):
		region = self.region
		x, y, width, height = cv2.boundingRect(contour)
		minimum_spacing = self._minimum_spacing
		if width < max(3, .24 * minimum_spacing) or height < max(4, .18 * minimum_spacing):
			return None
		# Side labels can protrude from a narrow note. Use the recurring vertical
		# envelope rather than a single text stroke's extreme horizontal coordinate.
		component = np.zeros((height, width), np.uint8)
		cv2.drawContours(component, [contour - (x, y)], -1, 255, cv2.FILLED)
		rows = component > 0
		valid_rows = rows.any(axis=1)
		lefts = rows.argmax(axis=1)[valid_rows]
		rights = width - rows[:, ::-1].argmax(axis=1)[valid_rows]
		left, right = _integer_quartile(lefts, 1), _integer_quartile(rights, 3)
		x, width = x + left, right - left
		center = x + width / 2 + region.left
		position = _nearest_pin(region.pin_x, center)
		spacing = region.local_spacings[position]
		if not max(3, .24 * spacing) <= width <= math.ceil(1.3 * spacing) or height < max(4, .18 * spacing):
			return None
		# Short notes still have a measurable box; duration is a temporal decision.
		if height / width < .2 or abs(region.pin_x[position] - center) > .48 * spacing:
			return None
		patch = mask[y:y+height, x:x+width] > 0
		# Continuous vertical sides are evidence even when a hollow center or text is
		# background. Sparse particles and thin grid lines do not span a key-width box.
		row_support = float(np.mean(np.sum(patch, axis=1) >= max(2, width * .12)))
		fill = float(cv2.contourArea(contour)) / (width * height)
		if row_support < .72 or fill < .35:
			return None
		# A smooth light field may leave a narrow top-hat residual, but unlike a bar
		# it has no abrupt, coherent vertical sides. The threshold perimeter can lie
		# in a soft halo; seek a consistent side inside a key-scaled neighborhood.
		edge_distance = max(1, int(round(.06 * spacing)))
		if x < edge_distance or x + width + edge_distance > crop.shape[1]:
			return None
		edge_band = max(2, int(round(.22 * spacing)))
		edge_strength = min(side_strength(y, height, side, edge_band, edge_distance)
							for side in (x, x + width))
		if edge_strength < threshold * .45:
			return None
		strength = contrast[y:y+height, x:x+width]
		foreground = patch & (strength >= threshold)
		if not foreground.any():
			return None
		appearance = np.median(crop[y:y+height, x:x+width][foreground], axis=0)
		# Morphological closing also marks empty valleys between neighboring bars.
		# Require appearance contrast against a wider local backdrop, not just the
		# two immediate neighboring surfaces that happen to enclose that valley.
		radius = max(2, int(round(1.5 * spacing)))
		context = context_color(x, y, width, height, radius)
		if context is not None and np.max(np.abs(appearance - context)) < threshold * .65:
			return None
		# A thin guide line can supply a gradient even where the same backdrop
		# continues across it. Confirm that continuation on one side at two scales.
		left, right = x-edge_distance, x+width+edge_distance
		for exterior in (crop[y:y+height, max(0, left-2*edge_band):left],
						 crop[y:y+height, right:right+2*edge_band]):
			if exterior.shape[1] == 2*edge_band and all(
					np.max(np.abs(appearance - np.median(strip, axis=(0, 1)))) < threshold*.35
					for strip in (exterior[:, :edge_band], exterior[:, edge_band:])):
				# The near strips may both lie on a nearby same-colored body.
				# Corroborate ambient color across the surrounding lanes and caps.
				backdrop = crop[max(0, y-radius):y+height+radius:edge_distance,
								max(0, x-2*radius):x+width+2*radius:edge_distance]
				if np.max(np.abs(appearance - np.median(backdrop, axis=(0, 1)))) < threshold*.35:
					return None
				break
		parallel_edges = min(_envelope_recurrence(lefts), _envelope_recurrence(rights))
		if width > height:
			# Short wide bars can resolve through horizontal caps while rounded corners
			# occupy much of their vertical sides. Keep the cap tolerance source-scaled.
			valid_columns = rows.any(axis=0)
			tops = rows.argmax(axis=0)[valid_columns]
			bottoms = height - rows[::-1].argmax(axis=0)[valid_columns]
			parallel_edges = max(parallel_edges, min(_envelope_recurrence(edge, edge_distance) for edge in (tops, bottoms)))
		confidence = min(1., .35 * row_support + .25 * min(1., fill) + .4 * min(1., float(np.median(strength[foreground])) / (4 * threshold)))
		return (BarObservation(region.key_indices[position], x + region.left, y + region.top,
							  width, height, tuple(int(round(v)) for v in appearance[::-1]), confidence,
							  y == 0, y + height == crop.shape[0]), _ShapeEvidence(fill, parallel_edges))


def _context_color(crop, x, y, width, height, radius):
	context = np.concatenate((crop[y:y+height, max(0, x-radius):max(0, x-radius//2)].reshape(-1, 3),
							  crop[y:y+height, x+width+radius//2:x+width+radius].reshape(-1, 3)))
	return np.median(context, axis=0, overwrite_input=True) if context.size else None


def _add_plane(planes, plane, threshold):
	peak = int(plane.max())
	if peak >= threshold and not any(peak == other_peak and np.array_equal(plane, other)
									 for other, other_peak in planes):
		planes.append((plane, peak))


def _channel_max(channels):
	blue, green, red = channels
	return cv2.max(cv2.max(blue, green), red)


def _surface_fragment(frame, child, rear, front, spacing, tolerance):
	overlap = _overlap(rear, child)
	if child == front or overlap < .25 or child.height > rear.height+spacing*.2:
		return False
	if child.key_index == rear.key_index and overlap > .7:
		return True
	if (child.y < front.y+front.height or child.y+child.height > rear.y+rear.height+spacing*.2
			or child.height > spacing):
		return False
	# Short neighbors can be genuine filled or hollow bars. Their own color
	# then describes a rectangle around all four sides, even with an empty center.
	raw = frame[child.y:child.y+child.height, child.x:child.x+child.width].astype(np.int16)
	# A vertical gradient changes its representative RGB on every row. A
	# coherent interior that terminates at both sides still owns its rectangle.
	row_color = np.median(raw, axis=1, keepdims=True)
	uniform = np.mean(np.max(np.abs(raw-row_color), axis=2) <= tolerance, axis=1) >= .8
	if 0 < child.x and child.x+child.width < frame.shape[1]:
		outside = frame[child.y:child.y+child.height, (child.x-1, child.x+child.width)]
		sides = np.all(np.max(np.abs(outside-row_color), axis=2) > tolerance, axis=1)
		if np.mean(uniform & sides) >= .8:
			return False
	mask = np.max(np.abs(raw-np.asarray(child.rgb[::-1])), axis=2) <= tolerance
	rim = max(1, round(min(child.width, child.height)*.12))
	edges = (mask[:rim].any(axis=0), mask[-rim:].any(axis=0),
			 mask[:, :rim].any(axis=1), mask[:, -rim:].any(axis=1))
	return np.mean(mask) < .8 and min(np.mean(edge) for edge in edges) < .8


def _nearest_pin(pins, center):
	position = bisect_left(pins, center)
	if position == len(pins) or position and center-pins[position-1] <= pins[position]-center:
		position -= 1
	return position


def _integer_quartile(values, quarter):
	# Coordinates are nonnegative integers; quarter interpolation is exact in binary.
	index, remainder = divmod((len(values)-1)*quarter, 4)
	upper = min(index+1, len(values)-1)
	partition = np.partition(values, (index, upper))
	return (int(partition[index])*(4-remainder)+int(partition[upper])*remainder)//4


def _envelope_recurrence(positions, tolerance=0):
	counts = np.bincount(positions)
	if tolerance == 0:
		return float(counts.max() / len(positions))
	return float(np.convolve(counts, np.ones(2*tolerance+1), mode='full').max() / len(positions))


def _side_edge_strength(crop, y, height, side, band, distance):
	strip = crop[y:y+height, max(0, side-band-distance):min(crop.shape[1], side+band+distance)].astype(np.float32)
	if distance > 1:
		strip = cv2.blur(strip, (distance, 1))
	difference = cv2.absdiff(strip[:, 2*distance:], strip[:, :-2*distance])
	gradient = _channel_max(cv2.split(difference))
	# Median first: isolated particles cannot choose a different edge on every row.
	return float(np.max(np.median(gradient, axis=0, overwrite_input=True)))


def _overlap(first, second):
	left, top = max(first.x, second.x), max(first.y, second.y)
	right = min(first.x + first.width, second.x + second.width)
	bottom = min(first.y + first.height, second.y + second.height)
	intersection = max(0, right - left) * max(0, bottom - top)
	return intersection / min(first.width * first.height, second.width * second.height)


def _duplicates(first, second, shape_support, threshold):
	if _overlap(first, second) <= .5:
		return False
	return not _independent_neighbor(first, second, shape_support, threshold)


def _independent_neighbor(first, second, shape_support, threshold):
	# The smaller overlapping object needs independently resolved parallel edges;
	# a label's filled outer silhouette alone can look deceptively rectangular.
	# Its occluding neighbor can legitimately interrupt the larger bar's envelope.
	smaller = min((first, second), key=lambda item: (item.width * item.height, shape_support[item].parallel_edges))
	independent_shapes = (min(shape_support[first].fill, shape_support[second].fill) >= .65
						  and shape_support[smaller].parallel_edges >= .75)
	distinct_appearance = max(abs(a-b) for a, b in zip(first.rgb, second.rgb)) >= threshold
	return first.key_index != second.key_index and independent_shapes and distinct_appearance


def _contains_distinct_bars(parent, proposals):
	children = [item for item in proposals if item.width < parent.width * .8
				and _overlap(parent, item) > .9 and abs(item.y - parent.y) < parent.height * .2
				and abs(item.height - parent.height) < parent.height * .2]
	# Sweep disjoint horizontal children instead of comparing every child pair for
	# every parent. Keep the two widest completed lanes so a same-key repeat cannot
	# count as the second chord tone.
	completed = sorted(children, key=lambda item: item.x + item.width)
	best = []
	index = 0
	for second in sorted(children, key=lambda item: item.x):
		while index < len(completed) and completed[index].x + completed[index].width <= second.x:
			first = completed[index]
			if not any(item.key_index == first.key_index and item.width >= first.width for item in best):
				best = sorted([item for item in best if item.key_index != first.key_index] + [first],
							  key=lambda item: item.width, reverse=True)[:2]
			index += 1
		if any(first.key_index != second.key_index and first.width + second.width >= parent.width * .8
			   for first in best):
			return True
	return False


def _contains_staggered_bars(parent, proposals, shape_support, threshold):
	# Diagonally touching chromatic bars can form one tall contour. Resolve its
	# independently shaped, differently colored parts before hollow-center NMS.
	children = []
	for item in proposals:
		if item == parent:
			continue
		left, right = max(parent.x, item.x), min(parent.x+parent.width, item.x+item.width)
		top, bottom = max(parent.y, item.y), min(parent.y+parent.height, item.y+item.height)
		# The wider part may overlap only one side of the narrower envelope.
		if right-left+1 >= min(parent.width, item.width)*.5 and bottom-top >= item.height*.8:
			children.append((item, top, bottom))
	spans = set()
	for index, (first, first_top, first_bottom) in enumerate(children):
		for second, second_top, second_bottom in children[index+1:]:
			if (first.y+first.height <= second.y or second.y+second.height <= first.y) and _independent_neighbor(first, second, shape_support, threshold):
				spans.update(((first_top, first_bottom), (second_top, second_bottom)))
	covered, end = 0, parent.y
	for top, bottom in sorted(spans):
		covered += max(0, bottom-max(top, end))
		end = max(end, bottom)
	return covered >= parent.height*.8
