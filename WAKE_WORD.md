# Local wake word: Jarvis

Install this update after the Phase 2 update. Stop JARVIS before extracting.

```bash
./run.sh --wake-setup
./run.sh
```

Setup downloads the Sherpa-ONNX English keyword model and uses SentencePiece to encode the exact keyword `JARVIS`. It uses the existing Python environment, ffmpeg PulseAudio capture, and existing Silero VAD model. No cloud account, API key, or new Ollama model is needed. The model and keywords stay under `models/`.

When the orb is idle, the terminal should show `[Wake] Listening for Jarvis (local)`. Say “Jarvis, open YouTube to Nexpo” in one utterance, or say “Jarvis” and wait for the listening caption before giving a command. The first utterance is captured using the same microphone stream as the keyword detector. If the transcription cannot confirm the wake word, the command is discarded. Ordinary click-to-talk still works. Screen sharing is not started by the wake word; explicit requests for a screenshot still work. All orb conversations return to standby after 180 seconds without speech while waiting for a command or follow-up (after JARVIS finishes speaking). Two seconds of silence still ends an individual spoken utterance. Spotify playback keeps the existing quiet/mic-paused behavior and wake standby re-arms when that state is reached.

Right-click the orb to enable or disable wake detection for the running session. To start with wake detection disabled:

```bash
JARVIS_WAKE_WORD=0 ./run.sh
```

The default threshold is 0.12. Raise it if the orb wakes too often or lower it if it misses the wake word:

```bash
JARVIS_WAKE_THRESHOLD=0.20 ./run.sh
JARVIS_WAKE_THRESHOLD=0.08 ./run.sh
```

Idle audio is processed locally; a rolling buffer of roughly 2.5 seconds of PCM is held in RAM and never saved. Upon activation, that buffer and the command go to the existing local speech recognizer. Nearby people, media, or speakers may trigger the detector; it is not speaker authentication. This feature runs only with the desktop orb and suspends standby detection during active orb voice conversations; the browser's independent speech playback is not tracked by the wake detector. Linux's microphone indicator may remain visible while standby is enabled.

If startup reports the model is missing, run the setup command again. A missing or unavailable microphone/model does not disable manual click-to-talk. Wake errors appear in the terminal. To run the regression tests, use `python3 -m unittest test_wake_word test_screen_capture test_spotify_desktop test_personal_assistant`.

Model reference: https://k2-fsa.github.io/sherpa/onnx/kws/pretrained_models/#sherpa-onnx-kws-zipformer-gigaspeech-3-3m-2024-01-01-english
