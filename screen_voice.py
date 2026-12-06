"""Capture one native voice turn using the OpenWhispr Silero speech detector."""
import argparse
import base64
import contextlib
import io
import json
import os
import selectors
import shutil
import signal
import subprocess
import sys
import threading
import time
import wave
from collections import deque
from pathlib import Path

import numpy as np

from echo_guard import EchoGuard

SAMPLE_RATE = 16000
SAMPLES = 512
FRAME_BYTES = SAMPLES * 2
QUIET_SAMPLES = 2 * SAMPLE_RATE
MAX_UTTERANCE_SAMPLES = 40 * SAMPLE_RATE
ECHO_TAIL_FRAMES = 12
CANDIDATE_INTERVAL = 14  # 448 ms
CANDIDATE_BYTES = 42 * FRAME_BYTES
PREROLL_BYTES = 64 * FRAME_BYTES
IDLE_PREROLL_BYTES = 16 * FRAME_BYTES
ONSET_FRAMES = 8
ONSET_REQUIRED = 5
BARGE_REQUIRED = 6
VAD_MODEL = Path(os.environ.get(
    "JARVIS_VAD_MODEL", "/opt/OpenWhispr/resources/bin/diarization-models/silero_vad.onnx",
))


def vad_setting(name, default, minimum, maximum):
    value = float(os.environ.get(name, default))
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


class VoiceDetector:
    def __init__(self, model=VAD_MODEL, *, threshold=None, min_rms=None):
        import onnxruntime as ort
        self.threshold = threshold if threshold is not None else vad_setting("JARVIS_VAD_THRESHOLD", "0.80", 0.01, 1.0)
        self.min_rms = min_rms if min_rms is not None else vad_setting("JARVIS_VAD_MIN_RMS", "0.01", 0.0, 1.0)
        self.debug = os.environ.get("JARVIS_VAD_DEBUG") == "1"
        self.debug_at = time.monotonic()
        self.peak_probability = self.peak_rms = 0.0
        self.frames = self.accepted = 0
        if self.debug:
            print(f"[VAD] threshold={self.threshold:.2f} min_rms={self.min_rms:.4f}", file=sys.stderr, flush=True)
        if not model.is_file():
            raise RuntimeError("OpenWhispr’s Silero speech detector is missing.")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
        self.hidden = np.zeros((2, 1, 64), dtype=np.float32)
        self.cell = self.hidden.copy()

    def __call__(self, samples):
        probability, self.hidden, self.cell = self.session.run(None, {
            "x": samples.reshape(1, SAMPLES),
            "h": self.hidden,
            "c": self.cell,
        })
        confidence = float(probability.item())
        rms = float(np.sqrt(np.mean(samples * samples)))
        voiced = confidence >= self.threshold and rms >= self.min_rms
        if self.debug:
            self.peak_probability = max(self.peak_probability, confidence)
            self.peak_rms = max(self.peak_rms, rms)
            self.frames += 1
            self.accepted += int(voiced)
            now = time.monotonic()
            if now - self.debug_at >= 2:
                print(f"[VAD] peak_confidence={self.peak_probability:.3f} peak_rms={self.peak_rms:.4f} accepted={self.accepted}/{self.frames}", file=sys.stderr, flush=True)
                self.debug_at = now
                self.peak_probability = self.peak_rms = 0.0
                self.frames = self.accepted = 0
        return voiced


