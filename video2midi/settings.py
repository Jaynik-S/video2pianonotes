"""Validated, atomic INI persistence for independent video sessions."""

from __future__ import annotations

import copy
import locale
import math
import os
import tempfile
from configparser import ConfigParser, Error as ConfigError
from pathlib import Path

from video2midi.prefs import WHITE_NOTES, VideoSettings, _pad_arrays, prefs


VIDEO_CONFIGS_SUBDIR = 'configs'
SHARED_DEFAULT_CONFIG = Path(__file__).resolve().parent / '.v2m.ini'


def is_shared_default_config(path: str | Path) -> bool:
	"""Return True when path refers to the repository's shared default .v2m.ini."""
	try:
		return Path(path).expanduser().resolve() == SHARED_DEFAULT_CONFIG.resolve()
	except OSError:
		return False


def default_video_config_path(video_path: str | Path) -> Path:
	"""Return the default per-video calibration path under <video_dir>/configs/."""
	source = Path(video_path)
	return source.parent / VIDEO_CONFIGS_SUBDIR / f'{source.name}.ini'


def find_video_config(video_path: str | Path) -> Path | None:
	"""Look up an existing per-video calibration INI in <video_dir>/configs/."""
	source = Path(video_path)
	configs_dir = source.parent / VIDEO_CONFIGS_SUBDIR
	for candidate in (configs_dir / f'{source.name}.ini', configs_dir / f'{source.stem}.ini'):
		if candidate.is_file():
			return candidate.resolve()
	return None


# The left-hand names are the established INI contract.
_SCALARS = {
	'midi_track_name': ('miditrackname', str),
	'debug': ('debug', bool),
	'notes_overlap': ('notes_overlap', bool),
	'resize': ('resize', bool),
	'resize_width': ('resize_width', int),
	'resize_height': ('resize_height', int),
	'minimal_note_duration': ('minimal_duration', float),
	'ignore_notes_with_minimal_duration': ('ignore_minimal_duration', bool),
	'sensitivity': ('keyp_delta', float),
	'octave': ('octave', int),
	'auto_octave': ('auto_octave', bool),
	'first_note': ('first_note', int),
	'output_midi_tempo': ('tempo', float),
	'midi_file_format': ('midi_file_format', int),
	'frame_start': ('startframe', int),
	'frame_end': ('endframe', int),
	'blackkey_relative_position': ('blackkey_relative_position', float),
	'keys_pos_count': ('keys_pos_cnt', int),
	'keyp_spark_y_pos': ('keyp_spark_y_pos', float),
	'use_sparks': ('use_sparks', bool),
	'spark_height': ('spark_height', int),
	'rollcheck': ('rollcheck', bool),
	'rollcheck_priority': ('rollcheck_priority', bool),
	'use_alternate_keys': ('use_alternate_keys', bool),
	'xoffset_whitekeys': ('xoffset_whitekeys', float),
	'yoffset_whitekeys': ('yoffset_whitekeys', float),
	'yoffset_blackkeys': ('yoffset_blackkeys', float),
	'whitekey_width': ('whitekey_width', float),
	'keys_angle': ('keys_angle', float),
	'use_percolor_sensitivity': ('use_percolor_delta', bool),
	'autoclose': ('autoclose', bool),
	'sync_notes_start_pos': ('sync_notes_start_pos', bool),
	'sync_notes_start_pos_time_delta': ('sync_notes_start_pos_time_delta', float),
	'save_to_disk_message': ('save_to_disk_message', str),
	'save_to_disk_per_channel': ('save_to_disk_per_channel', bool),
	'snap_grid': ('snap_grid', int),
	'split_key': ('split_key', int),
	'calibration_width': ('calibration_width', int),
	'calibration_height': ('calibration_height', int),
	'line_height': ('line_height', float),
	'strike_y': ('strike_y', float),
	'analysis_top': ('analysis_top', float),
	'analysis_bottom': ('analysis_bottom', float),
	'adaptive_sensitivity': ('adaptive_sensitivity', float),
	'detection_mode': ('detection_mode', str),
	'detection_version': ('detection_version', int),
}
_ARRAYS = {
	'color_channel_accordance': ('keyp_colors_channel', int, 1),
	'channel_prog_accordance': ('keyp_colors_channel_prog', int, 1),
	'keyp_colors': ('keyp_colors', int, 3),
	'keyp_colors_sparks_sensitivity': ('keyp_colors_sparks_sensitivity', float, 1),
	'percolor_sensitivity': ('percolor_delta', float, 1),
	'keys_pos': ('keys_pos', float, 2),
	'keyp_colors_alternate': ('keyp_colors_alternate', int, 3),
	'keyp_colors_alternate_sensitivity': ('keyp_colors_alternate_sensitivity', float, 1),
}


