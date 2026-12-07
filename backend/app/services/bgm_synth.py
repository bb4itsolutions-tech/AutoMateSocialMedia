"""Dynamic Royalty-Free Mood BGM Synthesizer.
Generates a fresh, non-repetitive musical bed per video matched to its AI-detected
mood, BPM, key shift, chord progression, and rhythmic texture.
"""

from __future__ import annotations

import hashlib
import logging
import math
from pathlib import Path
import random
import shutil
import subprocess

from app.services.win_subprocess import no_window_kwargs
import tempfile
import wave

import numpy as np

logger = logging.getLogger(__name__)

# Chord progressions in semitones relative to root note
_MOOD_PROGRESSIONS: dict[str, list[list[list[int]]]] = {
    "romantic_warm": [
        [[0, 4, 7, 11], [7, 11, 14, 17], [9, 12, 16, 19], [5, 9, 12, 16]],  # Imaj7-V7-vi7-IVmaj7
        [[5, 9, 12, 16], [7, 11, 14, 17], [4, 7, 11, 14], [9, 12, 16, 19]],  # Fmaj7-G6-Em7-Am7
    ],
    "cozy_lofi": [
        [[2, 5, 9, 12], [7, 10, 14, 17], [0, 4, 7, 11], [9, 12, 16, 19]],    # ii7-V7-Imaj7-vi7
        [[0, 4, 7, 11], [4, 7, 11, 14], [2, 5, 9, 12], [5, 9, 12, 16]],     # Imaj7-iii7-ii7-IVmaj7
    ],
    "emotional_piano": [
        [[9, 12, 16], [5, 9, 12], [0, 4, 7], [7, 11, 14]],                  # Am-F-C-G
        [[5, 9, 12, 16], [0, 4, 7, 11], [9, 12, 16], [4, 7, 11]],           # Fmaj7-Cmaj7-Am-Em
    ],
    "playful_quirky": [
        [[0, 4, 7], [5, 9, 12], [2, 5, 9], [7, 11, 14]],                    # C-F-Dm-G
        [[0, 4, 7], [9, 12, 16], [5, 9, 12], [7, 11, 14]],                  # C-Am-F-G
    ],
    "dramatic_twist": [
        [[9, 12, 16], [4, 7, 11], [5, 9, 12], [4, 8, 11]],                  # Am-Em-F-E
        [[2, 5, 9], [10, 14, 17], [7, 10, 14], [9, 13, 16]],                # Dm-Bb-Gm-A
    ],
}

_ROOT_MIDI_BY_MOOD: dict[str, list[int]] = {
    "romantic_warm": [53, 55, 57, 60],   # F3, G3, A3, C4
    "cozy_lofi": [50, 52, 55, 57, 60],   # D3..C4
    "emotional_piano": [48, 50, 53, 55],
    "playful_quirky": [57, 60, 62, 64],
    "dramatic_twist": [45, 48, 50, 52],
}


def _midi_to_hz(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69.0) / 12.0))