class VoiceTurn:
    def __init__(self, guard):
        self.guard = guard
        self.playback = guard is not None
        self.audio = bytearray()
        self.heard_speech = False
        self.onset = deque(maxlen=ONSET_FRAMES)
        self.recorded = self.last_voiced = 0
        self.candidate_frames = 0
        self.candidate_speech = deque(maxlen=CANDIDATE_INTERVAL * 2)

    def add(self, block, voiced, report, *, check_barge=False):
        self.audio.extend(block)
        if self.playback:
            del self.audio[:-PREROLL_BYTES]
            self.candidate_frames += 1
            self.candidate_speech.append(voiced)
            if self.candidate_frames >= CANDIDATE_INTERVAL:
                if check_barge and sum(self.candidate_speech) >= BARGE_REQUIRED:
                    candidate = self.guard.voice_candidate(self.audio[-CANDIDATE_BYTES:], SAMPLE_RATE)
                    if candidate is not None:
                        report("barge_candidate", data=base64.b64encode(pcm_wav(candidate)).decode("ascii"))
                self.candidate_frames = 0
            return False

        if not self.heard_speech:
            del self.audio[:-IDLE_PREROLL_BYTES]
            self.onset.append(voiced)
            if sum(self.onset) >= ONSET_REQUIRED:
                self.heard_speech = True
                self.recorded = self.last_voiced = len(self.audio) // 2
            return False

        self.recorded += SAMPLES
        if voiced:
            self.last_voiced = self.recorded
        return (
            self.recorded - self.last_voiced >= QUIET_SAMPLES or
            self.recorded >= MAX_UTTERANCE_SAMPLES
        )

    def playback_ended(self):
        if self.playback:
            self.playback = False
            self.audio.clear()
            self.onset.clear()

    def confirm_barge(self):
        self.playback = False
        self.heard_speech = True
        self.recorded = self.last_voiced = len(self.audio) // 2

    def wav(self):
        if not self.heard_speech:
            return None
        # Keep a short tail and omit the silence used to detect the end of speech.
        end = min(self.recorded, self.last_voiced + SAMPLE_RATE // 5) * 2
        return pcm_wav(self.audio[:end])


def pcm_wav(audio):
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        wav.writeframes(audio)
    return output.getvalue()


def record(stop, report, *, source="default", playback_done=None, barge_accepted=None, guard=None, idle_timeout=None):
    from wake_word import command_spotter, wake_samples

    recorder = shutil.which("ffmpeg")
    if not recorder:
        raise RuntimeError("Install ffmpeg to record from the desktop microphone.")
    detector = VoiceDetector()
    barge_detector = VoiceDetector(threshold=0.55, min_rms=0.008) if guard is not None else None
    detect_command = command_spotter(barge_in=guard is not None)
    command = [
        recorder, "-nostdin", "-v", "error", "-f", "pulse", "-fragment_size", str(FRAME_BYTES),
        "-sample_rate", str(SAMPLE_RATE), "-channels", "1",
        "-i", source, "-ac", "1", "-ar", str(SAMPLE_RATE),
        "-f", "s16le", "-flush_packets", "1", "pipe:1",
    ]
    turn = VoiceTurn(guard)
    tail = ECHO_TAIL_FRAMES
    buffer = bytearray()
    last_input = time.monotonic()
    began = complete = False
    idle_started = None
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while not stop.is_set() and not complete:
                    if not selector.select(0.10):
                        if time.monotonic() - last_input > 5:
                            raise RuntimeError("The microphone stopped responding." if began else
                                               "The microphone did not start.")
                        continue
                    chunk = os.read(process.stdout.fileno(), 8192)
                    if not chunk:
                        if not began:
                            raise RuntimeError("Could not open the microphone.")
                        raise RuntimeError("The microphone stopped responding.")
                    last_input = time.monotonic()
                    if not began:
                        began = True
                        report("recording")
                    buffer.extend(chunk)
                    while len(buffer) >= FRAME_BYTES:
                        was_playing = turn.playback
                        if was_playing and barge_accepted.is_set():
                            turn.confirm_barge()
                        elif was_playing and playback_done.is_set():
                            tail -= 1
                            if tail == 0:
                                turn.playback_ended()
                        block = bytes(buffer[:FRAME_BYTES])
                        del buffer[:FRAME_BYTES]
                        samples = np.frombuffer(block, dtype="<i2").astype(np.float32) / 32768
                        command = detect_command(samples, SAMPLE_RATE) if detect_command else None
                        if command in ("stop_playback", "end_session"):
                            if turn.playback:
                                snippet = turn.audio[-(CANDIDATE_BYTES - FRAME_BYTES):] + block
                                if not guard.is_echo(snippet, SAMPLE_RATE):
                                    if command == "end_session":
                                        report("end_session", during_playback=True)
                                    elif not playback_done.is_set():
                                        report("stop_playback")
                            elif command == "end_session":
                                report("end_session", during_playback=False)
                                return None
                        elif command:
                            snippet = turn.audio[-2 * SAMPLE_RATE * 2:] + block
                            if not turn.playback or not guard.is_echo(snippet, SAMPLE_RATE):
                                during_playback = turn.playback and not playback_done.is_set()
                                report("quick_candidate" if during_playback else "quick_command", command=command,
                                       data=base64.b64encode(pcm_wav(snippet)).decode("ascii"))
                                if not during_playback:
                                    return None
                        level = float(np.sqrt(np.mean(samples * samples)))
                        voiced = (barge_detector(wake_samples(samples)) if turn.playback else detector(samples))
                        if not turn.playback and not turn.heard_speech:
                            if idle_started is None:
                                idle_started = time.monotonic()
                            elif idle_timeout and not voiced and time.monotonic() - idle_started >= idle_timeout:
                                complete = True
                                break
                        complete = turn.add(block, voiced, report,
                                            check_barge=turn.playback and not playback_done.is_set())
                        report("level", value=level if voiced else 0.0)
                        if complete:
                            break
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
    return turn.wav()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=os.environ.get("JARVIS_MIC_SOURCE", "default"))
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--idle-timeout", type=float)
    args = parser.parse_args()
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())

    def report(kind, **data):
        print(json.dumps({"kind": kind, **data}), flush=True)

    playback_done = threading.Event() if args.reference else None
    barge_accepted = threading.Event() if args.reference else None
    if playback_done is not None:
        def wait_for_playback():
            code = os.read(sys.stdin.fileno(), 1)
            if code == b"I":
                barge_accepted.set()
            elif code == b"E":
                playback_done.set()
            else:
                stop.set()

        threading.Thread(target=wait_for_playback, daemon=True).start()
    try:
        with contextlib.ExitStack() as stack:
            guard = EchoGuard(stack.enter_context(args.reference.open("rb"))) if args.reference else None
            audio = record(stop, report, source=args.source, playback_done=playback_done,
                           barge_accepted=barge_accepted, guard=guard, idle_timeout=args.idle_timeout)
        report("result", data=base64.b64encode(audio).decode("ascii") if audio else None)
    except Exception as exc:
        report("error", message=str(exc))


if __name__ == "__main__":
    main()
