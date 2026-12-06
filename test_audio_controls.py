import unittest
import tempfile
import json
import io
import base64
from pathlib import Path
from unittest.mock import Mock
from unittest.mock import patch
from browser_actions import quiet_browser_result
from personal_assistant import Intent
import audio_setup
from hindi_asr import restore_whisper_text, whisper_tokens
from screen_voice import pcm_wav
from server import Speech


class SpeechLanguageTests(unittest.TestCase):
    def test_whisper_preserves_hindi_characters_split_across_tokens(self):
        word = "कोई"
        data = word.encode()
        pieces = [data[:2], data[2:3], data[3:]]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "tokens.txt"
            source.write_bytes(b"".join(
                base64.b64encode(piece) + b" " + str(index).encode() + b"\n"
                for index, piece in enumerate(pieces)
            ))
            escaped = io.BytesIO()
            whisper_tokens(source, escaped)
        parts = [base64.b64decode(line.split()[0]).decode() for line in escaped.getvalue().splitlines()]
        self.assertEqual(restore_whisper_text("".join(parts)), word)

    def test_hindi_fallback_keeps_english_controls_on_parakeet(self):
        speech = Speech()
        speech.asr = Mock()
        wav = pcm_wav(b"\0\x10" * 2000)
        with patch("server.hindi_ready", return_value=True), patch.object(speech, "decode") as decode, \
                patch("server.HindiWhisper") as whisper:
            decode.return_value = "Jarvis, stop."
            self.assertEqual(speech.transcribe(wav), "Jarvis, stop.")
            whisper.assert_not_called()
            decode.return_value = "Jarvis, spot if I say"
            whisper.return_value.decode.side_effect = [
                ("An unrelated automatic transcript", "ro"),
                ("जार्विस, केसरिया बजाओ स्पॉटिफाई पर।", "hi"),
            ]
            self.assertEqual(speech.transcribe_turn(wav), "जार्विस, केसरिया बजाओ स्पॉटिफाई पर।")
            self.assertEqual(whisper.return_value.decode.call_args.kwargs["language"], "hi")


class AudioControlTests(unittest.TestCase):
    def test_quiet_verified_seek_and_pause(self):
        seek = Intent('browser_follow', '30', 'media_seek')
        self.assertTrue(quiet_browser_result(seek, 'Skipped forward 30 seconds. Video position is now 50 seconds.'))
        self.assertTrue(quiet_browser_result(seek, 'Skipped backward 10 seconds. Video position is now 0 seconds.'))
        self.assertTrue(quiet_browser_result(seek, 'The video is already at the requested position.'))
        for message in ['I requested a seek, but the player did not confirm the new position.', 'No authorized browser tab responded.', 'No loaded video or audio player was found on this page.']:
            self.assertFalse(quiet_browser_result(seek, message))
        self.assertTrue(quiet_browser_result(Intent('browser_follow','','media_pause'), 'Paused the video.'))

    def test_monitor_source_rejected(self):
        with patch.object(audio_setup, 'names', side_effect=[{'speaker.monitor'}, {'speaker'}]), patch.object(audio_setup, 'pulse', side_effect=['speaker.monitor','speaker']) as pulse, patch.dict('os.environ', {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'physical microphone'):
                audio_setup.setup()
            self.assertEqual(pulse.call_count, 2)

    def test_route_existing_and_new_browser_streams_only_on_master(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'audio.json'
            state.write_text(json.dumps({'master_sink': 'speaker', 'sink': 'speaker'}))
            sinks = [{'index': 1, 'name': 'speaker'}, {'index': 2, 'name': audio_setup.SINK}, {'index': 3, 'name': 'headphones'}]
            def stream(index, sink, name):
                return {'index': index, 'sink': sink, 'properties': {'application.name': name}}
            streams = [stream(10, 1, 'Zen Browser'), stream(11, 2, 'Firefox'), stream(12, 3, 'Chromium'), stream(13, 1, 'Echo Cancellation Playback'), stream(14, 1, 'Music player')]
            with patch.object(audio_setup, 'STATE', state), patch.object(audio_setup, 'objects', side_effect=[sinks, streams, sinks, [stream(15, 1, 'Firefox')]]), patch.object(audio_setup, 'pulse') as pulse:
                report = Mock()
                self.assertEqual(audio_setup.route_browser(report=report), 1)
                self.assertEqual(audio_setup.route_browser(report=report), 1)
                self.assertEqual([c.args for c in pulse.call_args_list], [('move-sink-input', '10', audio_setup.SINK), ('move-sink-input', '15', audio_setup.SINK)])

    def test_route_does_not_change_anything_without_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(audio_setup, 'STATE', Path(tmp) / 'missing'), patch.object(audio_setup, 'pulse') as pulse:
            with self.assertRaisesRegex(RuntimeError, 'audio-setup'):
                audio_setup.route_browser()
            pulse.assert_not_called()

    def test_missing_echo_sink_does_not_move_streams(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'audio.json'
            state.write_text(json.dumps({'sink': 'speaker'}))
            with patch.object(audio_setup, 'STATE', state), patch.object(audio_setup, 'objects', return_value=[{'index': 1, 'name': 'speaker'}]), patch.object(audio_setup, 'pulse') as pulse:
                with self.assertRaisesRegex(RuntimeError, 'missing'):
                    audio_setup.route_browser()
                pulse.assert_not_called()

    def test_disable_restores_all_streams_on_jarvis_sink(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'audio.json'
            state.write_text(json.dumps({'sink':'speaker','source':'mic','master_sink':'speaker'}))
            sinks = [{'index':1,'name':'speaker'},{'index':2,'name':audio_setup.SINK}]
            streams = [{'index':10,'sink':2},{'index':11,'sink':2},{'index':12,'sink':1}]
            module = f'42\tmodule-echo-cancel\tsource_name={audio_setup.SOURCE} sink_name={audio_setup.SINK}'
            def pulse(*args):
                return {('list','short','modules'):module, ('get-default-sink',):audio_setup.SINK, ('get-default-source',):audio_setup.SOURCE}.get(args,'')
            with patch.object(audio_setup,'STATE',state), patch.object(audio_setup,'pulse',side_effect=pulse) as call, patch.object(audio_setup,'names',side_effect=[{'speaker'},{'mic'}]), patch.object(audio_setup,'objects',side_effect=[sinks,streams]):
                audio_setup.disable()
                calls = [c.args for c in call.call_args_list]
                self.assertIn(('set-default-sink','speaker'),calls)
                self.assertIn(('set-default-source','mic'),calls)
                self.assertIn(('move-sink-input','10','speaker'),calls)
                self.assertIn(('move-sink-input','11','speaker'),calls)
                self.assertNotIn(('move-sink-input','12','speaker'),calls)
                self.assertEqual(calls[-1],('unload-module','42'))
                self.assertFalse(state.exists())

if __name__ == '__main__': unittest.main()
