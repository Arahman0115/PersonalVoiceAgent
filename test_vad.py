import io
import os
import unittest
from unittest.mock import Mock, patch

import numpy as np
from echo_guard import EchoGuard
from screen_voice import VoiceDetector, VoiceTurn, vad_setting, FRAME_BYTES, SAMPLES, QUIET_SAMPLES, pcm_wav


class VadTests(unittest.TestCase):
    def detector(self, confidence, rms_threshold=.01):
        detector = VoiceDetector.__new__(VoiceDetector)
        detector.threshold = .80
        detector.min_rms = rms_threshold
        detector.debug = False
        detector.hidden = detector.cell = np.zeros((2, 1, 64), dtype=np.float32)
        detector.session = Mock()
        detector.session.run.return_value = (np.array([confidence]), detector.hidden, detector.cell)
        return detector

    def test_confidence_and_loudness(self):
        loud = np.full(SAMPLES, .04, dtype=np.float32)
        quiet = np.full(SAMPLES, .004, dtype=np.float32)
        self.assertFalse(self.detector(.70)(loud))
        self.assertFalse(self.detector(.99)(quiet))
        self.assertTrue(self.detector(.90)(loud))
        self.assertTrue(self.detector(.99, 0)(quiet))

    def test_config(self):
        with patch.dict(os.environ, {'TEST_VAD': '.90'}):
            self.assertEqual(vad_setting('TEST_VAD', '.80', .01, 1), .90)
        for value in ('nan', '1.2', '-1'):
            with patch.dict(os.environ, {'TEST_VAD': value}):
                with self.assertRaises(ValueError):
                    vad_setting('TEST_VAD', '.80', .01, 1)

    def test_stricter_onset_and_preroll(self):
        turn = VoiceTurn(None)
        block = bytes(FRAME_BYTES)
        for voiced in [True, True, True, False, False, False, False, False]:
            self.assertFalse(turn.add(block, voiced, Mock()))
        self.assertFalse(turn.heard_speech)
        for _ in range(5):
            turn.add(block, True, Mock())
        self.assertTrue(turn.heard_speech)
        self.assertGreater(len(turn.audio), 5 * FRAME_BYTES)
        self.assertIsNotNone(turn.wav())

    def test_two_second_end_unchanged(self):
        turn = VoiceTurn(None)
        block = bytes(FRAME_BYTES)
        report = Mock()
        for _ in range(5):
            turn.add(block, True, report)
        for _ in range((QUIET_SAMPLES - 1) // SAMPLES):
            self.assertFalse(turn.add(block, False, report))
        self.assertTrue(turn.add(block, False, report))

    def test_stricter_barge(self):
        guard = Mock()
        guard.voice_candidate.return_value = bytes(6 * FRAME_BYTES)
        turn = VoiceTurn(guard)
        report = Mock()
        block = bytes(FRAME_BYTES)
        for voiced in [True]*4 + [False]*10:
            turn.add(block, voiced, report, check_barge=True)
        report.assert_not_called()
        for voiced in [True]*6 + [False]*8:
            turn.add(block, voiced, report, check_barge=True)
        report.assert_called_once()
        self.assertEqual(report.call_args.args[0], 'barge_candidate')

    def test_barge_candidate_reduces_overlapping_playback(self):
        rng = np.random.default_rng(42)
        playback = rng.integers(-1800, 1800, 32000, dtype=np.int16)
        echo = (playback[2400:18400] * 0.5).astype('<i2')
        user = rng.integers(-470, 470, len(echo), dtype=np.int16)
        guard = EchoGuard(io.BytesIO(pcm_wav(playback.tobytes())))
        self.assertIsNone(guard.voice_candidate(echo.tobytes(), 16000))
        mixed = echo + user
        cleaned = np.frombuffer(guard.voice_candidate(mixed.tobytes(), 16000), dtype='<i2')
        self.assertGreater(np.corrcoef(cleaned, user)[0, 1], 0.95)


if __name__ == '__main__':
    unittest.main()
