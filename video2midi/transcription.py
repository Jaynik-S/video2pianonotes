"""Frame measurements and per-conversion note state, independent of the GUI."""

from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class KeyDetection:

	state: int
	channel: int
	color: tuple[int, int, int]


def sample_colors(image, pixel, spark_pixels=(), key_image=None):
	"""Read RGB colors; outside spark samples retain their existing zero weight."""
	key_source = image if key_image is None else key_image
	key = [int(value) for value in key_source[pixel[1], pixel[0]][::-1]]
	sparks = [0, 0, 0]
	for x, y in spark_pixels:
		if x >= 0 and y >= 0:
			for component, value in enumerate(image[y, x][::-1]):
				sparks[component] += int(value)
	if spark_pixels:
		sparks = [value / len(spark_pixels) for value in sparks]
	return key, sparks


def classify_key(key, sparks, key_index, options, preview=False) -> KeyDetection:
	"""Keep palette precedence and the distinct preview/export spark policies."""
	state, selected_index = 0, 0
	color = (0, 0, 0)
	if options.use_alternate_keys:
		color = tuple(options.keyp_colors_alternate[key_index])
		delta = options.keyp_delta + options.keyp_colors_alternate_sensitivity[key_index]
		state = int(all(abs(value - reference) > delta for value, reference in zip(key, color)))
	else:
		for index, candidate in enumerate(options.keyp_colors):
			delta = options.keyp_delta
			if options.use_percolor_delta and index < len(options.percolor_delta):
				delta = options.percolor_delta[index]
			differences = [abs(value - reference) for value, reference in zip(key, candidate)]
			if any(candidate) and all(value < delta for value in differences):
				color = tuple(candidate)
				# Keep the existing channel-selection rule for overlapping tolerances.
				if sum(differences) < delta ** 3:
					selected_index = index
				state = 1
				if options.use_sparks:
					threshold = options.keyp_colors_sparks_sensitivity[index]
					if not any(value - reference > threshold for value, reference in zip(sparks, candidate)):
						state = 2 if preview else 0
	channel = options.keyp_colors_channel[selected_index] if state else 0
	return KeyDetection(state, channel, color)


@dataclass(frozen=True)
class TimedNote:

	key: int
	channel: int
	start_sec: float
	duration_sec: float


class NoteTracker:
	"""Track key/channel transitions using absolute source-frame timestamps."""

	def __init__(self, key_count, fps, minimal_duration=.1, ignore_minimal_duration=False,
				overlap=False, snap_grid=None):
		if not math.isfinite(fps) or fps <= 0:
			raise ValueError('fps must be finite and greater than zero')
		if not math.isfinite(minimal_duration) or minimal_duration < 0:
			raise ValueError('minimal note duration must be finite and non-negative')
		self.fps = fps
		self.minimal_duration = minimal_duration
		self.ignore_minimal_duration = ignore_minimal_duration
		self.overlap = overlap
		self.snap_grid = snap_grid
		self.active = [None] * key_count
		self.first_note_time = None

	def update(self, frame, channels) -> list[TimedNote]:
		if len(channels) != len(self.active):
			raise ValueError('key count changed during conversion')
		emitted = []
		for key, channel in enumerate(channels):
			active = self.active[key]
			if active is not None and (channel is None or (self.overlap and channel != active[1])):
				note = self._finish(key, frame)
				if note is not None:
					emitted.append(note)
			if channel is not None and self.active[key] is None:
				self.active[key] = (frame, channel)
				if self.first_note_time is None:
					self.first_note_time = frame / self.fps
		return emitted

	def finish(self, end_frame) -> list[TimedNote]:
		"""Close remaining notes at the exclusive boundary after the last frame."""
		return [note for key in range(len(self.active)) if (note := self._finish(key, end_frame)) is not None]

	def _finish(self, key, end_frame):
		active = self.active[key]
		if active is None:
			return None
		self.active[key] = None
		start_frame, channel = active
		start = start_frame / self.fps
		duration = (end_frame - start_frame) / self.fps
		if self.snap_grid:
			start = self._snap(start - self.first_note_time) + 1
			duration = self._snap(duration)
		if duration < self.minimal_duration:
			if self.ignore_minimal_duration:
				return None
			duration = self.minimal_duration
		return TimedNote(key, channel, start, duration)

	def _snap(self, seconds):
		# Preserve the GUI's existing floor quantization and one-second origin.
		return int(seconds) + int((seconds - int(seconds)) * self.snap_grid) / self.snap_grid
