"""Join rendered audio for continuous desktop playback."""
import io
import struct
import wave

PCM_HEADER = struct.Struct("<4sI")
PCM_MAGIC = b"JPCM"


def mono_pcm(audio):
    with wave.open(io.BytesIO(audio), "rb") as clip:
        if (clip.getnchannels(), clip.getsampwidth()) != (1, 2):
            raise ValueError("Desktop streaming needs 16-bit mono voice audio.")
        return clip.getframerate(), clip.readframes(clip.getnframes())


def join_wavs(clips):
    """Put rendered clips in one WAV and return their ending times in seconds."""
    output = io.BytesIO()
    ends = []
    frames = 0
    with wave.open(io.BytesIO(clips[0]), "rb") as first:
        params = first.getparams()
    with wave.open(output, "wb") as combined:
        combined.setparams(params)
        for raw in clips:
            with wave.open(io.BytesIO(raw), "rb") as clip:
                if clip.getparams()[:3] != params[:3]:
                    raise ValueError("The voice changed audio formats mid-reply.")
                count = clip.getnframes()
                combined.writeframesraw(clip.readframes(count))
                frames += count
                ends.append(frames / params.framerate)
    return output.getvalue(), ends
