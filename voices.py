"""Local speech models and their offline voice catalog."""
import importlib.util
import io
import json
import os
import threading
import wave
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parent / "models"
KOKORO = Path(os.getenv("JARVIS_KOKORO", MODEL_DIR / "kokoro-multi-lang-v1_0"))
PHONON = MODEL_DIR / "phonon-31m-en"
QWEN = MODEL_DIR / "Qwen3-TTS-12Hz-0.6B-CustomVoice"
PHONON_CATALOG = MODEL_DIR / "phonon-voices" / "voices.jsonl"
PHONON_REPO = "gradium/phonon-31m-en"
PHONON_CATALOG_REPO = "gradium/phonon-voices"
QWEN_REPO = "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice"
DEFAULT_VOICE = "phonon/Hugh"
KOKORO_FILES = ("model.onnx", "voices.bin", "tokens.txt", "lexicon-us-en.txt")
PHONON_FILES = ("config.json", "tokenizer.json", "model.q8.gguf", "default-voice.safetensors")
QWEN_FILES = ("config.json", "model.safetensors", "speech_tokenizer/config.json",
              "speech_tokenizer/model.safetensors")
KOKORO_VOICES = {
    "Heart": 3, "Bella": 2, "Daniel": 24, "George": 26, "Nova": 7,
    "Alloy": 0, "Aoede": 1, "Jessica": 4, "Kore": 5, "Nicole": 6,
    "River": 8, "Sarah": 9, "Sky": 10, "Adam": 11, "Echo": 12, "Eric": 13,
    "Fenrir": 14, "Liam": 15, "Michael": 16, "Onyx": 17, "Puck": 18,
    "Santa": 19, "Alice": 20, "Emma": 21, "Isabella": 22, "Lily": 23,
    "Fable": 25, "Lewis": 27,
}
QWEN_VOICES = {
    "Ryan": "Ryan", "Aiden": "Aiden", "Vivian": "Vivian", "Serena": "Serena",
    "Uncle_Fu": "Uncle Fu", "Dylan": "Dylan", "Eric": "Eric",
    "Ono_Anna": "Ono Anna", "Sohee": "Sohee",
}


def phonon_catalog(catalog, installed_only=True):
    entries = {}
    if catalog.is_file():
        for line in catalog.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            language = entry.get("language") or entry.get("locale") or ""
            if language.lower().split("-")[0] != "en":
                continue
            file = Path(entry["filename"])
            if file.is_absolute() or ".." in file.parts or file.suffix != ".safetensors":
                continue
            if not installed_only or (catalog.parent / file).is_file():
                entries[entry["name"]] = entry
    return entries


def voice_catalog():
    specs = (
        ("phonon", "Phonon 31M", "ptts", PHONON, PHONON_FILES,
         {"default": "Reuben (default)", **{name: name for name in phonon_catalog(PHONON_CATALOG)}}),
        ("qwen", "Qwen3-TTS 0.6B", "qwen_tts", QWEN, QWEN_FILES, QWEN_VOICES),
        ("kokoro", "Kokoro", "sherpa_onnx", KOKORO, (*KOKORO_FILES, "espeak-ng-data"),
         {name: name for name in KOKORO_VOICES}),
    )
    return [
        {"id": engine, "label": label,
         "ready": importlib.util.find_spec(module) is not None
         and all((folder / file).exists() for file in files),
         "voices": [{"id": f"{engine}/{name}", "label": title} for name, title in names.items()]}
        for engine, label, module, folder, files, names in specs
    ]


def preferred_voice(engines, preference=None):
    installed = [voice["id"] for engine in engines if engine["ready"] for voice in engine["voices"]]
    for candidate in (preference, DEFAULT_VOICE, "kokoro/Heart"):
        if candidate in installed:
            return candidate
    return installed[0] if installed else None


