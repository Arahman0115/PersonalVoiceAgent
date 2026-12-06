"""Compare a barge-in candidate with the audio JARVIS sent to the speakers."""
import math
import wave

import numpy as np

from desktop_audio import PCM_HEADER, PCM_MAGIC

ANALYSIS_RATE = 4000
MIC_RATE = 16000


def speech_band(samples, rate):
    # Low-pass before resampling, then remove bass that is sensitive to room acoustics.
    width = math.ceil(rate / ANALYSIS_RATE)
    samples = np.convolve(samples, np.ones(width) / width, mode="same")
    samples = np.interp(np.arange(0, len(samples), rate / ANALYSIS_RATE),
                        np.arange(len(samples)), samples)
    return samples - np.convolve(samples, np.ones(11) / 11, mode="same")


def echo_match(reference, candidate, *, clean=False):
    if len(reference) < len(candidate):
        return False, None
    energy = np.dot(candidate, candidate)
    if energy < 1e-8:
        return False, None

    # Search over unknown device/room delay with normalized cross-correlation.
    size = 1 << (len(reference) + len(candidate) - 1).bit_length()
    convolution = np.fft.irfft(np.fft.rfft(reference, size) *
                               np.fft.rfft(candidate[::-1], size), size)
    correlation = convolution[len(candidate) - 1:len(reference)]
    sums = np.concatenate(([0.0], np.cumsum(reference ** 2)))
    power = sums[len(candidate):] - sums[:-len(candidate)]
    scores = np.abs(correlation) / np.sqrt(energy * np.maximum(power, 1e-8))
    start = int(np.argmax(scores))
    if scores[start] >= 0.80 and not clean:
        return True, None
    if scores[start] < 0.45:
        return False, None

    # Fit the strongest nearby reflections as well as the direct path.
    # Validate on alternating blocks of the candidate to reject overfitting.
    radius = ANALYSIS_RATE * 35 // 1000
    distances = np.arange(max(0, start - radius), min(len(scores), start + radius + 1))
    peaks = []
    for offset in distances[np.argsort(-scores[distances])]:
        if all(abs(offset - peak) >= 12 for peak in peaks):
            peaks.append(offset)
            if len(peaks) == 5:
                break
    offsets = np.unique(np.concatenate([np.arange(peak - 5, peak + 6) for peak in peaks]))
    padded = np.pad(reference, 5)
    taps = padded[np.arange(len(candidate))[:, None] + offsets + 5]
    train = np.arange(len(candidate)) // 16 % 2 == 0
    fit, *_ = np.linalg.lstsq(taps[train], candidate[train], rcond=0.035)
    residual = candidate - taps @ fit
    remaining = np.dot(residual[~train], residual[~train]) / max(np.dot(candidate[~train], candidate[~train]), 1e-8)
    if clean and 0.10 < remaining < 0.85:
        return False, start
    return remaining <= 0.40, None


def matches_echo(reference, candidate):
    return echo_match(reference, candidate)[0]


class EchoGuard:
    def __init__(self, reference):
        self.reference = reference
        self.clip = None
        self.full_clip = None
        self.stream_rate = None
        self.remainder = b""

    def playback_reference(self):
        if self.clip is None:
            magic, self.stream_rate = PCM_HEADER.unpack(self.reference.read(PCM_HEADER.size))
            if magic == PCM_MAGIC:
                self.clip = np.zeros(ANALYSIS_RATE // 4)
                self.full_clip = np.zeros(MIC_RATE // 4)
            else:
                self.stream_rate = None
                self.reference.seek(0)
                with wave.open(self.reference, "rb") as wav:
                    source = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2") / 32768
                    self.clip = np.pad(speech_band(source, wav.getframerate()), ANALYSIS_RATE // 4)
                    self.full_clip = np.pad(self.resample(source, wav.getframerate()), MIC_RATE // 4)
        if self.stream_rate:
            raw = self.remainder + self.reference.read()
            end = len(raw) - len(raw) % 2
            if end >= 128:
                samples = np.frombuffer(raw[:end], dtype="<i2") / 32768
                self.clip = np.concatenate((self.clip, speech_band(samples, self.stream_rate)))
                self.full_clip = np.concatenate((self.full_clip, self.resample(samples, self.stream_rate)))
                self.remainder = raw[end:]
            else:
                self.remainder = raw
        return np.pad(self.clip, (0, ANALYSIS_RATE // 4)) if self.stream_rate else self.clip

    @staticmethod
    def resample(samples, rate):
        return np.interp(np.arange(0, len(samples), rate / MIC_RATE), np.arange(len(samples)), samples)

    def is_echo(self, pcm, rate):
        candidate = speech_band(np.frombuffer(pcm, dtype="<i2") / 32768, rate)
        return matches_echo(self.playback_reference(), candidate)

    def voice_candidate(self, pcm, rate):
        samples = np.frombuffer(pcm, dtype="<i2") / 32768
        candidate = speech_band(samples, rate)
        echo, delay = echo_match(self.playback_reference(), candidate, clean=True)
        if echo:
            return None
        if delay is not None and rate == MIC_RATE:
            # Use the coarse delay estimate to remove echo at the microphone's full sample rate.
            start = delay * (rate // ANALYSIS_RATE)
            reference = np.pad(self.full_clip, (4, MIC_RATE // 4 + 4))
            window = reference[start:start + len(samples) + 8]
            if len(window) == len(samples) + 8:
                taps = np.lib.stride_tricks.sliding_window_view(window, 9)
                fit, *_ = np.linalg.lstsq(taps[::4], samples[::4], rcond=0.035)
                samples = samples - taps @ fit
        peak = float(np.max(np.abs(samples)))
        gain = max(1.0, min(24.0, 0.25 / max(peak, 1e-6)))
        return np.clip(samples * (32768 * gain), -32768, 32767).astype("<i2").tobytes()
