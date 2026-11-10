import math
import os
import tempfile
from numbers import Integral

from midiutil.MidiFile import MIDIFile


class midinotes:
	def __init__(self, midi_file_format) -> None:
		self.debug = 0
		self.notes = []
		self.miditrackname = 'Sample Track'
		self.tempo = 0
		self.track = 0
		self.midi_file_format = int(midi_file_format)
		self._track_settings = []
		self._program_changes = []
		print('initialize midifile...')
		self.mf = self._new_midi()
		print('initialize midifile done.')

	def _new_midi(self):
		return MIDIFile(1,file_format=self.midi_file_format,
					removeDuplicates=True,
					deinterleave=False,
					adjust_origin=False)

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
			if channel is not None:
				name = f'{name} channel={channel+1} '
			midi.addTrackName(track, time, name)
			midi.addTempo(track, time, tempo)
		programs = [change for change in self._program_changes if channel is None or change[1] == channel]
		if channel is not None and not programs:
			programs = [(self.track, channel, 0)]
		for track, program_channel, program in programs:
			midi.addProgramChange(track, program_channel, 0, program)
		for note in self.notes:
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
		if len(self.notes) < 1:
			return 0, 'No notes to save..'
		try:
			self._write_atomic(self._build_midi(), filename)
		except Exception as E:
			print(f'Error on save to disk:{E}')
			return -1, f"Can't save to disk:{filename}"
		return 1, f'Saved to disk:{filename}'

	def save_to_disk_per_channel(self, filename: str) -> tuple[int, str]:
		if len(self.notes) < 1:
			return 0, 'No notes to save..'
		try:
			fname,ext = os.path.splitext(filename)
			channels = sorted({note['channel'] for note in self.notes})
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
