"""Hold one desktop screenshot in memory and notify the local browser."""
import base64
import json
import os
import re
import selectors
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from personal_assistant import scroll_direction, browser_media_intent
from typing import BinaryIO

from desktop_audio import PCM_HEADER, PCM_MAGIC

CAPTURE_TTL = 300
BARGE_PHRASE = re.compile(
    r"\b(?:hey[,\s]+)?jarvis\b(?:[^\w]+[\w']+){0,3}?[^\w]+(?:stop|wait)\b",
    re.IGNORECASE,
)
# A voice-only conversation can request a single frame explicitly. Keep
# passive navigation reports (e.g. "I scrolled down") for shared sessions.
WAKE_PREFIX = re.compile(
    r"\b(?:(?:hey|हे)[,\s]+)?(?:jarvis|जार्विस|जारविस|जर्विस)\b[\s,.:;!?।—–-]*", re.IGNORECASE,
)
END_PHRASE = re.compile(WAKE_PREFIX.pattern + r"end\b", re.IGNORECASE)
END_COMMAND = re.compile(END_PHRASE.pattern + r"[\s,.:;!?—–-]*", re.IGNORECASE)
TERMINATE_PHRASE = re.compile(WAKE_PREFIX.pattern + r"terminate\b", re.IGNORECASE)
TERMINATE_COMMAND = re.compile(TERMINATE_PHRASE.pattern + r"[\s,.:;!?—–-]*", re.IGNORECASE)
QUICK_PHRASES = {
    "terminate": TERMINATE_PHRASE,
    "pause_video": re.compile(WAKE_PREFIX.pattern + r"paused?[\s,]+the[\s,]+video\b", re.IGNORECASE),
    "fullscreen": re.compile(WAKE_PREFIX.pattern + r"full[\s-]*screen\b", re.IGNORECASE),
    "exit_fullscreen": re.compile(WAKE_PREFIX.pattern + r"exit[\s,]+full[\s-]*screen\b", re.IGNORECASE),
}
QUICK_VIDEO_ACTIONS = {
    "pause_video": ("Pause the video", "Pausing the video…"),
    "fullscreen": ("Fullscreen video", "Entering fullscreen…"),
    "exit_fullscreen": ("Exit fullscreen", "Exiting fullscreen…"),
}
STOP_COMMAND = re.compile(WAKE_PREFIX.pattern + r"stop[\s,.:;!?—–-]*", re.IGNORECASE)


def strip_wake_word(text):
    # A brief pre-roll may contain earlier speech. Never execute it.
    match = WAKE_PREFIX.search(text)
    return text[match.end():].strip() if match else None


