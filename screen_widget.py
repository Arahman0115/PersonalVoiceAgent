"""Floating GNOME/XWayland orb for voice and screen conversations."""
import argparse
import base64
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

from monitor_capture import take_screenshot
from orb_widget import Orb
from wake_word import ready as wake_ready

SIZE = 132
CONVERSATION_IDLE_SECONDS = 180
COMMAND_PENDING = object()


class Widget:
    def __init__(self, window, url, voice_python):
        self.window, self.url = window, url
        self.events = queue.SimpleQueue()
        self.voice_python = voice_python
        self.recorder = None
        wake_requested = os.environ.get("JARVIS_WAKE_WORD", "1") != "0"
        self.wake_enabled = wake_requested and wake_ready()
        if wake_requested and not self.wake_enabled:
            print("[Wake] Not configured; run ./run.sh --wake-setup", file=sys.stderr, flush=True)
        self.wake_process = None
        self.wake_events = queue.SimpleQueue()
        self.wake_capture = False
        self.wake_session = False
        self.wake_retry = 0.0
        self.wake_stop_at = None
        self.wake_discard = False
        self.barge = None
        self.orb = Orb(SIZE)
        self.amplitude = self.level = 0.0
        self.started = time.monotonic()
        self.state = "idle"
        self.capture_id = None
        self.followup = False
        self.share_screen = False
        self.hover_deadline = 0.0
        self.stopped = threading.Event()
        self.drag = None
        self.dragged = False

        screen = window.get_screen()
        visual = screen.get_rgba_visual()
        if visual is None:
            raise RuntimeError("JARVIS needs a composited desktop for a transparent orb.")
        window.set_visual(visual)
        window.set_app_paintable(True)
        window.set_name("jarvis-orb")
        window.set_title("JARVIS voice assistant")
        window.set_keep_above(True)
        window.set_accept_focus(False)
        window.set_focus_on_map(False)
        window.set_decorated(False)
        window.set_resizable(False)
        window.set_default_size(SIZE, SIZE)
        window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                          | Gdk.EventMask.BUTTON1_MOTION_MASK)
        window.connect("button-press-event", self.press)
        window.connect("motion-notify-event", self.move)
        window.connect("button-release-event", self.release)
        window.connect("destroy", self.shutdown)
        self.image = Gtk.Image()
        self.image.set_size_request(SIZE, SIZE)
        window.add(self.image)

        self.status_window = Gtk.Window(type=Gtk.WindowType.POPUP)
        self.status_window.set_name("jarvis-caption")
        self.status_window.set_accept_focus(False)
        self.label = Gtk.Label()
        self.label.set_margin_start(12)
        self.label.set_margin_end(12)
        self.label.set_margin_top(7)
        self.label.set_margin_bottom(7)
        self.status_window.add(self.label)
        # Non-grabbing popup: hovering reveals the action without intercepting
        # a normal click or making the orb itself a screen capture button.
        self.share_menu = Gtk.Window(type=Gtk.WindowType.POPUP)
        self.share_menu.set_accept_focus(False)
        self.share_menu.set_keep_above(True)
        self.share_menu.set_name("jarvis-share-menu")
        self.share_button = Gtk.Button(label="Share screen")
        self.share_button.set_can_focus(False)
        self.share_button.connect("clicked", lambda _: self.start_capture(share_screen=True))
        self.share_menu.add(self.share_button)
        styles = Gtk.CssProvider()
        styles.load_from_data(b"""
            #jarvis-orb { background-color: transparent; background-image: none; box-shadow: none; }
            #jarvis-caption { background-color: #171417; color: #fff1e6; }
            #jarvis-share-menu { background-color: #171417; }
            #jarvis-share-menu button { background: #242024; color: #fff1e6;
                border: 1px solid #a9653d; border-radius: 6px; padding: 8px 16px; }
            #jarvis-share-menu button:hover { background: #543326; }
        """)
        for widget in (window, self.status_window, self.share_menu, self.share_button):
            widget.get_style_context().add_provider(styles, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        display = window.get_display()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        area = monitor.get_workarea()
        window.move(area.x + max(0, area.width - SIZE - 28),
                    area.y + max(0, area.height - SIZE - 32))
        self.animate()
        window.show_all()
        window.get_window().set_cursor(Gdk.Cursor.new_from_name(display, "pointer"))
        GLib.timeout_add(33, self.animate)
        GLib.timeout_add(50, self.refresh)
        GLib.timeout_add(80, self.hover_menu)
        GLib.timeout_add(100, self.wake_tick)
        threading.Thread(target=self.read_status, daemon=True).start()

    def shutdown(self, *_):
        self.stop_wake()
        self.stopped.set()
        self.stop_recording()
        Gtk.main_quit()

    def toggle_wake(self):
        if not wake_ready():
            self.show_status("Run ./run.sh --wake-setup first")
            return
        self.wake_enabled = not self.wake_enabled
        self.wake_retry = 0.0
        if not self.wake_enabled:
            # Disabling standby does not interrupt an already active conversation.
            if not self.wake_capture:
                self.stop_wake()
        print(f"[Wake] {'enabled' if self.wake_enabled else 'disabled'}", file=sys.stderr, flush=True)

    def stop_wake(self):
        process = self.wake_process
        self.wake_discard = True
        if process and process.stdin and not process.stdin.closed:
            process.stdin.close()
            self.wake_stop_at = time.monotonic()

    def read_wake(self, process):
        with process.stdout:
            for line in process.stdout:
                try:
                    self.wake_events.put((process, json.loads(line)))
                except ValueError:
                    continue
        process.wait()
        self.wake_events.put((process, {"kind": "exit"}))

    def wake_tick(self):
        while not self.wake_events.empty():
            process, event = self.wake_events.get()
            if process is not self.wake_process:
                continue
            kind = event.get("kind")
            if kind == "exit":
                self.wake_process = None
                self.wake_stop_at = None
                if process.returncode and not self.wake_discard:
                    self.wake_retry = time.monotonic() + 30
                if process.stdin and not process.stdin.closed:
                    process.stdin.close()
                if self.wake_capture:
                    self.wake_capture = False
                    if not self.stopped.is_set():
                        self.end_conversation()
                continue
            if self.wake_discard:
                continue
            if kind == "ready":
                print("[Wake] Listening for Jarvis (local)", file=sys.stderr, flush=True)
            elif kind == "wake":
                if not self.wake_enabled or self.state not in ("idle", "mic_paused") or self.recorder:
                    self.stop_wake()
                    continue
                self.wake_capture = self.wake_session = True
                self.share_screen = self.followup = False
                self.barge = None
                self.stopped.clear()
                self.share_menu.hide()
                self.capture_id = str(uuid.uuid4())
                self.state = "recording"
                self.publish("capturing", self.capture_id, share_screen=False)
                self.publish("recording", self.capture_id)
                self.show_status("Jarvis heard you · listening")
                print("[Wake] Jarvis detected", file=sys.stderr, flush=True)
            elif kind == "level" and self.wake_capture:
                self.amplitude = event.get("value", 0.0)
            elif kind == "end_session" and self.wake_capture:
                self.wake_capture = False
                self.stop_wake()
                self.publish("end_session", self.capture_id)
            elif kind == "quick_command" and self.wake_capture:
                self.wake_capture = False
                self.state = "answering"
                self.show_status("Checking command…")
                self.publish("quick_command", self.capture_id, command=event["command"], data=event["data"], first=True)
                self.stop_wake()
            elif kind == "result" and self.wake_capture:
                self.wake_capture = False
                self.amplitude = 0.0
                if self.stopped.is_set():
                    continue
                if event.get("data"):
                    self.state = "answering"
                    self.show_status("Preparing your answer…")
                    self.publish("voice", self.capture_id, data=event["data"], wake=True)
                else:
                    self.end_conversation()
            elif kind == "error":
                print(f"[Wake] {event.get('message')}", file=sys.stderr, flush=True)
                self.wake_retry = time.monotonic() + 30
                if self.wake_capture:
                    self.wake_capture = False
                    self.end_conversation()
        if self.wake_process and self.wake_stop_at is not None and time.monotonic() - self.wake_stop_at > 4:
            # A stuck model load should not block manual activation indefinitely.
            try:
                self.wake_process.terminate()
            except ProcessLookupError:
                pass
            self.wake_stop_at = None
        if (self.wake_enabled and not self.wake_process and not self.recorder and
                self.state in ("idle", "mic_paused") and time.monotonic() >= self.wake_retry):
            try:
                self.wake_discard = False
                self.wake_process = subprocess.Popen(
                    [self.voice_python, str(Path(__file__).with_name("wake_word.py"))],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
                threading.Thread(target=self.read_wake, args=(self.wake_process,), daemon=True).start()
            except OSError as exc:
                print(f"[Wake] {exc}", file=sys.stderr, flush=True)
                self.wake_retry = time.monotonic() + 30
        return GLib.SOURCE_CONTINUE

    def wait_for_wake(self, start):
        # No second microphone process until the standby process has exited.
        if self.wake_process is not None:
            return GLib.SOURCE_CONTINUE
        start()
        return GLib.SOURCE_REMOVE

    def hover_menu(self):
        if self.state != "idle" or self.drag or not self.window.get_visible():
            self.share_menu.hide()
            self.hover_deadline = 0.0
            return GLib.SOURCE_CONTINUE
        display = self.window.get_display()
        pointer = display.get_default_seat().get_pointer()
        _, px, py = pointer.get_position()
        x, y = self.window.get_position()
        over_orb = (px - x - SIZE / 2) ** 2 + (py - y - SIZE / 2) ** 2 <= (SIZE / 2) ** 2
        if self.share_menu.get_visible():
            mx, my = self.share_menu.get_position()
            mw, mh = self.share_menu.get_size()
            over_menu = mx - 8 <= px <= mx + mw + 8 and my - 8 <= py <= my + mh + 8
        else:
            over_menu = False
        now = time.monotonic()
        if over_orb or over_menu:
            self.hover_deadline = now + .45
            if not self.share_menu.get_visible():
                self.share_menu.show_all()
            mw, mh = self.share_menu.get_size()
            monitor = display.get_monitor_at_window(self.window.get_window())
            area = monitor.get_workarea()
            # Above the orb near the bottom of the screen, below if near the top.
            mx = max(area.x, min(x + (SIZE - mw) // 2, area.x + area.width - mw))
            my = y - mh - 4 if y - mh - 4 >= area.y else y + SIZE + 4
            self.share_menu.move(mx, my)
        elif now >= self.hover_deadline:
            self.share_menu.hide()
        return GLib.SOURCE_CONTINUE

    def publish(self, kind, id, **data):
        print(json.dumps({"kind": kind, "id": id, **data}), flush=True)

    def read_status(self):
        for line in sys.stdin:
            try:
                reply = json.loads(line)
                if reply["id"] == self.capture_id:
                    self.events.put((reply["state"], reply["message"], reply))
            except (TypeError, KeyError, ValueError):
                continue
        GLib.idle_add(self.window.destroy)

    def show_status(self, text):
        self.label.set_text(("Screen shared · " if self.share_screen and self.state not in ("sent", "error") else "") + text)
        self.status_window.show_all()
        x, y = self.window.get_position()
        width, _height = self.status_window.get_size()
        self.status_window.move(max(0, x - width - 8), y + 12)

    def animate(self):
        target = min(1.0, self.amplitude * 7.0) if self.state == "recording" else 0.0
        self.level += (target - self.level) * (0.27 if target > self.level else 0.18)
        image = self.orb.render(time.monotonic() - self.started, self.level, self.state)
        pixbuf = GdkPixbuf.Pixbuf.new_from_bytes(
            GLib.Bytes.new(image.tobytes()), GdkPixbuf.Colorspace.RGB, True,
            8, image.width, image.height, image.width * 4,
        )
        self.image.set_from_pixbuf(pixbuf)
        return GLib.SOURCE_CONTINUE

    def record_question(self, capture_id, *, source=None, playback=None, reference=None, done=None, accepted=None):
        worker = Path(__file__).with_name("screen_voice.py")
        command = [self.voice_python, str(worker)]
        command.extend(("--idle-timeout", str(CONVERSATION_IDLE_SECONDS)))
        if source:
            command.extend(("--source", source, "--reference", reference))
        with subprocess.Popen(
            command, stdin=subprocess.PIPE if source else subprocess.DEVNULL,
            stdout=subprocess.PIPE, text=True, encoding="utf-8",
        ) as process:
            self.recorder = process
            try:
                if self.stopped.is_set():
                    process.terminate()
                    return None
                listening = not source
                for line in process.stdout:
                    event = json.loads(line)
                    if not listening and done.is_set() and event["kind"] in {"recording", "level"}:
                        process.stdin.write("I" if accepted.is_set() else "E")
                        process.stdin.flush()
                        listening = True
                        self.events.put(("recording", "Listening · click to end"))
                    if event["kind"] == "recording":
                        if source:
                            self.publish("barge_ready", capture_id, playback=playback)
                        else:
                            self.publish("recording", capture_id)
                            self.events.put(("recording", "Listening · click to end" if self.followup else "Recording · click to send"))
                    elif event["kind"] == "barge_candidate" and not listening:
                        self.publish("barge_candidate", capture_id, playback=playback, data=event["data"])
                    elif event["kind"] == "stop_playback" and not listening:
                        self.publish("stop_playback", capture_id, playback=playback)
                    elif event["kind"] == "quick_candidate" and not listening:
                        self.publish("quick_candidate", capture_id, command=event["command"],
                                     playback=playback, data=event["data"])
                    elif event["kind"] == "end_session":
                        if event["during_playback"]:
                            self.publish("end_session", capture_id, playback=playback)
                        else:
                            self.publish("end_session", capture_id)
                            return COMMAND_PENDING
                    elif event["kind"] == "quick_command":
                        self.events.put(("answering", "Checking command…"))
                        self.publish("quick_command", capture_id, command=event["command"],
                                     data=event["data"], first=not self.followup)
                        return COMMAND_PENDING
                    elif event["kind"] == "level":
                        self.amplitude = event["value"]
                    elif event["kind"] == "result":
                        return event["data"]
                    elif event["kind"] == "error":
                        raise RuntimeError(event["message"])
                raise RuntimeError("The microphone worker stopped unexpectedly.")
            finally:
                self.recorder = None
                self.amplitude = 0.0

    def press(self, _widget, event):
        if event.button == 3:
            self.menu(event)
            return True
        if event.button != 1 or (event.x - SIZE / 2) ** 2 + (event.y - SIZE / 2) ** 2 > (SIZE / 2) ** 2:
            return False
        x, y = self.window.get_position()
        self.drag = (event.x_root - x, event.y_root - y)
        self.dragged = False
        return True

    def move(self, _widget, event):
        if self.drag and self.state == "idle":
            x, y = event.x_root - self.drag[0], event.y_root - self.drag[1]
            old_x, old_y = self.window.get_position()
            if abs(x - old_x) + abs(y - old_y) > 4 or self.dragged:
                self.dragged = True
                self.window.move(round(x), round(y))
        return True

    def release(self, _widget, event):
        if event.button != 1 or not self.drag:
            return False
        self.drag = None
        if self.dragged:
            return True
        if self.state == "mic_paused":
            self.state = "waiting"
            self.show_status("Opening microphone…")
            self.stop_wake()
            def resume():
                if not self.stopped.is_set():
                    threading.Thread(target=self.listen_again, args=(self.capture_id,),
                                     kwargs={"first": not self.followup}, daemon=True).start()
            GLib.timeout_add(50, self.wait_for_wake, resume)
        elif self.state in ("answering", "speaking", "waiting") or (self.followup and self.state == "recording"):
            self.end_conversation()
        elif self.state == "recording":
            self.stop_recording()
        else:
            self.start_capture()
        return True

    def end_conversation(self):
        if self.capture_id:
            self.stopped.set()
            if self.wake_capture:
                self.wake_capture = False
                self.stop_wake()
            self.publish("cancel", self.capture_id)
            self.stop_recording()

    def stop_recording(self):
        if self.wake_capture and self.wake_process:
            try:
                self.wake_process.send_signal(signal.SIGINT)
            except ProcessLookupError:
                pass
        if self.recorder:
            try:
                self.recorder.send_signal(signal.SIGINT)
            except ProcessLookupError:
                pass

    def start_capture(self, *, share_screen=False, choose_display=False):
        if self.state not in ("idle", "sent", "error"):
            return
        self.stop_wake()
        self.wake_session = False
        self.share_screen = share_screen or choose_display
        self.state = "capturing" if self.share_screen else "waiting"
        self.followup = False
        self.barge = None
        self.stopped.clear()
        self.share_menu.hide()
        self.show_status("Capturing current screen…" if self.share_screen else "Opening microphone…")

        id = str(uuid.uuid4())
        self.capture_id = id
        self.publish("capturing", id, share_screen=self.share_screen)

        def start():
            if id == self.capture_id and not self.stopped.is_set():
                threading.Thread(target=self.capture, args=(id,), kwargs={"choose_display": choose_display}, daemon=True).start()
            return GLib.SOURCE_REMOVE

        GLib.timeout_add(50, self.wait_for_wake, start)

    def menu(self, event):
        menu = Gtk.Menu()
        actions = (
            ("Open JARVIS", lambda: subprocess.Popen(["xdg-open", self.url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)),
            ("End conversation", self.end_conversation),
            ("Disable wake word" if self.wake_enabled else "Enable wake word", self.toggle_wake),
            ("Share screen", lambda: self.start_capture(share_screen=True)),
            ("Choose display again", lambda: self.start_capture(share_screen=True, choose_display=True)),
            ("Hide widget until restart", self.window.destroy),
        )
        for label, action in actions:
            item = Gtk.MenuItem(label=label)
            item.connect("activate", lambda _item, callback=action: callback())
            menu.append(item)
        menu.attach_to_widget(self.window, None)
        menu.show_all()
        menu.popup_at_pointer(event)

    def capture(self, id, *, choose_display=False):
        captured = False
        try:
            if self.share_screen:
                image = take_screenshot(choose_display=choose_display)
                if self.stopped.is_set():
                    return
                self.publish("image", id, data=base64.b64encode(image).decode("ascii"))
                captured = True
            audio = self.record_question(id)
            if self.stopped.is_set() or audio is COMMAND_PENDING:
                return
            if audio:
                self.events.put(("answering", "Preparing your answer…"))
                self.publish("voice", id, data=audio)
            elif captured:
                self.publish("manual", id)
                self.events.put(("error", "No speech heard · screen attached"))
            else:
                self.events.put(("mic_paused", "No speech heard · click to retry"))
        except Exception as exc:
            if captured or not self.share_screen:
                print(f"JARVIS microphone paused: {exc}", file=sys.stderr, flush=True)
                self.events.put(("mic_paused", "Microphone unavailable · click to retry"))
            else:
                self.publish("error", id, error=str(exc))
                self.events.put(("error", str(exc)))

    def listen_again(self, id, source=None, playback=None, reference=None, done=None, accepted=None, *, first=False):
        try:
            if self.stopped.is_set():
                return
            if source:
                try:
                    audio = self.record_question(id, source=source, playback=playback, reference=reference,
                                                 done=done, accepted=accepted)
                except (OSError, RuntimeError) as exc:
                    print(f"JARVIS interruption listener failed: {exc}", file=sys.stderr, flush=True)
                    # Wait for playback to end before opening the regular microphone.
                    self.publish("barge_ready", id, playback=playback)
                    self.events.put(("barge_unavailable", "Speaking · click to stop"))
                    while not self.stopped.is_set() and not done.wait(timeout=0.1):
                        pass
                    if self.stopped.is_set():
                        return
                    audio = self.record_question(id)
            else:
                audio = self.record_question(id)
            if self.stopped.is_set() or audio is COMMAND_PENDING:
                return
            if audio:
                self.events.put(("answering", "Preparing your answer…"))
                self.publish("voice" if first else "followup_voice", id, data=audio, playback=playback)
            else:
                self.events.put(("wake_idle", "Conversation ended after inactivity", {"id": id}))
        except Exception as exc:
            if not self.stopped.is_set():
                print(f"JARVIS microphone paused: {exc}", file=sys.stderr, flush=True)
                self.events.put(("mic_paused", "Microphone unavailable · click to retry"))

    def refresh_screen(self, id, request):
        try:
            if id != self.capture_id or self.stopped.is_set():
                raise RuntimeError("The conversation has ended.")
            image = take_screenshot()
            self.publish("screen_refreshed", id, request=request, data=base64.b64encode(image).decode("ascii"))
        except Exception as exc:
            self.publish("screen_refreshed", id, request=request, error=str(exc))

    def start_screen_refresh(self, id, request):
        if id != self.capture_id or self.stopped.is_set():
            return
        # The server requests this frame only after explicit speech intent
        # or a refresh cue in an opted-in shared session.
        self.share_menu.hide()
        self.state = "answering"
        self.window.show_all()
        self.show_status("Capturing current screen…")

        threading.Thread(target=self.refresh_screen, args=(id, request), daemon=True).start()

    def refresh(self):
        while not self.events.empty():
            state, message, *metadata = self.events.get()
            data = metadata[0] if metadata else {}
            if data and data["id"] != self.capture_id:
                continue
            if self.stopped.is_set() and state not in ("sent", "standby", "error"):
                continue
            if state == "quick_action":
                self.stopped.set()
                self.stop_recording()
                self.state = "answering"
                self.show_status(message)
                continue
            if state in ("standby", "wake_idle"):
                if state == "wake_idle":
                    self.end_conversation()
                else:
                    self.stopped.set()
                    self.stop_recording()
                # Return to standby immediately and ignore stale session events.
                self.capture_id = None
                self.wake_session = False
                self.share_screen = False
                self.followup = False
                self.barge = None
                self.state = "idle"
                notice = data.get("notice")
                if notice:
                    self.show_status(notice)
                    def hide_notice():
                        if self.state == "idle" and not self.capture_id:
                            self.status_window.hide()
                        return GLib.SOURCE_REMOVE
                    GLib.timeout_add(3600, hide_notice)
                else:
                    self.status_window.hide()
                continue
            if state == "refresh_screen":
                self.start_screen_refresh(data["id"], data["request"])
                continue
            if state == "barge_unavailable":
                if self.state == "speaking":
                    self.show_status(message)
                continue
            if state == "music":
                self.followup = True
                state = "mic_paused"
                paused_id = self.capture_id
                def end_music_pause():
                    if self.capture_id == paused_id and self.state == "mic_paused" and not self.stopped.is_set():
                        self.events.put(("wake_idle", "Conversation ended after inactivity", {"id": paused_id}))
                    return GLib.SOURCE_REMOVE
                GLib.timeout_add_seconds(CONVERSATION_IDLE_SECONDS, end_music_pause)
            if state == "speaking" and data.get("source"):
                self.followup = True
                done, accepted = threading.Event(), threading.Event()
                self.barge = (data["playback"], done, accepted)
                threading.Thread(
                    target=self.listen_again,
                    args=(self.capture_id, data["source"], data["playback"], data["reference"], done, accepted),
                    daemon=True,
                ).start()
            if state == "barge_accepted":
                if self.barge and self.barge[0] == data.get("playback"):
                    self.barge[2].set()
                    self.barge[1].set()
                continue
            if state == "followup":
                if not self.capture_id:
                    continue
                first = data.get("first", False)
                self.followup = not first
                self.state = "waiting"
                self.window.show_all()
                self.show_status(message)
                if self.barge and self.barge[0] == data.get("playback"):
                    self.barge[1].set()
                else:
                    threading.Thread(target=self.listen_again, args=(self.capture_id,),
                                     kwargs={"first": first}, daemon=True).start()
                continue
            self.state = state
            self.window.show_all()
            self.show_status(message)
            if state == "recording" and not self.followup:
                self.window.get_display().beep()
            elif state in ("sent", "error"):
                self.stopped.set()
                self.stop_recording()
                GLib.timeout_add(3200, self.reset)
        return GLib.SOURCE_CONTINUE

    def reset(self):
        if self.state in ("sent", "error"):
            self.status_window.hide()
            self.share_screen = False
            self.state = "idle"
        return GLib.SOURCE_REMOVE


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("voice_python")
    args = parser.parse_args()
    if not Gtk.init_check()[0]:
        sys.exit("JARVIS screen widget needs a graphical desktop display.")
    window = Gtk.Window(type=Gtk.WindowType.POPUP)
    Widget(window, args.url, args.voice_python)
    Gtk.main()
