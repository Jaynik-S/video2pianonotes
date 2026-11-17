import math
import os
import tempfile
from numbers import Integral

from midiutil.MidiFile import MIDIFile


def _normalize_note_events(notes, ticks_per_beat):
	"""Copy beat events into unambiguous per-pitch MIDI tick intervals.

	Coincident attacks have one representable voice (first velocity, longest end).
	A later distinct attack ends the earlier voice. Subtick durations have no MIDI
	interval and are dropped before they can truncate a representable note.
	"""
	groups = {}
	stats = dict(input_count=len(notes), output_count=0, coalesced_count=0,
				 truncated_count=0, dropped_subtick_count=0)
	for note in notes:
		start = int(note['start_time'] * ticks_per_beat)
		duration = int(note['duration'] * ticks_per_beat)
		if duration < 1:
			stats['dropped_subtick_count'] += 1
			continue
		key = note['track'], note['channel'], note['note']
		groups.setdefault(key, []).append(dict(note, start_time=start, duration=duration))
	result = []
	for key in sorted(groups):
		voices = []
		for note in sorted(groups[key], key=lambda item: item['start_time']):
			if voices and voices[-1]['start_time'] == note['start_time']:
				voices[-1]['duration'] = max(voices[-1]['duration'], note['duration'])
				stats['coalesced_count'] += 1
			else:
				voices.append(note)
		for previous, following in zip(voices, voices[1:]):
			if previous['start_time'] + previous['duration'] > following['start_time']:
				previous['duration'] = following['start_time'] - previous['start_time']
				stats['truncated_count'] += 1
		result.extend(voices)
	stats['output_count'] = len(result)
	return result, stats


class midinotes:
	def __init__(self, midi_file_format, *, normalize_note_overlaps=False) -> None:
		self.debug = 0
		self.notes = []
		self.miditrackname = 'Sample Track'
		self.tempo = 0
		self.track = 0
		self.midi_file_format = int(midi_file_format)
		self.normalize_note_overlaps = normalize_note_overlaps
		self._track_settings = []
		self._program_changes = []
		print('initialize midifile...')
		self.mf = self._new_midi()
		print('initialize midifile done.')

	def _new_midi(self):
		return MIDIFile(1,file_format=self.midi_file_format,
					removeDuplicates=True,
					deinterleave=False,
					adjust_origin=False,
					eventtime_is_ticks=self.normalize_note_overlaps)

	def _serialization(self):
		if self.normalize_note_overlaps:
			return _normalize_note_events(self.notes, self.mf.ticks_per_quarternote)
		return self.notes, dict(input_count=len(self.notes), output_count=len(self.notes),
			coalesced_count=0, truncated_count=0, dropped_subtick_count=0)

	@property
	def serialization_stats(self):
		return self._serialization()[1]

	@property
	def serialized_note_count(self):
		return self.serialization_stats['output_count']

	@property
	def serialized_channels(self):
		return tuple(sorted({note['channel'] for note in self._serialization()[0]}))

	def addNote(self, track, channel, note, start_time, duration, volume):
		for name, value, maximum in [('channel', channel, 15), ('note', note, 127), ('volume', volume, 127)]:
			if not isinstance(value, Integral) or not 0 <= value <= maximum:
				raise ValueError(f'{name} must be an integer between 0 and {maximum}')
		for name, value in [('start_time', start_time), ('duration', duration)]:
			self._validate_time(value, name)
		self.notes.append( {'track' : track, 'channel' : channel, 'note' : note, 'start_time' : start_time, 'duration' : duration, 'volume' : volume } )

	def sync_start_pos(self, time_delta: float = 0.25, abs_time_delta: bool = False):
		"""Align onset-sorted windows using a tolerance in MIDI beats.

		abs_time_delta remains accepted for callers using the original API;
		sorted onsets make the difference nonnegative in either mode.
		"""
		self._validate_time(time_delta, 'time_delta')
		anchor = None
		for note in sorted(self.notes, key=lambda note: note['start_time']):
			onset = note['start_time']
			if anchor is None or onset - anchor >= time_delta:
				anchor = onset
			else:
				note['start_time'] = anchor

	@staticmethod
	def _validate_time(value, name):
		try:
			valid = math.isfinite(value) and value >= 0
		except (TypeError, ValueError, OverflowError):
			valid = False
		if not valid:
			raise ValueError(f'{name} must be finite and nonnegative')

	def setup_track(self, time, trackName, tempo ):
		self.miditrackname = trackName
		self.tempo = tempo
		self.mf.addTrackName(self.track, time, trackName)
		self.mf.addTempo(self.track, time, tempo )
		self._track_settings.append((self.track, time, trackName, tempo))

	def addProgramChange(self, track, channel, program):
		self.mf.addProgramChange(track, channel, 0, program)
		self._program_changes.append((track, channel, program))

	def _build_midi(self, channel=None):
		# MIDIUtil finalizes its event lists during serialization; never reuse them.
		midi = self._new_midi()
		for track, time, name, tempo in self._track_settings:
			if self.normalize_note_overlaps:
				time = int(time * midi.ticks_per_quarternote)
			if channel is not None:
				name = f'{name} channel={channel+1} '
			midi.addTrackName(track, time, name)
			midi.addTempo(track, time, tempo)
		programs = [change for change in self._program_changes if channel is None or change[1] == channel]
		if channel is not None and not programs:
			programs = [(self.track, channel, 0)]
		for track, program_channel, program in programs:
			midi.addProgramChange(track, program_channel, 0, program)
		for note in self._serialization()[0]:
			if channel is None or note['channel'] == channel:
				midi.addNote(note['track'], note['channel'], note['note'], note['start_time'], note['duration'], note['volume'])
		return midi

	@staticmethod
	def _write_atomic(midi, filename):
		temporary = None
		try:
			filename = os.path.abspath(filename)
			with tempfile.NamedTemporaryFile(mode='wb', dir=os.path.dirname(filename),
					prefix=f'.{os.path.basename(filename)}.', suffix='.tmp', delete=False) as outf:
				temporary = outf.name
				midi.writeFile(outf)
			os.replace(temporary, filename)
		finally:
			if temporary is not None and os.path.exists(temporary):
				os.unlink(temporary)

	def save_to_disk(self, filename: str) -> tuple[int, str]:
		if self.serialized_note_count < 1:
			return 0, 'No notes to save..'
		try:
			self._write_atomic(self._build_midi(), filename)
		except Exception as E:
			print(f'Error on save to disk:{E}')
			return -1, f"Can't save to disk:{filename}"
		return 1, f'Saved to disk:{filename}'

	def save_to_disk_per_channel(self, filename: str) -> tuple[int, str]:
		if self.serialized_note_count < 1:
			return 0, 'No notes to save..'
		try:
			fname,ext = os.path.splitext(filename)
			channels = self.serialized_channels
		except Exception as E:
			print(f'Error on save to disk:{E}')
			return -1, f"Can't save to disk:{filename}"
		failed = []
		for channel in channels:
			channel_filename = f'{fname}_channel_{channel+1}{ext}'
			try:
				self._write_atomic(self._build_midi(channel), channel_filename)
			except Exception as E:
				print(f'Error on save to disk:{E}')
				failed.append(channel_filename)
		if failed:
			return -1, f"Can't save to disk: {', '.join(failed)}"
		return 1, f'Saved to disk: {fname}_channel_[1..16]{ext} '
