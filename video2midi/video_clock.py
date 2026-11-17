"""Strict decoded presentation clock for adaptive recognition only."""

import math

import cv2


class PresentationClock:
    """Keep image/time pairs intact and bound EOF by the last measured interval.

    FPS supplies only a one-frame source's exclusive tail, never motion samples.
    Decoders without usable PTS are unsupported: metadata alone cannot verify CFR.
    """

    def __init__(self, fps):
        self.previous = None
        self.interval = 1 / fps

    def read(self, capture):
        success, image = capture.read()
        if not success or image is None:
            return None, None
        milliseconds = capture.get(cv2.CAP_PROP_POS_MSEC)
        if not isinstance(milliseconds, (int, float)) or not math.isfinite(milliseconds) or milliseconds < 0:
            self._invalid()
        timestamp = milliseconds / 1000.
        if self.previous is not None:
            if timestamp <= self.previous:
                self._invalid()
            self.interval = timestamp - self.previous
        self.previous = timestamp
        return image, timestamp

    def eof_boundary(self):
        return self.previous + self.interval

    @staticmethod
    def _invalid():
        raise ValueError('Adaptive source timestamp must be finite and strictly increasing; '
                         'this decoder has no usable presentation clock. Use a decoder/source '
                         'with measured PTS or select legacy mode explicitly')
