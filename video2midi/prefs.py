"""Per-video settings, with a singleton for the original settings API."""

from dataclasses import dataclass, field

WHITE_NOTES = (0, 2, 4, 5, 7, 9, 11)
DEFAULT_BASE_OCTAVE = 3


def _default_colors():
	return [
		[166, 250, 103], [58, 146, 0],
		[102, 185, 207], [8, 113, 174],
		[255, 255, 85], [254, 210, 0],
		[255, 212, 85], [255, 138, 0],
		[253, 125, 114], [255, 37, 9],
	] + [[0, 0, 0] for _ in range(14)]


def _pad_arrays(options, color_count=0):
	"""Extend short legacy arrays without discarding any saved entries."""
	while len(options.keyp_colors) < color_count:
		options.keyp_colors.append([0, 0, 0])
	count = len(options.keyp_colors)
	while len(options.keyp_colors_channel) < count:
		options.keyp_colors_channel.append(min(15, len(options.keyp_colors_channel) // 2))
	program_count = max(count, len(options.keyp_colors_channel))
	options.keyp_colors_channel_prog.extend([0] * max(0, program_count - len(options.keyp_colors_channel_prog)))
	for name, default in (('percolor_delta', 0),
						  ('keyp_colors_sparks_sensitivity', 50)):
		values = getattr(options, name)
		values.extend([default] * max(0, count - len(values)))
	while len(options.keyp_colors_alternate) < 144:
		options.keyp_colors_alternate.append([0, 0, 0])
	options.keyp_colors_alternate_sensitivity.extend(
		[0] * max(0, len(options.keyp_colors_alternate) - len(options.keyp_colors_alternate_sensitivity)))


@dataclass
class VideoSettings:
	"""Mutable settings owned by one video session, never by the UI module."""

	debug: bool = False
	miditrackname: str = 'Sample Track'
	notes_overlap: bool = False
	resize: bool = False
	resize_width: int = 1280
	resize_height: int = 720
	minimal_duration: float = .1
	ignore_minimal_duration: bool = False
	keyp_delta: float = 90
	octave: int = DEFAULT_BASE_OCTAVE
	auto_octave: bool = False
	tempo: float = 120
	midi_file_format: int = 0
	startframe: int = 1
	endframe: int = -1
	blackkey_relative_position: float = .4
	keyp_spark_y_pos: float = -110
	use_sparks: bool = False
	spark_height: int = 1
	use_alternate_keys: bool = False
	rollcheck: bool = False
	rollcheck_priority: bool = False
	keyp_colors_channel: list = field(default_factory=lambda: [value // 2 for value in range(24)])
	keyp_colors_channel_prog: list = field(default_factory=lambda: [0] * 24)
	xoffset_whitekeys: float = 60
	yoffset_whitekeys: float = 673
	yoffset_blackkeys: float = -30
	whitekey_width: float = 24.6
	keyp_colors_alternate: list = field(default_factory=lambda: [[0, 0, 0] for _ in range(144)])
	keyp_colors_alternate_sensitivity: list = field(default_factory=lambda: [0] * 144)
	keyp_colors: list = field(default_factory=_default_colors)
	keyp_colors_sparks_sensitivity: list = field(default_factory=lambda: [50] * 25)
	keys_pos_cnt: int = 89
	keys_pos: list = field(default_factory=list)
	keys_angle: float = 90
	use_percolor_delta: bool = False
	percolor_delta: list = field(default_factory=lambda: [90] * 20)
	autoclose: bool = True
	sync_notes_start_pos: bool = False
	sync_notes_start_pos_time_delta: float = 1.0
	save_to_disk_message: str = ''
	save_to_disk_per_channel: bool = False
	snap_grid: int = 0
	split_key: int = -1
	calibration_width: int = 0
	calibration_height: int = 0
	line_height: float = 20
	strike_y: float = -1
	analysis_top: float = -1
	analysis_bottom: float = -1
	adaptive_sensitivity: float = 1.0
	detection_mode: str = 'adaptive'
	detection_version: int = 1
	first_note: int = 0
	_ini_data: dict = field(default_factory=dict, repr=False, compare=False)

	@property
	def first_midi(self):
		return self.octave * 12 + self.first_note

	def is_black(self, index):
		return (self.first_note + index) % 12 not in WHITE_NOTES

	def __post_init__(self):
		_pad_arrays(self)


prefs = VideoSettings()