# Explicit screen requests take precedence over inferred references.
VISIBLE_TARGET = (
    r"(?:(?:(?:my|this|that|current|active|open|visible|the current|the active|the open)\s+)"
    r"(?:(?:current|active|open|visible|browser)\s+){0,2}"
    r"(?:screen|display|monitor|web[ -]?page|web[ -]?site|page|tab|window|browser)\b"
    r"|the (?:screen|display|monitor)\b|the (?:web[ -]?page|page|tab|window) (?:i(?:'m| am) (?:on|viewing|looking at)|on my screen|in front of me)\b)"
)
SCREEN_REQUEST = re.compile(
    r"\b(?:(?:look|check|read|inspect|analyse|analyze|summari[sz]e|describe|view|scan|examine)\s+"
    r"(?:at\s+|out\s+)?" + VISIBLE_TARGET +
    r"|(?:take|grab|capture|send me)\s+(?:a |another |new |the )?(?:screen[ -]?shot|screen capture)\b"
    r"|(?:explain|capture|share|show me|refresh)\s+" + VISIBLE_TARGET +
    r"|(?:can|could|do) you see\s+(?:this\b|" + VISIBLE_TARGET + r")"
    r"|what (?:can|do) you see\b|what am i looking at\b"
    r"|what(?: is|'s)\s+(?:on|in)\s+" + VISIBLE_TARGET +
    r"|what does\s+(?:this\b|" + VISIBLE_TARGET + r")\s+(?:say|show|mean)\b"
    r"|what(?: is|'s) this on (?:my|the) screen\b)",
    re.IGNORECASE,
)
SCREEN_NEGATION = re.compile(
    r"\b(?:don['’]t|do not|never|stop|without|no need to|not to)\s+(?:automatically\s+)?"
    r"(?:look|check|read|inspect|analyse|analyze|summari[sz]e|describe|view|scan|examine|explain|take|grab|capture|share|refresh)\b"
    r"|\b(?:no|without) (?:a )?(?:screen[ -]?shot|screen (?:capture|sharing))\b"
    r"|\b(?:don't|do not|without) (?:use|using|access|accessing) (?:my |the )?screen\b",
    re.IGNORECASE,
)
CONTEXT_TASK = re.compile(
    r"\b(?:help|guide|walk me through|work through|figure out|hint|explain|solve|debug|fix|review|check|read|"
    r"look at|look over|inspect|describe|summari[sz]e|analy[sz]e|interpret|translate|understand|identify|"
    r"answer|compare|make sense of|what|why|how)\b",
    re.IGNORECASE,
)
CONTEXT_REFERENCE = re.compile(
    r"\b(?:(?:this|the current|the open) (?:[\w-]+ ){0,3}"
    r"(?:question|problem|exercise|challenge|assignment|task|prompt|code|snippet|error|warning|message|"
    r"dialog(?:ue)?|chart|graph|table|diagram|image|photo|picture|document|article|form|result|"
    r"interface|layout|section|button|menu|option|example|paragraph|function|output)\b"
    r"|this(?: one)?(?: here)?[.!?\s]*$"
    r"|(?:on|in) (?:my|the|this) (?:screen|display|tab|window)\b"
    r"|(?:what(?:'s| is) (?:wrong |happening )?here|why (?:is|does) this (?:fail(?:ing)?|break(?:ing)?|not work(?:ing)?))\b)",
    re.IGNORECASE,
)
SUPPLIED_CONTEXT = re.compile(
    r"https?://\S+|`[^`]+`|[“\"][^”\"]+[”\"]|\b(?:called|named|titled|that says)\s+\w"
    r"|\b(?:question|problem|error|message|code|prompt|statement)\s*:\s*\S"
    r"|\b(?:\w+(?:Error|Exception)\s*:\s*\S|(?:HTTP(?: status)?|error(?: code)?)\s+[45]\d\d)\b"
    r"|\bgiven (?:an? |the |two |three )\w|\bleet\s*code (?:problem |question )?#?\d+\b",
    re.IGNORECASE,
)
NEW_CONTEXT = re.compile(r"\bthis (?:new|other|different)\b|\bthis(?: one)? here\b", re.IGNORECASE)


def wants_screen(text, *, shared=False, followup=False, recent_text=None):
    media = browser_media_intent(text)
    if scroll_direction(text) or (media and media.extra in ("media_fullscreen", "media_fullscreen_exit")) or SCREEN_NEGATION.search(text):
        return False
    if shared and not followup:
        return False
    if SCREEN_REQUEST.search(text) or (shared and SCREEN_REFRESH.search(text)):
        return True
    if not CONTEXT_TASK.search(text) or not CONTEXT_REFERENCE.search(text) or SUPPLIED_CONTEXT.search(text):
        return False
    return recent_text is None or bool(NEW_CONTEXT.search(text)) or not SUPPLIED_CONTEXT.search(recent_text() or "")


SCREEN_REFRESH = re.compile(
    r"\b(?:(?:this|current|new|another|different) (?:web ?page|tab|screen|site|website|window|display)"
    r"|(?:look|read|check|see|scan|capture|refresh|summari[sz]e) (?:at )?(?:this|again|my screen|the screen)"
    r"|(?:now|how about|what about) (?:this one|now|here)|what (?:can|do) you see"
    r"|what am i looking at|what(?: is|'s) (?:on (?:my|the) screen|in (?:this|the current) tab)"
    r"|scroll(?:ed|ing)? (?:up|down|further|to)|(?:switched|changed|opened|navigated to|went to) (?:to )?(?:a |the |another |different |new )?(?:web ?page|tab|site|website|window)"
    r"|(?:switched|changed) (?:tabs|pages|windows)|(?:top|bottom|rest) of (?:this|the) (?:web ?page|screen)|(?:take|grab) (?:a |another |new )?screenshot"
    r"|(?:look|check|read) (?:at )?(?:the )?(?:screen|page|tab) (?:again|now))\b",
    re.IGNORECASE,
)