def _new_config():
	# Track names and future plugin data may legitimately contain percent signs.
	return ConfigParser(interpolation=None)


def _read_config(path, config):
	try:
		text = path.read_text(encoding='utf-8-sig')
	except UnicodeDecodeError:
		# Original Windows INIs used the platform encoding before UTF-8 persistence.
		text = path.read_text(encoding=locale.getpreferredencoding(False))
	config.read_string(text, source=str(path))


def load_settings(path, base=None) -> VideoSettings:
	"""Return a validated copy; failures never mutate the caller's settings."""
	options = copy.deepcopy(base) if base is not None else VideoSettings()
	# Detector selection belongs to the loaded profile, never the previous video.
	# Retain historical base inheritance for all unrelated preferences.
	options.detection_mode, options.detection_version = 'adaptive', 1
	options.first_note = 0  # Profiles predating automatic placement always started on C.
	path = Path(path)
	try:
		config = _new_config()
		if path.exists():
			_read_config(path, config)
			for key, (attribute, converter) in _SCALARS.items():
				if key in ('octave', 'auto_octave'):
					continue
				if config.has_option('options', key):
					value = config.getboolean('options', key) if converter is bool else converter(config.get('options', key))
					setattr(options, attribute, value)
			has_octave = config.has_option('options', 'octave')
			has_auto_octave = config.has_option('options', 'auto_octave')
			if has_octave:
				raw_octave = config.get('options', 'octave').strip()
				if raw_octave.lower() == 'auto':
					options.auto_octave = True
				else:
					options.octave = int(raw_octave)
					options.auto_octave = config.getboolean('options', 'auto_octave') if has_auto_octave else False
			elif has_auto_octave:
				options.auto_octave = config.getboolean('options', 'auto_octave')
			elif base is None:
				options.auto_octave = True
			for key, (attribute, converter, width) in _ARRAYS.items():
				if not config.has_option('options', key):
					continue
				raw = config.get('options', key).strip()
				if not raw:
					continue
				values = []
				for item in raw.split(','):
					parts = item.split(':')
					if len(parts) != width:
						raise ValueError(f'{key} entries must contain {width} values')
					values.append(converter(parts[0]) if width == 1 else [converter(part) for part in parts])
				setattr(options, attribute, values)
			options._ini_data = {'DEFAULT': dict(config.defaults())}
			options._ini_data.update({section: dict(config.items(section, raw=True)) for section in config.sections()})
		elif base is None:
			options.auto_octave = True
		_pad_arrays(options)
		validate_settings(options)
	except (ValueError, TypeError, IndexError, ConfigError, UnicodeError) as exc:
		raise ValueError(f'Invalid settings in {path}: {exc}') from exc
	return options


def save_settings(path, settings) -> None:
	"""Replace the file atomically, retaining unknown loaded and destination data."""
	options = copy.deepcopy(settings)
	_pad_arrays(options)
	validate_settings(options)
	path = Path(path)
	path.parent.mkdir(parents=True, exist_ok=True)
	config = _new_config()
	config.read_dict(options._ini_data)
	if path.exists():
		_read_config(path, config)
	if not config.has_section('options'):
		config.add_section('options')
	for key, (attribute, converter) in _SCALARS.items():
		value = getattr(options, attribute)
		config.set('options', key, str(int(value)) if converter is bool else str(value))
	for key, (attribute, _, width) in _ARRAYS.items():
		values = getattr(options, attribute)
		serialized = ','.join(str(value) if width == 1 else ':'.join(str(part) for part in value) for value in values)
		config.set('options', key, serialized)
	temporary = None
	try:
		with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
				prefix=f'.{path.name}.', suffix='.tmp', delete=False) as stream:
			temporary = Path(stream.name)
			config.write(stream)
			stream.flush()
			os.fsync(stream.fileno())
		os.replace(temporary, path)
	finally:
		if temporary is not None and temporary.exists():
			temporary.unlink()


def _finite(value, name):
	if not isinstance(value, (int, float)) or not math.isfinite(value):
		raise ValueError(f'{name} must be finite')
	return value


def _integer(value, name, minimum, maximum=None):
	_finite(value, name)
	if int(value) != value or value < minimum or (maximum is not None and value > maximum):
		raise ValueError(f'{name} must be an integer in {minimum}..{maximum if maximum is not None else "infinity"}')


