import io
import json
import threading
import unittest
import wave
from contextlib import contextmanager
from unittest.mock import Mock, patch

import server
from screen_capture import Playback


def sample_wav():
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(bytes(3200))
    return output.getvalue()


def token(text="", *, done=False):
    return json.dumps({"message": {"content": text}, "done": done}).encode()


class OrbStreamingTest(unittest.TestCase):
    def run_turn(self, *, interrupt=False):
        first_played = threading.Event()
        closed = threading.Event()
        playback = Playback(reference=io.BytesIO())
        capture = Mock()
        capture.active.return_value = True
        capture.begin_playback.return_value = playback
        history = Mock()

        @contextmanager
        def ollama(*args):
            def events():
                yield token("The first sentence is ready. ")
                if not first_played.wait(2):
                    raise AssertionError("The first sentence was held until Ollama finished")
                yield token("The second sentence is ready.", done=True)
            try:
                yield events()
            finally:
                closed.set()

        def player(id, current, clips, rate):
            clips = iter(clips)
            self.assertEqual(next(clips), ("The first sentence is ready.", bytes(3200)))
            current.position = 0.1
            if interrupt:
                current.interrupted = True
            first_played.set()
            if interrupt:
                self.assertEqual(list(clips), [])
            else:
                self.assertEqual(list(clips), [("The second sentence is ready.", bytes(3200))])
                current.position = 0.2

        capture.play_stream.side_effect = player
        with (patch.object(server, "SCREEN_CAPTURE", capture),
              patch.object(server, "CHAT_HISTORY", history),
              patch.object(server, "ollama", ollama),
              patch.object(server, "voice_catalog"),
              patch.object(server, "preferred_voice", return_value="phonon/Hugh"),
              patch.object(server.VOICES, "synthesize", return_value=sample_wav()) as synth):
            self.assertIs(server.speak_ollama_turn("capture", 1, {"stream": True}, Mock()), playback)
            self.assertTrue(closed.wait(2))
            self.assertEqual(synth.call_count, 1 if interrupt else 2)
        capture.play_stream.assert_called_once()
        self.assertTrue(playback.finished.is_set())
        expected = "The first sentence is ready."
        if not interrupt:
            expected += " The second sentence is ready."
        history.finish_turn.assert_called_once_with(1, expected)

    def test_first_sentence_plays_before_ollama_finishes(self):
        self.run_turn()

    def test_interruption_cancels_remaining_speech_and_keeps_spoken_history(self):
        self.run_turn(interrupt=True)
