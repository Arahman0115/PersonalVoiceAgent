"""Local Whisper decoding for Hindi and Hinglish."""
import base64
import tempfile


BYTE_ESCAPE = 0xE000


def whisper_tokens(source, output):
    # Sherpa-ONNX 1.13.8 can drop UTF-8 bytes split across separate BPE tokens.
    with source.open("rb") as tokens:
        for line in tokens:
            token, index = line.split()
            raw = base64.b64decode(token)
            try:
                raw.decode("utf-8")
            except UnicodeDecodeError:
                escaped = "".join(chr(byte if byte < 128 else BYTE_ESCAPE + byte) for byte in raw)
                token = base64.b64encode(escaped.encode())
            output.write(token + b" " + index + b"\n")


def restore_whisper_text(text):
    raw = b"".join(
        bytes([ord(char) - BYTE_ESCAPE]) if BYTE_ESCAPE + 128 <= ord(char) <= BYTE_ESCAPE + 255 else char.encode()
        for char in text
    )
    return raw.decode("utf-8", errors="ignore").strip()


class HindiWhisper:
    def __init__(self, encoder, decoder, tokens):
        import sherpa_onnx

        with tempfile.NamedTemporaryFile() as vocabulary:
            whisper_tokens(tokens, vocabulary)
            vocabulary.flush()
            self.model = sherpa_onnx.OfflineRecognizer.from_whisper(
                encoder=str(encoder), decoder=str(decoder), tokens=vocabulary.name, language="",
                task="transcribe", num_threads=3, provider="cpu",
            )

    def decode(self, samples, *, language=""):
        import numpy as np

        config = self.model.config
        config.model_config.whisper.language = language
        self.model.recognizer.set_config(config)
        stream = self.model.create_stream()
        if language == "hi":
            # The bundled decoder's token budget depends on audio duration.
            # Hindi needs more bytes per word, so give short clips extra room.
            samples = np.pad(samples, (0, 4 * 16000))
        stream.accept_waveform(16000, samples)
        self.model.decode_stream(stream)
        return restore_whisper_text(stream.result.text), stream.result.lang