def validate_settings(options=None) -> None:
	"""Validate values independently of the GUI and the legacy singleton."""
	options = prefs if options is None else options
	if options.detection_mode not in ('legacy', 'adaptive'):
		raise ValueError('detection_mode must be legacy or adaptive')
	_integer(options.detection_version, 'detection_version', 1, 1)
	palette_count = len(options.keyp_colors)
	required_lengths = [
		('keyp_colors_channel', max(palette_count, int(options.use_alternate_keys and bool(options.keys_pos)))),
		('keyp_colors_channel_prog', len(options.keyp_colors_channel)),
	]
	if options.use_sparks:
		required_lengths.append(('keyp_colors_sparks_sensitivity', palette_count))
	if options.use_alternate_keys:
		required_lengths.extend((name, len(options.keys_pos)) for name in
								('keyp_colors_alternate', 'keyp_colors_alternate_sensitivity'))
	for name, count in required_lengths:
		if len(getattr(options, name)) < count:
			raise ValueError(f'{name} must contain at least {count} entries')
	for name in ('tempo', 'whitekey_width'):
		if _finite(getattr(options, name), name) <= 0:
			raise ValueError(f'{name} must be greater than zero')
	if _finite(options.adaptive_sensitivity, 'adaptive_sensitivity') <= 0:
		raise ValueError('adaptive_sensitivity must be greater than zero')
	for name in ('strike_y', 'analysis_top', 'analysis_bottom'):
		value = _finite(getattr(options, name), name)
		if value != -1 and value < 0:
			raise ValueError(f'{name} must be -1 (unset) or non-negative')
	for name in ('minimal_duration', 'keyp_delta', 'sync_notes_start_pos_time_delta', 'line_height'):
		if _finite(getattr(options, name), name) < 0:
			raise ValueError(f'{name} must be non-negative')
	for name in ('resize_width', 'resize_height', 'spark_height'):
		_integer(getattr(options, name), name, 1)
	_integer(options.startframe, 'startframe', 0)
	_integer(options.endframe, 'endframe', -1)
	if options.endframe != -1 and options.endframe < options.startframe:
		raise ValueError('endframe must be -1 or at least startframe')
	_integer(options.octave, 'octave', 0, 7)
	if options.first_note not in WHITE_NOTES:
		raise ValueError('first_note must be a white key')
	_integer(options.keys_pos_cnt, 'keys_pos_cnt', 1, 144)
	_integer(options.midi_file_format, 'midi_file_format', 0, 2)
	_integer(options.split_key, 'split_key', -1, 143)
	if options.snap_grid not in (0, 32):
		raise ValueError('snap_grid must be 0 or 32')
	for name in ('calibration_width', 'calibration_height'):
		_integer(getattr(options, name), name, 0)
	if bool(options.calibration_width) != bool(options.calibration_height):
		raise ValueError('calibration dimensions must both be zero or both be positive')
	for name in ('xoffset_whitekeys', 'yoffset_whitekeys', 'yoffset_blackkeys', 'keyp_spark_y_pos', 'keys_angle'):
		_finite(getattr(options, name), name)
	if not 0 <= _finite(options.blackkey_relative_position, 'blackkey_relative_position') <= 1:
		raise ValueError('blackkey_relative_position must be in 0..1')
	for name, maximum in (('keyp_colors_channel', 15), ('keyp_colors_channel_prog', 127)):
		for value in getattr(options, name):
			_integer(value, name, 0, maximum)
	for position in options.keys_pos:
		if len(position) != 2:
			raise ValueError('key positions must contain two finite coordinates')
		for value in position:
			_finite(value, 'key position')
	for name in ('keyp_colors', 'keyp_colors_alternate'):
		for color in getattr(options, name):
			if len(color) != 3:
				raise ValueError(f'{name} must contain RGB colors')
			for value in color:
				_integer(value, name, 0, 255)
	for name in ('percolor_delta', 'keyp_colors_sparks_sensitivity', 'keyp_colors_alternate_sensitivity'):
		for value in getattr(options, name):
			_finite(value, name)
	if any(value < 0 for value in options.percolor_delta):
		raise ValueError('percolor_delta must be non-negative')


def loadsettings(cfgfile: str) -> None:
	"""Load into the existing singleton for legacy imports."""
	loaded = load_settings(cfgfile, prefs)
	vars(prefs).update(vars(loaded))


def savesettings(settingsfile: str) -> None:
	save_settings(settingsfile, prefs)


def compatibleColors(colorBtns: list) -> None:
	_pad_arrays(prefs, len(colorBtns))
