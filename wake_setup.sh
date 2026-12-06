#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
python="${1:-python3}"
model=sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01
mkdir -p models
if [[ ! -s "models/$model/bpe.model" || ! -s "models/$model/tokens.txt" || ! -s "models/$model/encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx" || ! -s "models/$model/decoder-epoch-12-avg-2-chunk-16-left-64.onnx" || ! -s "models/$model/joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx" ]]; then
    staging=$(mktemp -d models/.wake.XXXXXXXX)
    trap 'rm -rf -- "$staging"' EXIT
    curl -fL --retry 2 --connect-timeout 10 "https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/$model.tar.bz2" -o "$staging/model.tar.bz2"
    tar -xjf "$staging/model.tar.bz2" -C "$staging"
    test -s "$staging/$model/bpe.model"
    mkdir -p "models/$model"
    cp -a "$staging/$model/." "models/$model/"
fi
if ! "$python" -c 'import sentencepiece' 2>/dev/null; then
    if command -v uv >/dev/null; then
        uv pip install --python "$python" sentencepiece
    else
        "$python" -m pip install sentencepiece
    fi
fi
"$python" wake_word.py --make-keywords
"$python" -c 'from wake_word import ready; assert ready(); import sherpa_onnx; assert hasattr(sherpa_onnx, "KeywordSpotter")'
echo 'Wake word ready. Restart JARVIS and say Jarvis.'
