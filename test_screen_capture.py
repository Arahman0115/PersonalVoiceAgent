import base64
import io
import json
import threading
import unittest
import wave
from unittest.mock import Mock, patch

from desktop_audio import join_wavs
from screen_capture import CAPTURE_TTL, Playback, ScreenCapture, SCREEN_REFRESH, wants_screen


def wav_clip(pcm):
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(pcm)
    return output.getvalue()


class BargeInTest(unittest.TestCase):
    def setUp(self):
        self.capture = ScreenCapture()
        self.playback = Playback(reference=Mock())
        self.player = Mock()
        self.player.poll.return_value = None
        self.capture.update("session", "capturing")
        self.capture.update("session", "speaking", playback=self.playback, player=self.player)
        self.report = Mock()
        self.audio = base64.b64encode(bytes(4000)).decode("ascii")

    def candidate(self, text):
        self.capture.verify_barge("session", self.playback, self.audio, lambda _: text, self.report)

    def test_speech_at_playback_start_cannot_cut_the_reply(self):
        transcribe = Mock(return_value="Jarvis, stop.")
        self.capture.handle_playback_event("session", {
            "kind": "barge_candidate", "playback": self.playback.id, "data": self.audio,
        }, transcribe, self.report)
        transcribe.assert_not_called()
        self.player.terminate.assert_not_called()

    def test_assistant_speech_cannot_cut_the_reply(self):
        self.playback.speech.append("The volume control is at the top.")
        self.candidate("The volume controls are at the top.")
        self.playback.speech.append("Say Jarvis, stop to interrupt.")
        self.candidate("Jarvis stop")
        self.player.terminate.assert_not_called()
        self.report.assert_not_called()

    def test_verified_user_phrase_cuts_playback_only(self):
        self.playback.speech.append("The volume control is at the top.")
        accepted = threading.Event()
        self.report.side_effect = lambda *args, **kwargs: accepted.set()
        self.capture.handle_playback_event("session", {
            "kind": "barge_candidate", "playback": self.playback.id, "data": self.audio,
        }, lambda _: "Jarvis, could you wait? Which menu?", self.report)
        self.assertTrue(accepted.wait(2))
        self.player.terminate.assert_called_once()
        self.assertTrue(self.capture.active("session"))
        self.report.assert_called_once_with(
            "session", "barge_accepted", "Listening · click to end", playback=self.playback.id,
        )

    def test_stop_keyword_cuts_playback_without_transcription(self):
        transcribe = Mock()
        self.playback.speech.append("Here is what I found.")
        self.capture.handle_playback_event("session", {
            "kind": "stop_playback", "playback": self.playback.id,
        }, transcribe, self.report)
        transcribe.assert_not_called()
        self.player.terminate.assert_called_once()
        self.assertTrue(self.capture.active("session"))
        self.report.assert_called_once_with(
            "session", "barge_accepted", "Listening · click to end", playback=self.playback.id,
        )

    def test_stop_keyword_rejects_echo_and_stale_playback(self):
        transcribe = Mock()
        self.capture.handle_playback_event("session", {
            "kind": "stop_playback", "playback": "previous-reply",
        }, transcribe, self.report)
        self.playback.speech.append("Say Jarvis, stop to interrupt.")
        self.capture.handle_playback_event("session", {
            "kind": "stop_playback", "playback": self.playback.id,
        }, transcribe, self.report)
        transcribe.assert_not_called()
        self.player.terminate.assert_not_called()
        self.report.assert_not_called()

    def test_late_candidate_cannot_cut_a_finished_reply(self):
        self.playback.speech.append("The volume control is at the top.")
        self.playback.finished.set()
        self.candidate("Jarvis, stop.")
        self.player.terminate.assert_not_called()

    def test_end_during_playback_goes_to_standby(self):
        self.playback.speech.append("Here is what I found.")
        self.candidate("Jarvis, end. Also open YouTube.")
        self.player.terminate.assert_called_once()
        self.assertFalse(self.capture.active("session"))
        self.report.assert_called_once_with("session", "standby", "Standby")

    def test_assistant_cannot_end_itself(self):
        self.playback.speech.append("You can say Jarvis, end to go to standby.")
        self.candidate("Jarvis, end.")
        self.player.terminate.assert_not_called()
        self.assertTrue(self.capture.active("session"))

    def test_end_while_listening_goes_to_standby_without_a_reply(self):
        for text, wake in (("Jarvis, end.", False), ("Earlier audio. Hey Jarvis. End.", True)):
            with self.subTest(text=text):
                self.capture.update("session", "capturing")
                reply = Mock()
                report = Mock()
                self.capture.finish_voice("session", self.audio, lambda _: text, reply, report, wake=wake)
                self.assertFalse(self.capture.active("session"))
                reply.assert_not_called()
                report.assert_called_once_with("session", "standby", "Standby")

    def test_pause_the_video_still_reaches_the_normal_command_router(self):
        reply = Mock(return_value=None)
        self.capture.finish_voice("session", self.audio, lambda _: "Jarvis, pause the video", reply, self.report)
        reply.assert_called_once_with("session", "Jarvis, pause the video", self.report, followup=False)
        self.assertTrue(self.capture.active("session"))

    def test_keyword_end_cancels_the_session_before_later_audio(self):
        events = [
            {"id": "session", "kind": "end_session"},
            {"id": "session", "kind": "followup_voice", "data": self.audio},
        ]
        widget = Mock()
        widget.stdout = io.StringIO("".join(json.dumps(event) + "\n" for event in events))
        transcribe, reply = Mock(), Mock()
        self.capture.read_widget(widget, transcribe, reply)
        self.assertFalse(self.capture.active("session"))
        self.player.terminate.assert_called_once()
        transcribe.assert_not_called()
        reply.assert_not_called()
        widget.stdin.write.assert_called_once()
        self.assertEqual(json.loads(widget.stdin.write.call_args.args[0])["state"], "standby")

    def test_early_end_from_playback_still_checks_for_echo(self):
        self.playback.speech.append("You can say Jarvis, end to stop listening.")
        self.capture.end_session("session", {"playback": self.playback.id}, self.report)
        self.player.terminate.assert_not_called()
        self.report.assert_not_called()

    def test_end_during_playback_ignores_stale_playback_and_cuts_current_reply(self):
        self.capture.end_session("session", {"playback": "old"}, self.report)
        self.assertTrue(self.capture.active("session"))
        self.player.terminate.assert_not_called()
        self.capture.end_session("session", {"playback": self.playback.id}, self.report)
        self.assertFalse(self.capture.active("session"))
        self.player.terminate.assert_called_once()
        self.report.assert_called_once_with("session", "standby", "Standby")

    def test_terminate_stops_playback_and_requests_shutdown(self):
        self.capture.on_terminate = Mock()
        self.capture.verify_quick_command(
            "session", self.audio, lambda _: "Jarvis, terminate.", self.report,
            command="terminate", playback=self.playback,
        )
        self.player.terminate.assert_called_once()
        self.assertFalse(self.capture.active("session"))
        self.capture.on_terminate.assert_called_once_with()

    def test_terminate_ignores_playback_echo_and_stale_sessions(self):
        self.capture.on_terminate = Mock()
        self.playback.speech.append("Say Jarvis, terminate to quit.")
        for id in ("session", "stale"):
            self.capture.verify_quick_command(
                id, self.audio, lambda _: "Jarvis, terminate.", self.report,
                command="terminate", playback=self.playback,
            )
        self.capture.on_terminate.assert_not_called()

    def test_terminate_can_use_the_regular_transcript(self):
        self.capture.on_terminate = Mock()
        reply = Mock()
        self.capture.finish_voice(
            "session", self.audio, lambda _: "Hey Jarvis. Terminate.", reply, self.report, wake=True,
        )
        self.capture.on_terminate.assert_called_once_with()
        reply.assert_not_called()

    def test_quick_video_pause_only_sends_the_fixed_browser_command(self):
        reply = Mock()
        self.capture.verify_quick_command(
            "session", self.audio, lambda _: "Jarvis paused the video, and open YouTube.",
            self.report, command="pause_video", reply=reply,
        )
        self.report.assert_called_once_with("session", "quick_action", "Pausing the video…")
        reply.assert_called_once_with("session", "Pause the video", self.report, followup=True, action_only=True)

    def test_quick_fullscreen_only_sends_the_fixed_browser_command(self):
        reply = Mock()
        self.capture.verify_quick_command(
            "session", self.audio, lambda _: "Jarvis, full screen, then open YouTube.",
            self.report, command="fullscreen", first=True, reply=reply,
        )
        self.report.assert_called_once_with("session", "quick_action", "Entering fullscreen…")
        reply.assert_called_once_with("session", "Fullscreen video", self.report, followup=False, action_only=True)

    def test_quick_exit_fullscreen_discards_trailing_speech(self):
        reply = Mock()
        self.capture.verify_quick_command(
            "session", self.audio, lambda _: "Jarvis, exit full screen, then open YouTube.",
            self.report, command="exit_fullscreen", first=True, reply=reply,
        )
        self.report.assert_called_once_with("session", "quick_action", "Exiting fullscreen…")
        reply.assert_called_once_with("session", "Exit fullscreen", self.report, followup=False, action_only=True)

    def test_quick_video_pause_can_interrupt_a_reply(self):
        reply = Mock()
        self.playback.finished.set()
        self.capture.verify_quick_command(
            "session", self.audio, lambda _: "Jarvis pause the video", self.report,
            command="pause_video", playback=self.playback, reply=reply,
        )
        self.player.terminate.assert_called_once()
        reply.assert_called_once_with("session", "Pause the video", self.report, followup=True, action_only=True)

    def test_interrupted_player_reports_last_played_position(self):
        self.capture.update("session", "speaking", player=None)
        self.player.__enter__ = Mock(return_value=self.player)
        self.player.__exit__ = Mock()
        self.player.returncode = -15

        def communicate(timeout):
            self.playback.interrupted = True
            self.assertGreater(timeout, 45)
            return None, b"Time: 2.000 sec; Latency: 170000 usec.\rTime: 3.250 sec; Latency: 120000 usec.\r"

        self.player.communicate.side_effect = communicate
        with patch("screen_capture.shutil.which", return_value="/usr/bin/paplay"), patch("screen_capture.subprocess.Popen", return_value=self.player) as start:
            self.assertFalse(self.capture.play("session", self.playback, "Reply", 46))
        start.assert_called_once()
        self.assertIn("--latency-msec=250", start.call_args.args[0])
        self.assertNotIn("--device", start.call_args.args[0])
        self.assertEqual(start.call_args.args[0][-1], self.playback.reference.name)
        self.assertEqual(self.playback.position, 3.25)

    def test_joined_wav_keeps_audio_adjacent(self):
        first = b"\x01\0" * 1600
        second = b"\x02\0" * 3200
        combined, ends = join_wavs([wav_clip(first), wav_clip(second)])
        self.assertEqual(ends, [0.1, 0.3])
        with wave.open(io.BytesIO(combined)) as result:
            self.assertEqual(result.readframes(result.getnframes()), first + second)

    def test_live_conversation_keeps_screen_after_idle(self):
        clock = "screen_capture.time.monotonic"
        with patch(clock, return_value=0):
            self.capture.update("session", "capturing", live=True, reference=b"screen")
        with patch(clock, return_value=CAPTURE_TTL * 10):
            self.assertEqual(self.capture.reference("session"), b"screen")
            self.capture.cancel("session")
            self.assertFalse(self.capture.active("session"))

    def test_unrecognized_speech_keeps_the_conversation_open(self):
        reply = Mock()
        self.capture.finish_voice("session", self.audio, lambda _: "", reply, self.report, followup=True)
        self.assertTrue(self.capture.active("session"))
        self.report.assert_called_once_with("session", "followup", "No speech recognized · still listening",
                                            first=False, playback=None)
        reply.assert_not_called()


