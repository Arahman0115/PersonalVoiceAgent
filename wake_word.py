"""Local, streaming wake word and first voice turn. Idle audio is never saved."""
import base64
import json
import os
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

MODEL_NAME = 'sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01'
MODEL = Path(__file__).resolve().parent / 'models' / MODEL_NAME
MODEL_FILES = {
    'tokens': 'tokens.txt',
    'encoder': 'encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx',
    'decoder': 'decoder-epoch-12-avg-2-chunk-16-left-64.onnx',
    'joiner': 'joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx',
    'keywords_file': 'jarvis-keywords.txt',
}
WAKE_GAIN = 12.0
IDLE_WAKE_GAIN = 24.0
WAKE_THRESHOLD = 0.12
FIRST_TURN_VAD_GAIN = 6.0
COMMAND_KEYWORDS = (
    '▁JA R VI S ▁EN D @end_session\n'
    '▁JA R VI S ▁ TER M IN ATE @terminate\n'
    '▁JA R VI S ▁PA U SE ▁THE ▁VI DE O @pause_video\n'
    '▁JA R VI S ▁F U LL ▁S C RE EN @fullscreen\n'
    '▁JA R VI S ▁F U LL S C RE EN @fullscreen\n'
    '▁JA R VI S ▁EX IT ▁F U LL ▁S C RE EN @exit_fullscreen\n'
    '▁JA R VI S ▁EX IT ▁F U LL S C RE EN @exit_fullscreen\n'
)
BARGE_KEYWORDS = (
    '▁JA R VI S ▁ST O P @stop_playback\n'
    '▁JA R VI S ▁WA IT @stop_playback\n'
)


class CommandSpotter:
    def __init__(self, model, *, barge_in=False):
        import sherpa_onnx

        files = {k: str(model / v) for k, v in MODEL_FILES.items() if k != 'keywords_file'}
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8') as keywords:
            keywords.write(COMMAND_KEYWORDS)
            if barge_in:
                keywords.write(BARGE_KEYWORDS)
            keywords.flush()
            self.spotter = sherpa_onnx.KeywordSpotter(
                **files, keywords_file=keywords.name, num_threads=1, provider='cpu',
                keywords_threshold=0.35, max_active_paths=16, num_trailing_blanks=1,
            )
        self.stream = self.spotter.create_stream()
        self.gain = IDLE_WAKE_GAIN if barge_in else WAKE_GAIN

    def __call__(self, samples, rate):
        self.stream.accept_waveform(rate, wake_samples(samples, max_gain=self.gain))
        while self.spotter.is_ready(self.stream):
            self.spotter.decode_stream(self.stream)
            if command := self.spotter.get_result(self.stream):
                self.spotter.reset_stream(self.stream)
                return command
        return None


def command_spotter(model=MODEL, *, barge_in=False):
    if ready(model):
        return CommandSpotter(model, barge_in=barge_in)
    return None


def wake_samples(samples, *, max_gain=WAKE_GAIN):
    import numpy as np

    # Give the keyword spotter more input level for quiet speech without clipping.
    # Pass the original audio to the conversation recorder and its VAD.
    peak = float(np.max(np.abs(samples)))
    gain = min(max_gain, 0.95 / max(peak, 1e-6))
    return samples * gain


def ready(model=MODEL):
    return all((model / name).is_file() for name in MODEL_FILES.values())


def make_keywords(model=MODEL):
    import sentencepiece as spm
    sp = spm.SentencePieceProcessor(model_file=str(model / 'bpe.model'))
    pieces = sp.encode('JARVIS', out_type=str)
    valid = {line.rsplit(maxsplit=1)[0] for line in (model / 'tokens.txt').read_text().splitlines() if line.strip()}
    if not pieces or sp.unk_id() in sp.encode('JARVIS', out_type=int) or not set(pieces) <= valid:
        raise RuntimeError(f'Cannot tokenize JARVIS: {pieces}')
    (model / MODEL_FILES['keywords_file']).write_text(' '.join(pieces) + ' @JARVIS\n')
    print('Wake word tokens:', ' '.join(pieces))


