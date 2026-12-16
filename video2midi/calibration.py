"""Reference-space keyboard editing and compatibility-preserving source sampling."""

from __future__ import annotations

import math


class Calibration:
	"""Keep saved reference coordinates separate from decoded video dimensions."""

	def __init__(self, settings, source_width, source_height, reference_size=None):
		self.settings = settings
		self.source_width = self._dimension(source_width)
		self.source_height = self._dimension(source_height)
		if reference_size is None:
			if settings.calibration_width or settings.calibration_height:
				reference_size = settings.calibration_width, settings.calibration_height
			elif settings.resize:
				reference_size = settings.resize_width, settings.resize_height
			else:
				reference_size = source_width, source_height
		self.reference_width = self._dimension(reference_size[0])
		self.reference_height = self._dimension(reference_size[1])

	@staticmethod
	def _dimension(value):
		if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0 or int(value) != value:
			raise ValueError('Calibration dimensions must be positive integers')
		return int(value)

	@staticmethod
	def _finite(value):
		if not isinstance(value, (int, float)) or not math.isfinite(value):
			raise ValueError('Calibration values must be finite')
		return value

	def point(self, index):
		x, y = self.settings.keys_pos[index]
		return float(self.settings.xoffset_whitekeys + x), float(self.settings.yoffset_whitekeys + y)

	def _pixel(self, x, y):
		# Truncation before bounds checking and round-after-scaling are legacy behavior.
		x, y = int(x), int(y)
		if not (0 <= x < self.reference_width and 0 <= y < self.reference_height):
			return -1, -1
		return (min(self.source_width - 1, int(round(x * (self.source_width / float(self.reference_width))))),
				min(self.source_height - 1, int(round(y * (self.source_height / float(self.reference_height))))))

	def pixel(self, index):
		return self._pixel(*self.point(index))

	def source_point(self, index):
		pixel = self.pixel(index)
		if pixel != (-1, -1):
			return pixel
		x, y = self.point(index)
		return x * self.source_width / self.reference_width, y * self.source_height / self.reference_height

	def spark_pixels(self, index, height):
		height = self._finite(height)
		x = self.point(index)[0]
		y = self.settings.yoffset_whitekeys + self.settings.keyp_spark_y_pos
		# Keep invalid entries: the sampler divides by the requested sample count.
		return [self._pixel(x, y - offset) for offset in range(max(1, int(height)))]

	def from_source(self, x, y):
		return (self._finite(x) * self.reference_width / self.source_width,
				self._finite(y) * self.reference_height / self.source_height)

	def _selection(self, indices):
		selected = list(dict.fromkeys(indices))
		if any(not isinstance(index, int) or not 0 <= index < len(self.settings.keys_pos) for index in selected):
			raise ValueError('Selected key index is outside the keyboard')
		return sorted(selected)

	def _apply(self, indices, transform):
		indices = self._selection(indices)
		positions = [transform(*self.settings.keys_pos[index]) for index in indices]
		for point in positions:
			for value in point:
				self._finite(value)
		for index, position in zip(indices, positions):
			self.settings.keys_pos[index][:] = position

	def move(self, indices, dx, dy):
		dx, dy = self._finite(dx), self._finite(dy)
		self._apply(indices, lambda x, y: (x + dx, y + dy))

	def _anchor(self, indices, anchor):
		if anchor in ('first', 'last'):
			return self.settings.keys_pos[indices[0] if anchor == 'first' else indices[-1]]
		if anchor == 'center':
			points = [self.settings.keys_pos[index] for index in indices]
			return ((min(point[0] for point in points) + max(point[0] for point in points)) / 2,
					(min(point[1] for point in points) + max(point[1] for point in points)) / 2)
		if isinstance(anchor, (tuple, list)) and len(anchor) == 2:
			# Explicit anchors use absolute reference coordinates, like point()/from_source().
			return (self._finite(anchor[0]) - self.settings.xoffset_whitekeys,
					self._finite(anchor[1]) - self.settings.yoffset_whitekeys)
		raise ValueError('Anchor must be first, center, last or an absolute reference point')

	def scale_x(self, indices, factor, anchor='center'):
		factor = self._finite(factor)
		if factor <= 0:
			raise ValueError('Horizontal scale must be greater than zero')
		indices = self._selection(indices)
		if indices:
			cx, _ = self._anchor(indices, anchor)
			ordered = sorted({self.settings.keys_pos[index][0] for index in indices})
			scaled = [cx + (x - cx) * factor for x in ordered]
			if any(right <= left for left, right in zip(scaled, scaled[1:])):
				raise ValueError('Horizontal scale would collapse or reverse selected keys')
			self._apply(indices, lambda x, y: (cx + (x - cx) * factor, y))

	def rotate(self, indices, degrees, anchor='center'):
		angle = math.radians(self._finite(degrees))
		indices = self._selection(indices)
		if indices:
			cx, cy = self._anchor(indices, anchor)
			cosine, sine = math.cos(angle), math.sin(angle)
			self._apply(indices, lambda x, y: (cx + (x - cx) * cosine - (y - cy) * sine,
												 cy + (x - cx) * sine + (y - cy) * cosine))

	def align(self, indices, axis='y'):
		if axis not in ('x', 'y'):
			raise ValueError('Alignment axis must be x or y')
		indices = self._selection(indices)
		if indices:
			coordinate = self.settings.keys_pos[indices[0]][0 if axis == 'x' else 1]
			self._apply(indices, lambda x, y: (coordinate, y) if axis == 'x' else (x, coordinate))

	def rebuild(self):
		"""Regenerate the original rounded spacing and historical angle convention."""
		options = self.settings
		positions, x = [], 0
		angle = options.keys_angle * math.pi / 180
		cosine, sine = math.cos(angle), math.sin(angle)
		for index in range(options.keys_pos_cnt):
			note = (options.first_note + index) % 12
			px, py = int(round(x)), 0
			if options.is_black(index):
				py = options.yoffset_blackkeys
				x -= options.whitekey_width
			if note in (1, 6):
				px = int(round(x + options.whitekey_width * options.blackkey_relative_position))
			elif note == 8:
				px = int(round(x + options.whitekey_width * .5))
			elif note in (3, 10):
				px = int(round(x + options.whitekey_width * (1 - options.blackkey_relative_position)))
			x += options.whitekey_width
			positions.append([-(py * cosine - px * sine), py * sine + px * cosine])
		options.keys_pos[:] = positions

	def set_reference(self, width, height):
		width, height = self._dimension(width), self._dimension(height)
		self.reference_width, self.reference_height = width, height
		self.settings.calibration_width, self.settings.calibration_height = width, height
