from pathlib import Path
import tempfile
import unittest

from video2midi.prefs import prefs
from video2midi.settings import *

FIXTURE_PATH = Path(__file__).with_name('spin.mp4.ini')


class TestMySettings(unittest.TestCase):

	def test_a_settings_load(self) -> None:
		self.assertEqual(prefs.xoffset_whitekeys, 60)
		loadsettings(str(FIXTURE_PATH))
		self.assertEqual(prefs.xoffset_whitekeys, 99)

	def test_b_persist_octave(self) -> None:
		ini = tempfile.NamedTemporaryFile(suffix='.ini').name
		prefs.octave = 2
		savesettings(ini)
		prefs.octave = 3
		loadsettings(ini)
		self.assertEqual(prefs.octave, 2)

	def test_c_compatible_size(self) -> None:
		loadsettings(str(FIXTURE_PATH))
		self.assertEqual(len(prefs.keyp_colors_channel_prog),14);

		colorBtns = []
		for i in range(22):
			colorBtns.append( [0,0,0] )

		compatibleColors(colorBtns)
		self.assertEqual(len(prefs.keyp_colors_channel_prog),22);

	def test_d_compatible_loaded_color_count(self) -> None:
		original_colors = [list(color) for color in prefs.keyp_colors]
		original_channels = list(prefs.keyp_colors_channel)
		original_programs = list(prefs.keyp_colors_channel_prog)
		original_percolor_delta = list(prefs.percolor_delta)
		original_sparks = list(prefs.keyp_colors_sparks_sensitivity)

		try:
			prefs.keyp_colors = [[index, index, index] for index in range(30)]
			prefs.keyp_colors_channel = [0]
			prefs.keyp_colors_channel_prog = [0, 1]
			prefs.percolor_delta = [90, 91, 92]
			prefs.keyp_colors_sparks_sensitivity = [50, 51, 52, 53]

			compatibleColors(prefs.keyp_colors)

			self.assertEqual(len(prefs.keyp_colors_channel), 30)
			self.assertEqual(len(prefs.keyp_colors_channel_prog), 30)
			self.assertEqual(len(prefs.percolor_delta), 30)
			self.assertEqual(len(prefs.keyp_colors_sparks_sensitivity), 30)
		finally:
			prefs.keyp_colors = original_colors
			prefs.keyp_colors_channel = original_channels
			prefs.keyp_colors_channel_prog = original_programs
			prefs.percolor_delta = original_percolor_delta
			prefs.keyp_colors_sparks_sensitivity = original_sparks

if __name__ == '__main__':
	unittest.main()
