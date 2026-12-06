#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ "${1:-}" == "--desktop-launch" ]]; then
    shift
    umask 077
    mkdir -p data
    exec </dev/null >>data/desktop-launch.log 2>&1
fi
export HF_HUB_OFFLINE=1
export JARVIS_VAD_THRESHOLD="${JARVIS_VAD_THRESHOLD:-0.80}"
export JARVIS_VAD_MIN_RMS="${JARVIS_VAD_MIN_RMS:-0.030}"
jarvis_python=python3
if [[ -x .venv/bin/python ]]; then
    jarvis_python=.venv/bin/python
fi
if [[ "${1:-}" == "--spotify-auth" ]]; then
    exec "$jarvis_python" -c 'from spotify_desktop import authenticate_spotify; raise SystemExit(authenticate_spotify())'
fi
case "${1:-}" in
    --audio-setup|--audio-disable|--audio-status|--audio-route)
        exec "$jarvis_python" audio_setup.py "${1#--audio-}"
        ;;
    --wake-setup)
        exec bash wake_setup.sh "$jarvis_python"
        ;;
    --google-setup)
        if command -v uv >/dev/null; then
            exec uv pip install --python "$jarvis_python" google-auth-oauthlib requests
        fi
        exec "$jarvis_python" -m pip install google-auth-oauthlib requests
        ;;
    --google-auth)
        shift
        exec "$jarvis_python" google_personal.py "$@"
        ;;
    --personal-index|--personal-search|--personal-browser|--personal-calendar-preview)
        action="${1#--personal-}"
        shift
        exec "$jarvis_python" personal_assistant.py "$action" "$@"
        ;;

    --spotify-status|--spotify-play|--spotify-open)
        action="${1#--spotify-}"
        shift
        exec "$jarvis_python" spotify_desktop.py "$action" "$@"
        ;;
esac
# Use the optional AEC microphone for native orb and wake-word capture.
if [[ -z "${JARVIS_MIC_SOURCE:-}" ]] && command -v pactl >/dev/null; then
    if pactl list short sources 2>/dev/null | awk '$2=="jarvis_aec_source" {found=1} END {exit !found}'; then
        export JARVIS_MIC_SOURCE=jarvis_aec_source
        echo "[Audio] Using echo-cancelled microphone: $JARVIS_MIC_SOURCE"
        if [[ "$(pactl get-default-sink 2>/dev/null || true)" != jarvis_aec_sink ]]; then
            echo "[Audio] Route browser playback to jarvis_aec_sink for cancellation."
        fi
    elif [[ -f data/jarvis-audio.json ]]; then
        echo "[Audio] Echo-cancel source missing; run ./run.sh --audio-setup again (for example after reboot)." >&2
    fi
fi
exec "$jarvis_python" server.py "$@"
