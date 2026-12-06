import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from screen_capture import ScreenCapture, strip_wake_word
from wake_word import MODEL_FILES, WAKE_GAIN, ready, wake_samples


class WakeTest(unittest.TestCase):
    def setUp(self):
        self.capture = ScreenCapture()
        self.capture.update('session', 'capturing', live=True, share_screen=False)
        self.report = Mock()
        self.reply = Mock(return_value=None)
        self.audio = base64.b64encode(b'voice').decode()

    def speak(self, text, wake=True):
        self.capture.finish_voice('session', self.audio, lambda _: text, self.reply, self.report, wake=wake)

    def test_word_variants(self):
        self.assertEqual(strip_wake_word('Jarvis, play music.'), 'play music.')
        self.assertEqual(strip_wake_word('Hey JARVIS! Open YouTube.'), 'Open YouTube.')
        self.assertEqual(strip_wake_word('Earlier conversation. Jarvis, play music.'), 'play music.')
        self.assertEqual(strip_wake_word('Jarvis.'), '')
        self.assertIsNone(strip_wake_word('Jarvisian'))
        self.assertEqual(strip_wake_word('जार्विस, कोई सी बजाओ'), 'कोई सी बजाओ')

    def test_direct_command_without_screen(self):
        with patch.object(self.capture, 'refresh_reference') as refresh:
            self.speak('Jarvis, play Wildflower by Billie Eilish.')
        refresh.assert_not_called()
        self.reply.assert_called_once_with('session', 'play Wildflower by Billie Eilish.', self.report, followup=False)
        self.assertFalse(self.capture.sharing('session'))

    def test_wake_alone_waits_for_command(self):
        self.speak('Jarvis!')
        self.reply.assert_not_called()
        self.report.assert_called_once_with('session', 'followup', 'Jarvis heard you · listening', first=True, playback=None)
        self.assertTrue(self.capture.active('session'))

    def test_false_activation_discarded(self):
        self.speak('Open YouTube.')
        self.reply.assert_not_called()
        self.assertFalse(self.capture.active('session'))

    def test_explicit_screenshot(self):
        with patch.object(self.capture, 'refresh_reference', return_value=True) as refresh:
            self.speak('Jarvis, look at this.')
        refresh.assert_called_once_with('session', self.report)
        self.assertFalse(self.capture.sharing('session'))

    def test_manual_conversation_unchanged(self):
        self.speak('What is Jarvis?', wake=False)
        self.reply.assert_called_once_with('session', 'What is Jarvis?', self.report, followup=False)

    def test_missing_model_disables_standby(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory)
            self.assertFalse(ready(model))
            for filename in MODEL_FILES.values():
                (model / filename).touch()
            self.assertTrue(ready(model))

    def test_wake_input_boost_keeps_ordinary_mic_samples_intact(self):
        import numpy as np

        quiet = np.array([-0.003, 0.005], dtype=np.float32)
        np.testing.assert_allclose(wake_samples(quiet), quiet * WAKE_GAIN)
        np.testing.assert_allclose(quiet, [-0.003, 0.005])
        loud = np.array([-0.2, 0.5], dtype=np.float32)
        self.assertLessEqual(float(np.max(np.abs(wake_samples(loud)))), 0.951)


if __name__ == '__main__':
    unittest.main()
