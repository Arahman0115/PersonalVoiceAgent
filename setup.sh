#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

if [[ "${1:-}" == "--hindi" ]]; then
    model="models/sherpa-onnx-whisper-small"
    mkdir -p "$model"
    staging=$(mktemp -d models/.whisper.XXXXXXXX)
    trap 'rm -rf -- "$staging"' EXIT
    for file in small-encoder.int8.onnx small-decoder.int8.onnx small-tokens.txt; do
        if [[ ! -s "$model/$file" ]]; then
            curl -fsSL --retry 2 --connect-timeout 10 \
                "https://huggingface.co/csukuangfj/sherpa-onnx-whisper-small/resolve/8f3c18b358db4d1f2fc1eae49d75cd20989e4309/$file" \
                -o "$staging/$file"
            test -s "$staging/$file"
            mv -- "$staging/$file" "$model/$file"
        fi
    done
    echo 'Hindi transcription is ready. Restart JARVIS.'
    exit
fi

command -v uv >/dev/null || { echo "Install uv to set up JARVIS." >&2; exit 1; }
if [[ "${1:-}" == "--voices" ]]; then
    uv venv --allow-existing --python 3.12 .venv
    failed=0
    uv pip install --python .venv/bin/python 'ptts==0.8.1' 'huggingface-hub<1' &&
        .venv/bin/python voices.py phonon || failed=1
    uv pip install --python .venv/bin/python --torch-backend auto 'qwen-tts==0.1.1' &&
        .venv/bin/python voices.py qwen || failed=1
    exit "$failed"
fi

command -v ffmpeg >/dev/null || { echo "Install ffmpeg for microphone transcription." >&2; exit 1; }

uv venv --allow-existing --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
mkdir -p models
model="kokoro-multi-lang-v1_0"
if [[ ! -s "models/$model/model.onnx" || ! -s "models/$model/voices.bin" ||
      ! -s "models/$model/tokens.txt" || ! -s "models/$model/lexicon-us-en.txt" ||
      ! -d "models/$model/espeak-ng-data" ]]; then
    staging=$(mktemp -d models/.kokoro.XXXXXXXX)
    trap 'rm -rf -- "$staging"' EXIT
    curl -fL --retry 2 --connect-timeout 10 \
      "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/$model.tar.bz2" \
      -o "$staging/kokoro.tar.bz2"
    tar -xjf "$staging/kokoro.tar.bz2" -C "$staging"
    test -s "$staging/$model/model.onnx"
    mkdir -p "models/$model"
    cp -a "$staging/$model/." "models/$model/"
fi

echo 'Start Ollama if needed with ollama serve, then run ./run.sh.'