class VoiceEngines:
    def __init__(self):
        self.kokoro = self.phonon = self.qwen = None
        self.lock = threading.Lock()

    def synthesize(self, text, voice):
        import numpy as np

        engine, name = voice.split("/", 1)
        with self.lock:
            if engine == "phonon":
                samples, rate = self.speak_phonon(text, name)
            elif engine == "qwen":
                samples, rate = self.speak_qwen(text, name)
            else:
                samples, rate = self.speak_kokoro(text, name)
        if len(samples) == 0 or not np.all(np.isfinite(samples)):
            raise ValueError("The selected voice couldn't speak that text.")
        pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
        output = io.BytesIO()
        with wave.open(output, "wb") as wav:
            wav.setparams((1, 2, int(rate), 0, "NONE", "not compressed"))
            wav.writeframes(pcm)
        return output.getvalue()

    def speak_phonon(self, text, voice):
        import ptts

        if self.phonon is None:
            ptts.set_num_threads(4)
            self.phonon = ptts.TTS(
                str(PHONON), lang="en", device="cpu", quant="q8_0",
                voice_catalog=PHONON_CATALOG,
            )
        samples = self.phonon.synth(text, voice=None if voice == "default" else voice)
        return samples, self.phonon.sample_rate

    def speak_qwen(self, text, voice):
        import torch
        from qwen_tts import Qwen3TTSModel

        if self.qwen is None:
            torch.set_num_threads(4)
            cuda = torch.cuda.is_available() and torch.cuda.mem_get_info()[0] >= 3 * 1024**3
            self.qwen = Qwen3TTSModel.from_pretrained(
                str(QWEN), device_map="cuda:0" if cuda else "cpu",
                dtype=torch.bfloat16 if cuda else torch.float32,
                attn_implementation="sdpa", local_files_only=True,
            )
        samples, rate = self.qwen.generate_custom_voice(
            text=text, language="English", speaker=voice,
        )
        return samples[0], rate

    def speak_kokoro(self, text, voice):
        import sherpa_onnx

        if self.kokoro is None:
            model, voices, tokens, lexicon = (str(KOKORO / file) for file in KOKORO_FILES)
            config = sherpa_onnx.OfflineTtsConfig(
                model=sherpa_onnx.OfflineTtsModelConfig(
                    kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                        model=model, voices=voices, tokens=tokens, lexicon=lexicon,
                        data_dir=str(KOKORO / "espeak-ng-data"),
                    ),
                    provider="cpu", num_threads=3,
                ),
            )
            if not config.validate():
                raise RuntimeError("Invalid Kokoro model configuration")
            self.kokoro = sherpa_onnx.OfflineTts(config)
        generation = sherpa_onnx.GenerationConfig()
        generation.sid = KOKORO_VOICES[voice]
        generation.speed = 0.96
        generation.silence_scale = 0.65
        audio = self.kokoro.generate(text, generation)
        return audio.samples, audio.sample_rate


def install_phonon():
    from huggingface_hub import hf_hub_download, snapshot_download

    snapshot_download(PHONON_REPO, local_dir=PHONON, allow_patterns=[*PHONON_FILES, "LICENSE"])
    hf_hub_download(PHONON_CATALOG_REPO, PHONON_CATALOG.name, local_dir=PHONON_CATALOG.parent)
    entries = phonon_catalog(PHONON_CATALOG, installed_only=False)
    if not entries:
        raise RuntimeError("The Phonon catalog did not contain English voices.")
    snapshot_download(
        PHONON_CATALOG_REPO, local_dir=PHONON_CATALOG.parent,
        allow_patterns=[entry["filename"] for entry in entries.values()],
    )


def install_qwen():
    from huggingface_hub import snapshot_download

    snapshot_download(QWEN_REPO, local_dir=QWEN,
                      allow_patterns=["*.json", "*.txt", "*.safetensors", "LICENSE"])


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Download local voice model weights.")
    parser.add_argument("engine", choices=("phonon", "qwen"))
    args = parser.parse_args()
    {"phonon": install_phonon, "qwen": install_qwen}[args.engine]()
