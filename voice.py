"""
Voice engine for the Hadith videos.

Primary engine : Kokoro (free, open source, runs on the computer / GitHub - no account, no key)
Fallback engine: edge-tts (free Microsoft voices)

Arabic names and Islamic words are pronounced from a hand-written IPA dictionary (NAME_IPA below),
so "Abu Huraira", "Aisha", "Qur'an", "hadith" etc. sound right. To fix or add a word, add a line to NAME_IPA.
"""
import re
import shutil
import subprocess
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
MODEL_DIR = ROOT / "models"
MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")

# ---- choose your voice here -------------------------------------------------------------
# deep / bold male voices: am_onyx (deep, strong), am_fenrir (powerful), bm_george (British, authoritative),
# bm_lewis (British, calm-deep), am_michael (warm), bm_fable (storyteller)
VOICE = "am_onyx"
SPEED = 1.0           # 1.0 = normal. Lower = slower, heavier, more serious.
# -----------------------------------------------------------------------------------------

# word  ->  IPA (Kokoro phoneme alphabet). Longest matches are applied first.
NAME_IPA = {
    "al-Bukhari": "ɑːl bʊxˈɑːɾiː", "Bukhari": "bʊxˈɑːɾiː",
    "al-Khattab": "ɑːl xɑːtˈɑːb", "Khattab": "xɑːtˈɑːb",
    "Sahih": "sɑːhˈiːh", "Muslim": "mˈʊslɪm",
    "Abu": "ˈɑːbuː", "Huraira": "hʊɾˈaɪɾɑː", "Dharr": "ðˈɑːɾ",
    "Umar": "ˈʊmɑːɾ", "Uthman": "ʊθmˈɑːn", "Affan": "ɑːfˈɑːn",
    "Anas": "ˈænɑːs", "Malik": "mˈɑːlɪk",
    "Abdullah": "ˈæbdʊlˈɑː", "Abbas": "ɑːbˈɑːs", "Masud": "mɑːsˈuːd", "Amr": "ˈæmɾ",
    "Jarir": "dʒɑːɾˈiːɾ", "Suhaib": "sʊhˈaɪb", "Sinan": "sɪnˈɑːn",
    "Adi": "ˈɑːdiː", "Hatim": "hˈɑːtɪm",
    "An-Numan": "ɑːn nʊʔmˈɑːn", "Bashir": "bɑːʃˈiːɾ",
    "Aisha": "ɑːˈiːʃɑː", "ibn": "ˈɪbn",
    "Allah": "ˈælɑː", "Qur'an": "kʊɾˈɑːn", "Quran": "kʊɾˈɑːn",
    "Radiyallahu": "ɾɑːdˈɪjælːˈɑːhuː", "anhu": "ˈænhuː", "anha": "ˈænhɑː", "anhuma": "ˈænhuːmɑː",
    "hadith": "hɑːdˈiːθ", "hadeeth": "hɑːdˈiːθ", "sujood": "sʊdʒˈuːd",
}
_PATTERN = re.compile(
    r"(?<![\w'])(" + "|".join(re.escape(k) for k in sorted(NAME_IPA, key=len, reverse=True)) + r")(?![\w'])",
    re.IGNORECASE,
)
_IPA_LOWER = {k.lower(): v for k, v in NAME_IPA.items()}

DIGITS = {"0": "zero", "1": "one", "2": "two", "3": "three", "4": "four",
          "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "nine"}


def say_number(n):
    """Hadith numbers are read digit by digit: 6114 -> six, one, one, four."""
    return ", ".join(DIGITS.get(c, c.upper()) for c in str(n))


# ------------------------------------------------------------------ Kokoro
_kokoro = None


def _download(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": "hadith-channel/1.0"})
    with urllib.request.urlopen(req, timeout=600) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)


def load_kokoro():
    global _kokoro
    if _kokoro is not None:
        return _kokoro
    MODEL_DIR.mkdir(exist_ok=True)
    for name in MODEL_FILES:
        p = MODEL_DIR / name
        if not p.exists() or p.stat().st_size < 1_000_000:
            print(f"Downloading voice model {name} (first time only) ...", flush=True)
            _download(MODEL_URL + name, p)
    from kokoro_onnx import Kokoro
    _kokoro = Kokoro(str(MODEL_DIR / MODEL_FILES[0]), str(MODEL_DIR / MODEL_FILES[1]))
    return _kokoro


def to_phonemes(text, tokenizer, lang):
    """English parts go through the normal phonemizer; Arabic names use the IPA dictionary."""
    out, pos = [], 0
    for m in _PATTERN.finditer(text):
        before = text[pos:m.start()]
        if before.strip():
            out.append(tokenizer.phonemize(before, lang))
        out.append(_IPA_LOWER[m.group(1).lower()])
        pos = m.end()
    tail = text[pos:]
    if tail.strip():
        out.append(tokenizer.phonemize(tail, lang))
    return " ".join(p for p in out if p)


def kokoro_synth(text, voice=None, speed=None):
    """Returns (float32 samples, sample_rate)."""
    k = load_kokoro()
    voice = voice or VOICE
    speed = speed or SPEED
    lang = "en-gb" if voice.startswith("b") else "en-us"
    ph = to_phonemes(text, k.tokenizer, lang)
    samples, sr = k.create(ph, voice=voice, speed=speed, lang=lang, is_phonemes=True)
    return samples, sr


# ------------------------------------------------------------------ mastering
# Makes the voice sound fuller, deeper and "broadcast": warmth + presence + compression + a touch of room + loudness.
MASTER_FILTER = (
    "highpass=f=70,"
    "equalizer=f=110:t=q:w=1.0:g=3.5,"
    "equalizer=f=250:t=q:w=1.2:g=-1.5,"
    "equalizer=f=3200:t=q:w=1.1:g=3.5,"
    "equalizer=f=9000:t=q:w=1.0:g=1.5,"
    "acompressor=threshold=-23dB:ratio=4:attack=5:release=110:makeup=5,"
    "aecho=0.85:0.9:48|110:0.16|0.09,"
    "alimiter=limit=0.93,"
    "loudnorm=I=-14:TP=-1.5:LRA=7"
)


def master(in_wav, out_wav):
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(in_wav), "-af", MASTER_FILTER,
                        "-ar", "44100", "-ac", "1", "-sample_fmt", "s16", str(out_wav)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("Voice mastering failed: " + r.stderr[-800:])