class SharingTest(unittest.TestCase):
    def setUp(self):
        self.capture = ScreenCapture()
        self.audio = base64.b64encode(b"voice").decode()
        self.report = Mock()
        self.reply = Mock(return_value=None)

    def test_normal_conversation_does_not_refresh_on_passive_navigation(self):
        self.capture.update("session", "capturing", live=True, share_screen=False)
        with patch.object(self.capture, "refresh_reference") as refresh:
            self.capture.finish_voice("session", self.audio, lambda _: "I scrolled down", self.reply, self.report, followup=True)
        refresh.assert_not_called()
        self.reply.assert_called_once()
        self.assertFalse(self.capture.sharing("session"))
        self.assertFalse(self.capture.refresh_reference("missing", self.report))
        self.assertEqual(self.capture.wait(-1)[1], {"state": "idle"})

    def test_explicit_screen_request_on_first_turn_or_followup(self):
        for followup in (False, True):
            with self.subTest(followup=followup):
                self.capture.update("session", "capturing", live=True, share_screen=False)
                frame = b"\xff\xd8new"
                def report(id, state, message, **kwargs):
                    if state == "refresh_screen":
                        self.capture.finish_refresh(id, {"request": kwargs["request"], "data": base64.b64encode(frame).decode()})
                def reply(id, text, report, **kwargs):
                    self.assertEqual(self.capture.reference(id), frame)
                    self.assertFalse(self.capture.sharing(id))
                self.capture.finish_voice("session", self.audio, lambda _: "Jarvis, look at this", reply, report, followup=followup)
                self.assertIsNone(self.capture.reference("session"))
                self.assertFalse(self.capture.sharing("session"))
                self.capture.finish_voice("session", self.audio, lambda _: "Tell me a joke", self.reply, report, followup=True)
                self.assertIsNone(self.capture.reference("session"))

    def test_screen_request_intent(self):
        for text in ("Can you look at this?", "Look at my screen", "Take a screenshot", "What can you see?", "What does this say?", "Can you see my screen?"):
            self.assertTrue(wants_screen(text), text)
        for text in ("I scrolled down", "I opened a different webpage", "I switched tabs", "Explain that in more detail", "Play Wildflower by Billie Eilish", "Don't take a screenshot", "Do not look at this"):
            self.assertFalse(wants_screen(text), text)
        self.assertTrue(wants_screen("I scrolled down", shared=True, followup=True))

    def test_scroll_command_does_not_capture_before_navigation(self):
        for text in ('Scroll up', 'Scroll back up', 'Scroll down', 'Can you scroll up a little?'):
            self.assertFalse(wants_screen(text, shared=True, followup=True), text)
        self.assertTrue(wants_screen('I scrolled up', shared=True, followup=True))
        self.assertTrue(wants_screen('Scroll up and explain this', shared=True, followup=True))

    def test_current_page_variants(self):
        for text in ("Look at my current page", "Look at my current webpage", "Look at my current web page",
                     "Can you look at the page I am on?", "Look at my current browser tab",
                     "Could you see my current website?", "Explain this webpage", "What is on my current page?",
                     "Check my browser", "Take a screen shot"):
            with self.subTest(text=text):
                self.assertTrue(wants_screen(text))
                self.assertTrue(wants_screen(text, shared=True, followup=True))
        for text in ("Explain the browser cache", "Explain this concept", "Open YouTube to Nexpo",
                     "I scrolled down", "Don't explain this webpage", "Do not look at my current page"):
            self.assertFalse(wants_screen(text), text)

    def test_unresolved_visible_context_triggers_a_screenshot(self):
        for text in ("Can you help me with this LeetCode question?", "Walk me through this exercise",
                     "Why is this failing?", "What does this error mean?", "Summarize this article",
                     "How do I fill out this form?", "Can you help me with this?", "What should I do on this screen?"):
            with self.subTest(text=text):
                self.assertTrue(wants_screen(text))

    def test_supplied_context_and_generic_questions_skip_capture(self):
        for text in ("Can you help me with LeetCode?", "How does merge sort work?", "Explain this concept",
                     "Help me with this LeetCode question called Two Sum", "Check this code: return nums[0]",
                     "What does this error mean? \"Permission denied\"", "Help me with this question, no screenshot",
                     "What does this error mean? TypeError: x is undefined", "How do I fix this HTTP 403 error?",
                     "Help me with this LeetCode problem https://leetcode.com/problems/two-sum/"):
            with self.subTest(text=text):
                self.assertFalse(wants_screen(text))
        recent = lambda: "I'm working on a LeetCode question called Two Sum."
        self.assertFalse(wants_screen("Give me a hint for this question", followup=True, recent_text=recent))
        self.assertTrue(wants_screen("Give me a hint for this new question", followup=True, recent_text=recent))
        self.assertTrue(wants_screen("Look at this tab", followup=True, recent_text=recent))

    def test_wake_leetcode_question_passes_a_one_shot_frame_to_reply(self):
        self.capture.update("session", "capturing", live=True, share_screen=False)
        frame = b"\xff\xd8leetcode"
        def report(id, state, message, **kwargs):
            if state == "refresh_screen":
                self.capture.finish_refresh(id, {"request": kwargs["request"], "data": base64.b64encode(frame).decode()})
        def reply(id, text, report, **kwargs):
            self.assertEqual(text, "can you help me with this LeetCode question?")
            self.assertEqual(self.capture.reference(id), frame)
            self.assertFalse(self.capture.sharing(id))
        mocked_reply = Mock(side_effect=reply)
        self.capture.finish_voice("session", self.audio, lambda _: "Jarvis, can you help me with this LeetCode question?",
                                  mocked_reply, report, wake=True)
        mocked_reply.assert_called_once()
        self.assertIsNone(self.capture.reference("session"))

    def test_wake_current_page_attaches_frame_before_reply(self):
        self.capture.update("session", "capturing", live=True, share_screen=False)
        frame = b"\xff\xd8page"
        def report(id, state, message, **kwargs):
            if state == "refresh_screen":
                self.capture.finish_refresh(id, {"request": kwargs["request"], "data": base64.b64encode(frame).decode()})
        def reply(id, text, report, **kwargs):
            self.assertEqual(text, "look at my current page")
            self.assertEqual(self.capture.reference(id), frame)
            self.assertFalse(self.capture.sharing(id))
        self.capture.finish_voice("session", self.audio, lambda _: "Jarvis, look at my current page", reply, report, wake=True)
        self.assertIsNone(self.capture.reference("session"))

    def test_capture_failure_never_calls_text_reply(self):
        self.capture.update("session", "capturing", live=True, share_screen=False)
        def report(id, state, message, **kwargs):
            if state == "refresh_screen":
                self.capture.finish_refresh(id, {"request": kwargs["request"], "error": "Permission denied"})
            if state == "followup":
                self.assertIn("Permission denied", message)
        self.capture.finish_voice("session", self.audio, lambda _: "Look at my current page", self.reply, report)
        self.reply.assert_not_called()
        self.assertTrue(self.capture.active("session"))

    def test_refresh_phrases(self):
        for text in ("I've scrolled down", "I opened a different webpage", "I switched tabs" ,
                     "Look at this page", "Summarize this tab", "Take another screenshot", "What about now?"):
            with self.subTest(text=text):
                self.assertIsNotNone(SCREEN_REFRESH.search(text))
        self.assertIsNone(SCREEN_REFRESH.search("Can you explain that in more detail?"))

    def test_shared_followup_refreshes_only_on_request(self):
        self.capture.update("session", "capturing", live=True, share_screen=True, reference=b"old")
        with patch.object(self.capture, "refresh_reference", return_value=True) as refresh:
            self.capture.finish_voice("session", self.audio, lambda _: "Explain that in more detail", self.reply, self.report, followup=True)
            refresh.assert_not_called()
            self.capture.finish_voice("session", self.audio, lambda _: "I scrolled down", self.reply, self.report, followup=True)
            refresh.assert_called_once_with("session", self.report)
        self.assertEqual(self.reply.call_count, 2)

    def test_refresh_replaces_reference_and_cancel_revokes_sharing(self):
        self.capture.update("session", "capturing", live=True, share_screen=True, reference=b"old")
        new = b"\xff\xd8new"
        def report(id, state, message, **kwargs):
            if state == "refresh_screen":
                self.capture.finish_refresh(id, {"request": kwargs["request"], "data": base64.b64encode(new).decode()})
        self.assertTrue(self.capture.refresh_reference("session", report))
        self.assertEqual(self.capture.reference("session"), new)
        self.capture.cancel("session")
        self.capture.update("next", "capturing", live=True, share_screen=False)
        self.assertFalse(self.capture.sharing("next"))
        self.assertIsNone(self.capture.reference("next"))


if __name__ == "__main__":
    unittest.main()