def listen(stop, report, *, model=MODEL):
    import numpy as np
    import sherpa_onnx
    from screen_voice import VoiceDetector, VoiceTurn, FRAME_BYTES, SAMPLE_RATE, pcm_wav

    if not ready(model):
        raise RuntimeError('Wake word model missing; run ./run.sh --wake-setup')
    threshold = float(os.environ.get('JARVIS_WAKE_THRESHOLD', str(WAKE_THRESHOLD)))
    if not 0 < threshold <= 1:
        raise ValueError('JARVIS_WAKE_THRESHOLD must be between 0 and 1')
    spotter = sherpa_onnx.KeywordSpotter(**{k: str(model / v) for k, v in MODEL_FILES.items()},
                                       num_threads=1, provider='cpu', keywords_threshold=threshold,
                                       max_active_paths=12, num_trailing_blanks=0)
    stream = spotter.create_stream()
    detect_command = command_spotter(model)
    # Prepare VAD before listening so model loading cannot clip the first command.
    vad = VoiceDetector(threshold=0.55, min_rms=0.008)
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('Install ffmpeg to use wake word detection.')
    command = [ffmpeg, '-nostdin', '-v', 'error', '-f', 'pulse', '-fragment_size', str(FRAME_BYTES),
               '-sample_rate', str(SAMPLE_RATE), '-channels', '1', '-i', 'default', '-ac', '1',
               '-ar', str(SAMPLE_RATE), '-f', 's16le', '-flush_packets', '1', 'pipe:1']
    # At most ~2.5 seconds of idle PCM; never written to disk or sent to ASR until a wake hit.
    preroll = deque(maxlen=80)
    pending = bytearray()
    turn = None
    abandoned = False
    last_input = time.monotonic()
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ, 'mic')
            selector.register(sys.stdin, selectors.EVENT_READ, 'parent')
            report('ready')
            complete = False
            while not stop.is_set() and not complete:
                events = selector.select(.1)
                if any(key.data == 'parent' for key, _ in events):
                    # Parent closes pipe on manual activation, disable, or exit.
                    abandoned = True
                    break
                for key, _ in events:
                    chunk = os.read(process.stdout.fileno(), 8192)
                    if not chunk:
                        raise RuntimeError('Wake microphone stopped responding.')
                    last_input = time.monotonic()
                    pending.extend(chunk)
                if time.monotonic() - last_input > 5:
                    raise RuntimeError('Wake microphone timed out.')
                while len(pending) >= FRAME_BYTES and not stop.is_set():
                    block = bytes(pending[:FRAME_BYTES]); del pending[:FRAME_BYTES]
                    samples = np.frombuffer(block, dtype='<i2').astype(np.float32) / 32768
                    if detect_command and (command := detect_command(samples, SAMPLE_RATE)):
                        if turn is not None:
                            if command == 'end_session':
                                report('end_session')
                            else:
                                snippet = turn.audio[-2 * SAMPLE_RATE * 2:] + block
                                report('quick_command', command=command,
                                       data=base64.b64encode(pcm_wav(snippet)).decode('ascii'))
                            abandoned = complete = True
                            break
                        preroll.clear()
                        spotter.reset_stream(stream)
                        continue
                    if turn is None:
                        preroll.append(block)
                        stream.accept_waveform(SAMPLE_RATE, wake_samples(samples, max_gain=IDLE_WAKE_GAIN))
                        while spotter.is_ready(stream):
                            spotter.decode_stream(stream)
                            if spotter.get_result(stream):
                                turn = VoiceTurn(None)
                                turn.audio.extend(b''.join(preroll))
                                turn.heard_speech = True
                                turn.recorded = turn.last_voiced = len(turn.audio) // 2
                                report('wake')
                                # Prime speech detection from the end of the wake word.
                                for frame in list(preroll)[-16:]:
                                    samples = np.frombuffer(frame, dtype='<i2').astype(np.float32) / 32768
                                    vad(wake_samples(samples, max_gain=FIRST_TURN_VAD_GAIN))
                                break
                    else:
                        voiced = vad(wake_samples(samples, max_gain=FIRST_TURN_VAD_GAIN))
                        complete = turn.add(block, voiced, report)
                        report('level', value=float(np.sqrt(np.mean(samples * samples))) if voiced else 0.0)
                        if complete:
                            break
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill(); process.wait()
        process.stdout.close()
    if turn is not None and not abandoned:
        # Keep the entire wake utterance, including quiet words the endpoint detector missed.
        samples = np.frombuffer(turn.audio, dtype='<i2').astype(np.float32) / 32768
        peak = float(np.max(np.abs(samples)))
        gain = max(1.0, min(IDLE_WAKE_GAIN, 0.2 / max(peak, 1e-6)))
        pcm = (samples * (32768 * gain)).astype('<i2').tobytes()
        report('result', data=base64.b64encode(pcm_wav(pcm)).decode('ascii'))


def main():
    if sys.argv[1:] == ['--make-keywords']:
        make_keywords()
        return
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    def report(kind, **values):
        print(json.dumps({'kind': kind, **values}), flush=True)
    try:
        listen(stop, report)
    except Exception as exc:
        report('error', message=str(exc))
        raise SystemExit(1)


if __name__ == '__main__':
    main()
