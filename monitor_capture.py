"""Capture one frame from a monitor approved through the ScreenCast portal."""
import io
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from gi.repository import Gio, GLib
from PIL import Image

PORTAL = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
SCREENCAST = "org.freedesktop.portal.ScreenCast"
REQUEST = "org.freedesktop.portal.Request"
SESSION = "org.freedesktop.portal.Session"
TOKEN_PATH = Path(__file__).resolve().parent / "data" / "screen-restore-token"


def portal_request(bus, context, method, signature, args=(), options=None):
    token = "jarvis_" + uuid.uuid4().hex
    sender = bus.get_unique_name().lstrip(":").replace(".", "_")
    handle = f"{PORTAL_PATH}/request/{sender}/{token}"
    loop = GLib.MainLoop.new(context, False)
    result = None

    def response(_bus, _sender, path, _interface, _signal, parameters):
        nonlocal result
        if path == handle:
            result = parameters.unpack()
            loop.quit()

    subscription = bus.signal_subscribe(PORTAL, REQUEST, "Response", None, None,
                                        Gio.DBusSignalFlags.NONE, response)
    timer = GLib.timeout_source_new_seconds(60)

    def timeout(*_args):
        loop.quit()
        return GLib.SOURCE_REMOVE

    timer.set_callback(timeout)
    timer.attach(context)
    try:
        options = {**(options or {}), "handle_token": GLib.Variant("s", token)}
        handle, = bus.call_sync(
            PORTAL, PORTAL_PATH, SCREENCAST, method, GLib.Variant(signature, (*args, options)),
            GLib.VariantType.new("(o)"), Gio.DBusCallFlags.NONE, 5000, None,
        ).unpack()
        if result is None:
            loop.run()
        if result is None:
            close_portal(bus, handle, REQUEST)
            raise RuntimeError("Screen sharing timed out.")
        code, values = result
        if code == 1:
            raise RuntimeError("Screen sharing canceled.")
        if code != 0:
            raise RuntimeError("GNOME couldn't share the display. Check its screen-sharing prompt.")
        return values
    finally:
        timer.destroy()
        bus.signal_unsubscribe(subscription)


def close_portal(bus, handle, interface):
    try:
        bus.call_sync(PORTAL, handle, interface, "Close", None, None,
                      Gio.DBusCallFlags.NONE, 1000, None)
    except GLib.Error:
        pass


def read_token():
    try:
        token = TOKEN_PATH.read_text(encoding="ascii").strip()
        return str(uuid.UUID(token))
    except (OSError, ValueError):
        return None


def remember_token(token):
    if not token:
        TOKEN_PATH.unlink(missing_ok=True)
        return
    TOKEN_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=TOKEN_PATH.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(token + "\n")
            output.flush()
            temporary.replace(TOKEN_PATH)
        finally:
            temporary.unlink(missing_ok=True)


def capture_frame(command, fd, node, metadata):
    serial = metadata.get("pipewire-serial")
    target = f"target-object={int(serial)}" if serial is not None else f"path={int(node)}"
    try:
        process = subprocess.run(
            [command, "-q", "pipewiresrc", f"fd={fd}", target, "num-buffers=1",
             "!", "video/x-raw", "!", "videoconvert", "!", "jpegenc", "quality=92",
             "!", "fdsink", "fd=1", "sync=false"],
            pass_fds=(fd,), capture_output=True, timeout=10,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("The display didn't send a frame. Try choosing it again.") from None
    if process.returncode or not process.stdout.startswith(b"\xff\xd8"):
        detail = process.stderr.decode(errors="replace").strip()[:300]
        raise RuntimeError(f"Couldn't read a frame from the shared display. {detail}".strip())
    with Image.open(io.BytesIO(process.stdout)) as image:
        if image.width <= 1920 and image.height <= 1440:
            return process.stdout
        image.thumbnail((1920, 1440), Image.Resampling.LANCZOS)
        output = io.BytesIO()
        image.convert("RGB").save(output, "JPEG", quality=90)
        return output.getvalue()


def take_screenshot(*, choose_display=False):
    command = shutil.which("gst-launch-1.0")
    if not command:
        raise RuntimeError("Screen capture needs GStreamer with its PipeWire plugin.")
    context = GLib.MainContext.new()
    context.push_thread_default()
    session = None
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        session = portal_request(bus, context, "CreateSession", "(a{sv})", options={
            "session_handle_token": GLib.Variant("s", "jarvis_" + uuid.uuid4().hex),
        })["session_handle"]
        options = {
            "types": GLib.Variant("u", 1),  # Entire monitor only
            "multiple": GLib.Variant("b", False),
            "persist_mode": GLib.Variant("u", 2),
        }
        if token := (None if choose_display else read_token()):
            options["restore_token"] = GLib.Variant("s", token)
        portal_request(bus, context, "SelectSources", "(oa{sv})", (session,), options)
        result = portal_request(bus, context, "Start", "(osa{sv})", (session, ""))
        remember_token(result.get("restore_token"))
        streams = result.get("streams", [])
        if not streams:
            raise RuntimeError("Choose a display in GNOME’s screen-sharing dialog.")
        node, metadata = streams[0]
        reply, fds = bus.call_with_unix_fd_list_sync(
            PORTAL, PORTAL_PATH, SCREENCAST, "OpenPipeWireRemote",
            GLib.Variant("(oa{sv})", (session, {})), GLib.VariantType.new("(h)"),
            Gio.DBusCallFlags.NONE, 5000, None, None,
        )
        fd = fds.get(reply.unpack()[0])
        try:
            return capture_frame(command, fd, node, metadata)
        finally:
            os.close(fd)
    finally:
        if session:
            close_portal(bus, session, SESSION)
        context.pop_thread_default()