def generate_dynamic_bgm(
    output_path: str | Path,
    mood: str = "cozy_lofi",
    bpm: int = 84,
    seed_text: str = "",
    duration_sec: float = 28.0,
) -> Path:
    """Synthesize a unique, copyright-free BGM loop tailored to the video's mood & BPM."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    norm_mood = mood.strip().lower() if mood else "cozy_lofi"
    if norm_mood not in _MOOD_PROGRESSIONS:
        norm_mood = "cozy_lofi"

    seed_int = int(hashlib.md5((seed_text or norm_mood).encode("utf-8")).hexdigest()[:12], 16)
    rng = random.Random(seed_int)

    prog = rng.choice(_MOOD_PROGRESSIONS[norm_mood])
    root_midi = rng.choice(_ROOT_MIDI_BY_MOOD[norm_mood]) + rng.choice([-1, 0, 1])
    safe_bpm = max(64, min(124, int(bpm or 84)))

    sr = 44100
    total_samples = int(sr * duration_sec)
    t = np.linspace(0, duration_sec, total_samples, endpoint=False, dtype=np.float64)

    left = np.zeros(total_samples, dtype=np.float64)
    right = np.zeros(total_samples, dtype=np.float64)
    chord_len = duration_sec / len(prog)

    for idx, intervals in enumerate(prog):
        start_s = idx * chord_len
        end_s = (idx + 1) * chord_len
        mask = (t >= start_s) & (t < end_s)
        lt = t[mask] - start_s

        # 1. Warm ambient pad envelope
        pad_env = np.minimum(1.0, lt / 0.45) * np.minimum(1.0, (chord_len - lt) / 0.45)
        pad_l = np.zeros_like(lt)
        pad_r = np.zeros_like(lt)

        for n_i, semi in enumerate(intervals):
            hz = _midi_to_hz(root_midi + semi)
            detune = 1.0 + (0.0018 if n_i % 2 == 0 else -0.0015)
            s_a = 0.24 * np.sin(2.0 * math.pi * hz * lt) + 0.05 * np.sin(2.0 * math.pi * (hz * 2.0) * lt)
            s_b = 0.24 * np.sin(2.0 * math.pi * (hz * detune) * lt)
            # Gentle stereo spread per harmonic note
            pan = 0.35 if n_i % 2 == 0 else 0.65
            pad_l += s_a * (1.0 - pan) + s_b * pan
            pad_r += s_a * pan + s_b * (1.0 - pan)

        # 2. Gentle plucked melody / arpeggio inside each chord bar (gives life without stealing focus)
        arp_step = (60.0 / safe_bpm) * (0.5 if norm_mood in ("playful_quirky", "dramatic_twist") else 1.0)
        arp_notes = list(intervals)
        if rng.random() > 0.5:
            arp_notes = arp_notes[::-1]
        num_steps = max(1, int(chord_len / arp_step))
        arp_wave_l = np.zeros_like(lt)
        arp_wave_r = np.zeros_like(lt)
        decay_rate = 6.5 if norm_mood == "playful_quirky" else 3.8

        for step_i in range(num_steps):
            note_t0 = step_i * arp_step
            note_semi = arp_notes[step_i % len(arp_notes)] + 12  # 1 octave higher bell/pluck
            hz = _midi_to_hz(root_midi + note_semi)
            n_mask = lt >= note_t0
            nt = lt[n_mask] - note_t0
            pluck_env = np.exp(-nt * decay_rate) * np.minimum(1.0, nt / 0.015)
            pluck = (
                0.16 * np.sin(2.0 * math.pi * hz * nt)
                + 0.04 * np.sin(2.0 * math.pi * (hz * 2.0) * nt)
            ) * pluck_env
            pan_r = 0.4 + 0.2 * ((step_i % 3) - 1)
            arp_wave_l[n_mask] += pluck * (1.0 - pan_r)
            arp_wave_r[n_mask] += pluck * pan_r

        # 3. Soft bass warmth
        bass_hz = _midi_to_hz(root_midi + intervals[0] - 12)
        bass = 0.16 * np.sin(2.0 * math.pi * bass_hz * lt) * pad_env

        left[mask] = (pad_l * pad_env) + arp_wave_l + bass
        right[mask] = (pad_r * pad_env) + arp_wave_r + bass

    # Optional subtle chill side-chain pulse for playful / lofi moods
    if norm_mood in ("cozy_lofi", "playful_quirky"):
        beat_phase = (t * (safe_bpm / 60.0)) % 1.0
        pulse = 1.0 - 0.18 * np.exp(-beat_phase * 5.0)
        left *= pulse
        right *= pulse

    # Smooth loop edges + normalize cleanly
    loop_env = np.minimum(1.0, t / 0.4) * np.minimum(1.0, (duration_sec - t) / 0.4)
    left *= loop_env
    right *= loop_env

    peak = max(float(np.max(np.abs(left))), float(np.max(np.abs(right))), 1e-6)
    left = (left / peak) * 0.40
    right = (right / peak) * 0.40

    stereo_pcm = np.column_stack((
        np.clip(left * 32767.0, -32767, 32767).astype(np.int16),
        np.clip(right * 32767.0, -32767, 32767).astype(np.int16),
    )).flatten()

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp_wav = Path(tmp.name)
    try:
        with wave.open(str(tmp_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(stereo_pcm.tobytes())

        ffmpeg_bin = shutil.which("ffmpeg")
        if ffmpeg_bin and out.suffix.lower() == ".mp3":
            proc = subprocess.run(
                [ffmpeg_bin, "-y", "-i", str(tmp_wav), "-c:a", "libmp3lame", "-b:a", "160k", str(out)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=False,
                **no_window_kwargs(),
            )
            if proc.returncode == 0 and out.is_file():
                return out
        wav_out = out.with_suffix(".wav")
        shutil.copy2(tmp_wav, wav_out)
        return wav_out
    finally:
        tmp_wav.unlink(missing_ok=True)
