"""Isolated experimental voice mixer primitives.

This module does not configure audio devices or start streams. The host must use
an explicitly selected physical input and virtual playback endpoint and present
recording state to the user. Samples are signed 16-bit mono PCM. No macro or
Super state is used.
"""
from __future__ import annotations

from array import array
import math
import threading


class VoiceMixer:
    """Mix an in-memory clip with microphone samples, preserving pause position."""

    def __init__(self, sample_rate: int, fade_ms: int = 8) -> None:
        if not 8000 <= sample_rate <= 192000 or not 1 <= fade_ms <= 100:
            raise ValueError("Unsupported sample rate or fade duration")
        self.sample_rate = sample_rate
        self._fade_samples = max(1, round(sample_rate * fade_ms / 1000))
        self._lock = threading.Lock()
        self._clip = array('h')
        self._position = 0
        self._gain = 0.0
        self._target = 0.0
        self._state = 'stopped'

    def load(self, samples) -> None:
        clip = array('h', samples)
        with self._lock:
            self._clip = clip
            self._position = 0
            self._gain = self._target = 0.0
            self._state = 'stopped'

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def position(self) -> int:
        with self._lock:
            return self._position

    def play(self) -> None:
        with self._lock:
            if not self._clip:
                raise ValueError('No voice clip loaded')
            if self._state == 'stopped' or self._position >= len(self._clip):
                self._position = 0
                self._gain = 0.0
            self._target = 1.0
            self._state = 'playing'

    def pause(self) -> None:
        with self._lock:
            if self._state == 'playing':
                self._target = 0.0
                self._state = 'pausing'

    def stop(self) -> None:
        with self._lock:
            if self._state == 'stopping':
                return
            if self._state in ('playing', 'pausing'):
                self._target = 0.0
                self._state = 'stopping'
            else:
                self._position = 0
                self._gain = self._target = 0.0
                self._state = 'stopped'

    def mix(self, microphone) -> array:
        """Mix one audio block, saturating output and fading clip transitions.

        At pause the saved position is where the fade ended. The microphone
        passes through unchanged when no clip is playing.
        """
        out = array('h')
        with self._lock:
            increment = 1.0 / self._fade_samples
            for mic in microphone:
                sample = 0
                if self._state in ('playing', 'pausing', 'stopping') and self._position < len(self._clip):
                    if self._gain < self._target:
                        self._gain = min(self._target, self._gain + increment)
                    elif self._gain > self._target:
                        self._gain = max(self._target, self._gain - increment)
                    # Fade naturally at end of clip as well as on commands.
                    remaining = len(self._clip) - self._position
                    end_gain = min(1.0, (remaining - 1) / self._fade_samples)
                    sample = round(self._clip[self._position] * min(self._gain, end_gain))
                    self._position += 1
                    if self._position == len(self._clip):
                        self._state = 'stopped'
                        self._position = 0
                        self._gain = self._target = 0.0
                    elif self._gain <= 0.0 and self._state in ('pausing', 'stopping'):
                        if self._state == 'stopping':
                            self._position = 0
                            self._state = 'stopped'
                        else:
                            self._state = 'paused'
                out.append(max(-32768, min(32767, int(mic) + sample)))
        return out


def levels(samples) -> tuple[float, float]:
    """Return peak and RMS in [0, 1] for signed PCM16 samples."""
    values = list(samples)
    if not values:
        return 0.0, 0.0
    peak = max(abs(x) for x in values) / 32768.0
    rms = math.sqrt(sum(x * x for x in values) / len(values)) / 32768.0
    return min(1.0, peak), min(1.0, rms)
