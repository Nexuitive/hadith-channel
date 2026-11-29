"""
Animation + sound design helpers (all generated in code - no downloads, no copyright problems).

Visual : floating golden light particles (2 depth layers), slow light rays, breathing glow (done in ffmpeg)
Audio  : soft ambient bed (wind + deep hum - no melody, no instruments), subtle "whoosh" at scene changes,
         bed automatically ducks (gets quieter) while the voice speaks.
         Want real music instead? Put a royalty-free  assets/music.mp3  - it replaces the ambient bed.
"""
import subprocess
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

SR = 44100
W, H = 1080, 1920


# ------------------------------------------------------------------ visuals
def make_particles(accent, seed, count, rmin, rmax, alpha_max):
    """Tall (2x height) transparent image of soft glowing dots - scrolled upwards in a seamless loop."""
    rng = np.random.default_rng(seed)
    tile = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(tile)
    for _ in range(count):
        x, y = rng.uniform(0, W), rng.uniform(0, H)
        r = rng.uniform(rmin, rmax)
        a = int(rng.uniform(0.35, 1.0) * alpha_max)
        d.ellipse((x - r, y - r, x + r, y + r), fill=tuple(accent) + (a,))
    glow = tile.filter(ImageFilter.GaussianBlur(3.0))
    tile = Image.alpha_composite(glow, tile.filter(ImageFilter.GaussianBlur(0.7)))
    full = Image.new("RGBA", (W, H * 2), (0, 0, 0, 0))
    full.paste(tile, (0, 0))
    full.paste(tile, (0, H))
    return full


def make_rays(accent):
    """Soft diagonal light beams, slightly wider than the screen so they can sway sideways."""
    Wr = 1300
    y, x = np.mgrid[0:H, 0:Wr].astype(np.float32)
    a = np.zeros((H, Wr), np.float32)
    for c, sig, amp in ((250, 55, 1.0), (560, 95, 0.7), (880, 45, 0.9), (1130, 70, 0.6)):
        d = x - (c + y * 0.35)
        a += amp * np.exp(-(d ** 2) / (2 * sig ** 2))
    fade = np.clip(1 - y / (H * 0.85), 0, 1) ** 1.4
    a = np.clip(a * fade, 0, 1) * 34
    img = np.zeros((H, Wr, 4), np.uint8)
    img[..., 0], img[..., 1], img[..., 2] = accent
    img[..., 3] = a.astype(np.uint8)
    return Image.fromarray(img, "RGBA")


# ------------------------------------------------------------------ audio
def make_ambient(total, seed=7):
    """Gentle wind + very low hum. No melody, no rhythm."""
    n = int(total * SR)
    rng = np.random.default_rng(seed)
    white = rng.standard_normal(n).astype(np.float32)
    F = np.fft.rfft(white)
    f = np.fft.rfftfreq(n, 1 / SR)
    shape = np.exp(-0.5 * ((np.log(np.maximum(f, 1)) - np.log(420)) / 0.85) ** 2) / np.sqrt(np.maximum(f, 30))
    wind = np.fft.irfft(F * shape, n).astype(np.float32)
    wind /= np.abs(wind).max() + 1e-9
    t = np.arange(n) / SR
    wind *= 0.55 + 0.45 * np.sin(2 * np.pi * t / 9.0 + 1.0) * np.sin(2 * np.pi * t / 13.0 + 0.3)
    hum = (np.sin(2 * np.pi * 82.4 * t) + 0.55 * np.sin(2 * np.pi * 123.5 * t + 0.5)
           + 0.30 * np.sin(2 * np.pi * 164.8 * t + 1.2)) * (0.75 + 0.25 * np.sin(2 * np.pi * t / 7.0))
    hum /= np.abs(hum).max() + 1e-9
    amb = 0.62 * wind + 0.38 * hum
    fade = np.clip(np.minimum(t / 1.5, (total - t) / 2.0), 0, 1)
    amb *= fade
    amb /= np.abs(amb).max() + 1e-9
    return amb.astype(np.float32)


def whoosh(dur=0.5, seed=3):
    n = int(dur * SR)
    t = np.linspace(0, dur, n, endpoint=False)
    rng = np.random.default_rng(seed)
    f = 320 + 2300 * (t / dur) ** 2
    tone = np.sin(2 * np.pi * np.cumsum(f) / SR) * 0.45
    noise = np.convolve(rng.standard_normal(n), np.ones(36) / 36, "same") * 3.5
    w = (tone + noise) * np.sin(np.pi * t / dur) ** 2
    w /= np.abs(w).max() + 1e-9
    return w.astype(np.float32)


def _load_wav_mono(path):
    with wave.open(str(path), "rb") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        if w.getnchannels() == 2:
            x = x.reshape(-1, 2).mean(1)
    return x


def _music_loop(music_path, total, tmp_wav):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(music_path), "-ar", str(SR), "-ac", "1",
                    "-sample_fmt", "s16", str(tmp_wav)], check=True)
    m = _load_wav_mono(tmp_wav)
    n = int(total * SR)
    m = np.tile(m, int(np.ceil(n / max(len(m), 1))))[:n]
    t = np.arange(n) / SR
    m *= np.clip(np.minimum(t / 1.5, (total - t) / 2.0), 0, 1)
    return (m / (np.abs(m).max() + 1e-9)).astype(np.float32)


def mix_audio(voice_wav, total, sfx_times, out_wav, music_path=None, ambient=True, sfx=True):
    n = int(total * SR)
    v = _load_wav_mono(voice_wav)
    v = np.pad(v, (0, max(0, n - len(v))))[:n]
    bed = None
    if music_path and Path(music_path).exists():
        bed = _music_loop(music_path, total, Path(out_wav).with_suffix(".bed.wav"))
    elif ambient:
        bed = make_ambient(total)
    mix = v.copy()
    if bed is not None:
        win = int(0.06 * SR)
        env = np.convolve(np.abs(v), np.ones(win) / win, "same")
        duck = 1 - 0.72 * np.clip(env / 0.05, 0, 1)
        k = int(0.25 * SR)
        duck = np.convolve(duck, np.ones(k) / k, "same")
        mix += bed * 0.13 * duck
    if sfx:
        w = whoosh()
        for t0 in sfx_times:
            i = max(0, int((t0 - 0.12) * SR))
            seg = w[: max(0, n - i)]
            mix[i:i + len(seg)] += seg * 0.10
    peak = np.abs(mix).max()
    if peak > 0.97:
        mix *= 0.97 / peak
    pcm = (np.clip(mix, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(out_wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return out_wav