@dataclass
class Playback:
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    ready: threading.Event = field(default_factory=threading.Event)
    finished: threading.Event = field(default_factory=threading.Event)
    reference: BinaryIO | None = None
    interrupted: bool = False
    checking: bool = False
    checking_command: bool = False
    position: float = 0.0
    speech: deque[str] = field(default_factory=lambda: deque(maxlen=3))


class ScreenCapture:
    def __init__(self, *, recent_user_text=None):
        self.condition = threading.Condition()
        self.capture = None
        self.version = 0
        self.closed = False
        self.on_terminate = None
        self.recent_user_text = recent_user_text

    def update(self, id, state, **values):
        with self.condition:
            if self.closed:
                return
            if state == "capturing":
                if self.capture:
                    self.cancel(self.capture["id"])
                self.capture = {"id": id, "created": time.monotonic()}
            else:
                capture = self.current(id)
                if capture is None or capture.get("cancelled"):
                    return
                capture["created"] = time.monotonic()
            self.capture.update(values, state=state)
            self.version += 1
            self.condition.notify_all()

    def current(self, id=None):
        # Call while holding the condition lock.
        capture = self.capture
        if capture and not capture.get("live") and time.monotonic() - capture["created"] >= CAPTURE_TTL:
            self.capture = capture = None
            self.version += 1
        if capture and (id is None or capture["id"] == id):
            return capture
        return None

    def image(self, id, *, consume=False):
        with self.condition:
            capture = self.current(id)
            image = capture.get("image") if capture else None
            if image and consume:
                capture.pop("image")
                capture["reference"] = image
                capture.pop("text", None)
                capture["state"] = "sent"
                self.version += 1
                self.condition.notify_all()
            return image

    def reference(self, id, *, forget=False):
        with self.condition:
            capture = self.current(id)
            if capture is None:
                return None
            if forget:
                return capture.pop("reference", None)
            return capture.get("reference")

    def sharing(self, id):
        with self.condition:
            capture = self.current(id)
            return bool(capture and capture.get("share_screen"))

    def refresh_reference(self, id, report):
        request = {"id": uuid.uuid4().hex}
        with self.condition:
            capture = self.current(id)
            if capture is None or capture.get("cancelled"):
                return False
            capture["refresh"] = request
            report(id, "refresh_screen", "Reading the current screen…", request=request["id"])
            try:
                self.condition.wait_for(lambda: request.get("done") or not self.active(id), timeout=75)
                if not self.active(id):
                    return False
                if not request.get("done"):
                    raise RuntimeError("The current screen capture timed out.")
                if request.get("error"):
                    raise RuntimeError(request["error"])
                report(id, "answering", "Reading the current screen…")
                return True
            finally:
                capture.pop("refresh", None)

    def finish_refresh(self, id, event):
        with self.condition:
            capture = self.current(id)
            request = capture.get("refresh") if capture else None
            if not request or request.get("done") or request["id"] != event.get("request"):
                return
            try:
                if event.get("error"):
                    raise ValueError(str(event["error"]))
                image = base64.b64decode(event["data"], validate=True)
                if not 0 < len(image) <= 4_000_000 or not image.startswith(b"\xff\xd8"):
                    raise ValueError("The shared display returned an invalid image.")
                self.update(id, "answering", reference=image)
            except (KeyError, TypeError, ValueError) as exc:
                request["error"] = f"Couldn't capture the current screen. {exc}"
            request["done"] = True
            self.condition.notify_all()

    def cancel(self, id):
        with self.condition:
            capture = self.current(id)
            if capture:
                capture["cancelled"] = True
                playback = capture.get("playback")
                if playback:
                    playback.interrupted = True
                    playback.ready.set()
                self.stop_player(capture)
                self.capture = None
                self.version += 1
                self.condition.notify_all()

    def active(self, id):
        with self.condition:
            capture = self.current(id)
            return capture is not None and not capture.get("cancelled")

    def standby(self, id, report, *, notice=None):
        with self.condition:
            if self.active(id):
                self.cancel(id)
                report(id, "standby", "Standby", **({"notice": notice} if notice else {}))

    def end_session(self, id, event, report):
        with self.condition:
            if "playback" in event:
                capture = self.current(id)
                playback = capture.get("playback") if capture else None
                if (not playback or playback.id != event["playback"]
                        or END_PHRASE.search(" ".join(playback.speech))):
                    return
            self.standby(id, report)

    def terminate(self, id):
        with self.condition:
            if not self.active(id) or self.on_terminate is None:
                return
            self.cancel(id)
        self.on_terminate()

    @staticmethod
    def stop_player(capture):
        player = capture.get("player")
        if player and player.poll() is None:
            player.terminate()

    def begin_playback(self, id, report, wav=None, *, rate=None):
        with self.condition:
            capture = self.current(id)
            if not capture:
                return None
            reference = tempfile.NamedTemporaryFile(prefix="jarvis-voice-", suffix=".wav")
            try:
                reference.write(wav if rate is None else PCM_HEADER.pack(PCM_MAGIC, rate))
                reference.flush()
            except OSError:
                reference.close()
                raise
            playback = Playback(reference=reference)
            self.update(id, "speaking", playback=playback)
            report(id, "speaking", "Speaking · say “Jarvis, stop”",
                   playback=playback.id, source=os.environ.get("JARVIS_MIC_SOURCE", "default"), reference=reference.name)
        playback.ready.wait(timeout=2)
        return playback

    def verify_barge(self, id, playback, encoded, transcribe, report):
        try:
            audio = base64.b64decode(encoded, validate=True)
            if not 3200 <= len(audio) <= 80_000:
                return
            text = transcribe(audio)
            ending = END_PHRASE.search(text)
            if not ending and not BARGE_PHRASE.search(text):
                return
            with self.condition:
                capture = self.current(id)
                if (not capture or capture.get("playback") is not playback or
                    playback.finished.is_set() or playback.interrupted or
                    (END_PHRASE if ending else BARGE_PHRASE).search(" ".join(playback.speech))):
                    return
                if ending:
                    self.standby(id, report)
                    return
                self.interrupt_reply(capture, playback, report)
        except Exception:
            # An undecodable or empty candidate is common while listening.
            return
        finally:
            with self.condition:
                playback.checking = False

    def interrupt_reply(self, capture, playback, report):
        # Called with the condition held after checking playback identity and echo.
        playback.interrupted = True
        self.stop_player(capture)
        self.update(capture["id"], "recording")
        report(capture["id"], "barge_accepted", "Listening · click to end", playback=playback.id)

    def handle_playback_event(self, id, event, transcribe, report, reply=None):
        with self.condition:
            capture = self.current(id)
            playback = capture.get("playback") if capture else None
            if not playback or not playback.reference or playback.id != event.get("playback") or playback.finished.is_set():
                return
            if event["kind"] == "barge_ready":
                playback.ready.set()
            elif event["kind"] == "stop_playback":
                if not playback.interrupted and not BARGE_PHRASE.search(" ".join(playback.speech)):
                    self.interrupt_reply(capture, playback, report)
            elif event["kind"] == "quick_candidate":
                command = event.get("command")
                phrase = QUICK_PHRASES.get(command) if isinstance(command, str) else None
                if (phrase and playback.speech and not playback.interrupted and not playback.checking_command
                        and not phrase.search(" ".join(playback.speech))):
                    playback.checking_command = True
                    threading.Thread(target=self.verify_quick_command,
                                     args=(id, event.get("data"), transcribe, report),
                                     kwargs={"playback": playback, "command": command, "reply": reply}, daemon=True).start()
            elif playback.speech and not playback.checking and not playback.checking_command and not playback.interrupted:
                playback.checking = True
                threading.Thread(target=self.verify_barge,
                                 args=(id, playback, event.get("data"), transcribe, report),
                                 daemon=True).start()

    def verify_quick_command(self, id, encoded, transcribe, report, *,
                             command, first=False, playback=None, reply=None):
        phrase = QUICK_PHRASES.get(command) if isinstance(command, str) else None
        matched = False
        try:
            audio = base64.b64decode(encoded, validate=True)
            if phrase and 3200 <= len(audio) <= 80_000:
                matched = bool(phrase.search(transcribe(audio)))
        except Exception:
            pass
        with self.condition:
            if playback:
                playback.checking_command = False
                capture = self.current(id)
                if (not capture or capture.get("playback") is not playback
                        or (phrase and phrase.search(" ".join(playback.speech)))):
                    return
            if not matched or (command != "terminate" and reply is None):
                if not playback:
                    self.resume_listening(id, report, first=first)
                return
            if command != "terminate":
                if not self.active(id):
                    return
                action, message = QUICK_VIDEO_ACTIONS[command]
                if playback:
                    playback.interrupted = True
                    self.stop_player(self.current(id))
                self.update(id, "answering")
                report(id, "quick_action", message)
        if command == "terminate":
            self.terminate(id)
            return
        if playback:
            playback.finished.wait()
        if self.active(id):
            try:
                reply(id, action, report, followup=not first, action_only=True)
            except Exception as exc:
                self.standby(id, report, notice=str(exc) or "Couldn't complete the video command.")

    def play(self, id, playback, text, duration):
        player = shutil.which("paplay")
        if player is None:
            raise ValueError("Desktop audio playback needs paplay.")
        with self.condition:
            capture = self.current(id)
            if not capture or capture.get("playback") is not playback or playback.interrupted:
                return False
            if capture.get("player") is not None:
                raise ValueError("JARVIS is already playing desktop audio.")
            command = [player, "--latency-msec=250", "--verbose", playback.reference.name]
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE,
                env={**os.environ, "LC_ALL": "C"},
            )
            capture["player"] = process
            playback.speech.append(text)
        try:
            with process:
                try:
                    _, status = process.communicate(timeout=max(35, duration + 15))
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                    raise ValueError("Desktop playback timed out.") from None
        finally:
            with self.condition:
                capture.pop("player", None)
        if process.returncode == 0:
            playback.position = duration
            return True
        times = re.findall(rb"Time: (\d+(?:\.\d+)?) sec;", status)
        if times:
            playback.position = min(duration, float(times[-1]))
        if not playback.interrupted:
            errors = [line.strip() for line in status.splitlines() if line.strip() and not line.startswith(b"Time:")]
            detail = errors[-1].decode(errors="replace")[:240] if errors else ""
            raise ValueError(f"Couldn't play audio through the desktop sound output. {detail}".strip())
        return False

    def play_stream(self, id, playback, clips, rate):
        player = shutil.which("paplay")
        if player is None:
            raise ValueError("Desktop audio playback needs paplay.")
        duration = 0.0
        with tempfile.TemporaryFile() as diagnostics:
            with self.condition:
                capture = self.current(id)
                if not capture or capture.get("playback") is not playback or playback.interrupted:
                    return
                process = subprocess.Popen(
                    [player, "--raw", "--format=s16le", "--channels=1", f"--rate={rate}",
                     "--latency-msec=350", "--verbose"],
                    stdin=subprocess.PIPE, stderr=diagnostics, env={**os.environ, "LC_ALL": "C"},
                )
                capture["player"] = process
            try:
                with selectors.DefaultSelector() as ready:
                    fd = process.stdin.fileno()
                    os.set_blocking(fd, False)
                    ready.register(fd, selectors.EVENT_WRITE)
                    for text, pcm in clips:
                        with self.condition:
                            if playback.interrupted:
                                break
                            playback.reference.write(pcm)
                            playback.reference.flush()
                            playback.speech.append(text)
                        duration += len(pcm) / (2 * rate)
                        pending = memoryview(pcm)
                        while pending and not playback.interrupted:
                            if not ready.select(10):
                                raise ValueError("Desktop playback stopped accepting audio.")
                            pending = pending[os.write(fd, pending):]
            except BrokenPipeError:
                # Inspect the player's exit status below for the cause.
                pass
            finally:
                process.stdin.close()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                with self.condition:
                    capture.pop("player", None)
                diagnostics.seek(0)
                status = diagnostics.read()
                if process.returncode == 0:
                    playback.position = duration
                elif times := re.findall(rb"Time: (\d+(?:\.\d+)?) sec;", status):
                    playback.position = min(duration, float(times[-1]))
            if process.returncode and not playback.interrupted:
                raise ValueError("Desktop audio streaming failed.")

    def wait(self, version):
        with self.condition:
            self.condition.wait_for(lambda: self.closed or self.version != version, timeout=12)
            capture = self.current()
            event = {"state": "idle"}
            if capture and capture.get("share_screen"):
                event = {key: capture[key] for key in ("id", "state", "text", "error") if key in capture}
                event["image"] = "image" in capture
            return self.version, event, self.closed

    def close(self):
        with self.condition:
            if self.capture:
                self.cancel(self.capture["id"])
            self.closed = True
            self.capture = None
            self.condition.notify_all()

    def launch_widget(self, root, port, transcribe, reply, *, transcribe_turn=None):
        python = Path("/usr/bin/python3")
        if not python.is_file() or not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            return None
        url = f"http://127.0.0.1:{port}"
        process = subprocess.Popen(
            [str(python), str(root / "screen_widget.py"), url, sys.executable],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
            env={**os.environ, "GDK_BACKEND": "x11"},
        )
        threading.Thread(
            target=self.read_widget, args=(process, transcribe, reply),
            kwargs={"transcribe_turn": transcribe_turn}, daemon=True,
        ).start()
        return process

    def read_widget(self, process, transcribe, reply, *, transcribe_turn=None):
        def report(id, state, message, **data):
            with self.condition:
                if state != "standby" and not self.active(id):
                    return
                try:
                    process.stdin.write(json.dumps({"id": id, "state": state, "message": message, **data}) + "\n")
                    process.stdin.flush()
                except (OSError, ValueError):
                    pass

        with process.stdout as output:
            for line in output:
                try:
                    event = json.loads(line)
                    id = event["id"]
                    kind = event["kind"]
                    if kind == "capturing":
                        self.update(id, kind, live=True, share_screen=event.get("share_screen") is True)
                    elif kind == "image":
                        image = base64.b64decode(event["data"], validate=True)
                        if self.sharing(id) and 0 < len(image) <= 4_000_000 and image.startswith(b"\xff\xd8"):
                            self.update(id, "attached", image=image)
                    elif kind in {"voice", "followup_voice"}:
                        with self.condition:
                            capture = self.current(id)
                            if not capture:
                                continue
                            previous = capture.get("playback")
                            if event.get("playback") is not None and (
                                not previous or previous.id != event["playback"]
                            ):
                                continue
                        self.update(id, "transcribing")
                        threading.Thread(target=self.finish_voice,
                                         args=(id, event["data"], transcribe_turn or transcribe, reply, report,
                                               kind == "followup_voice", previous, event.get("wake") is True and kind == "voice"),
                                         daemon=True).start()
                    elif kind in {"barge_ready", "barge_candidate", "quick_candidate", "stop_playback"}:
                        self.handle_playback_event(id, event, transcribe, report, reply)
                    elif kind == "end_session":
                        self.end_session(id, event, report)
                    elif kind == "quick_command":
                        threading.Thread(target=self.verify_quick_command,
                                         args=(id, event.get("data"), transcribe, report),
                                         kwargs={"first": event.get("first") is True,
                                                 "command": event.get("command"), "reply": reply}, daemon=True).start()
                    elif kind == "screen_refreshed":
                        self.finish_refresh(id, event)
                    elif kind == "cancel":
                        report(id, "sent", "Stopped")
                        self.cancel(id)
                    elif kind in {"manual", "error"}:
                        self.update(id, kind, live=False, error=event.get("error"))
                    elif kind == "recording":
                        self.update(id, kind)
                except (KeyError, TypeError, ValueError):
                    continue
        with self.condition:
            if self.capture and self.capture.get("live"):
                self.cancel(self.capture["id"])

    def resume_listening(self, id, report, message="Listening for a follow-up…", *, first=False, playback=None):
        with self.condition:
            if self.active(id):
                self.update(id, "waiting")
                report(id, "followup", message, first=first, playback=playback)

    def finish_voice(self, id, encoded, transcribe, reply, report, followup=False, previous=None, wake=False):
        try:
            audio = base64.b64decode(encoded, validate=True)
            text = transcribe(audio).strip()
        except Exception as exc:
            message = f"Couldn't transcribe the question. {exc}"
            self.resume_listening(id, report, message, first=not followup)
            return
        if wake:
            text = strip_wake_word(text)
            if text is None:
                report(id, "sent", "Wake word not confirmed")
                self.cancel(id)
                return
            if not text:
                self.resume_listening(id, report, "Jarvis heard you · listening", first=True)
                return
        if END_COMMAND.fullmatch(text) or (wake and text.rstrip(" ,.!?;:-").casefold() == "end"):
            self.standby(id, report)
            return
        if TERMINATE_COMMAND.fullmatch(text) or (wake and text.rstrip(" ,.!?;:-").casefold() == "terminate"):
            self.terminate(id)
            return
        if STOP_COMMAND.fullmatch(text) or (wake and text.rstrip(" ,.!?;:-").casefold() == "stop"):
            self.resume_listening(id, report, first=not followup)
            return
        if followup and previous and previous.interrupted and (phrase := BARGE_PHRASE.search(text)):
            text = text[phrase.end():].strip(" ,.!?;:-")
            if not text:
                self.resume_listening(id, report)
                return
        if not text:
            self.resume_listening(id, report, "No speech recognized · still listening", first=not followup)
            return
        if not self.active(id):
            return
        self.update(id, "answering")
        report(id, "answering", "Thinking…" if followup or not self.sharing(id) else "Reading your screen…")
        # Commit the spoken portion of an interrupted answer before building the next prompt.
        if previous:
            previous.finished.wait()
            if not self.active(id):
                return
        try:
            shared = self.sharing(id)
            requested = wants_screen(
                text, shared=shared, followup=followup,
                recent_text=(lambda: self.recent_user_text(id)) if followup and self.recent_user_text else None,
            )
            if requested or re.search(r"\b(?:look|screen|page|webpage|website|tab|window|display|screenshot|see)\b", text, re.I) or os.environ.get("JARVIS_SCREEN_DEBUG") == "1":
                print(f"[Screen/orb] transcript={text!r} capture={requested} shared={shared} followup={followup}",
                      file=sys.stderr, flush=True)
            one_shot = None
            try:
                if requested:
                    print("[Screen/orb] Requesting a fresh screenshot", file=sys.stderr, flush=True)
                    if not self.refresh_reference(id, report):
                        return
                    print("[Screen/orb] Screenshot received; preparing vision answer", file=sys.stderr, flush=True)
                    if not shared:
                        one_shot = self.reference(id)
                playback = reply(id, text[:3000], report, followup=followup)
            finally:
                # Do not discard a newer frame from an interrupted follow-up.
                if one_shot is not None:
                    with self.condition:
                        if self.reference(id) is one_shot:
                            self.reference(id, forget=True)
        except Exception as exc:
            message = str(exc) or "Couldn't answer the screen question."
            print(f"[Screen/orb] Request failed: {message}", file=sys.stderr, flush=True)
            with self.condition:
                capture = self.current(id)
                if capture:
                    playback = capture.get("playback")
                    first = not followup
                    token = playback.id if playback and playback is not previous and playback.reference else None
                    self.resume_listening(id, report, message, first=first, playback=token)
        else:
            with self.condition:
                capture = self.current(id)
                if capture and capture["state"] != "music" and (not playback or not playback.interrupted):
                    self.resume_listening(id, report, playback=playback.id if playback else None)
