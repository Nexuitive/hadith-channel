#!/usr/bin/env python3
"""
Daily Hadith video generator (free, no paid APIs).

For each hadith in queue.csv it:
  1. downloads the exact Arabic + English text from the free open Hadith database
     and CHECKS it matches what queue.csv expects (so a wrong number can never slip through)
  2. creates a natural voice-over with edge-tts (free)
  3. renders a vertical 1080x1920 video (Shorts / Reels / Facebook Reels)
  4. writes a cover image and a ready-to-paste caption (title, description, hashtags)

Usage:
  python generate.py                 # make the next 3 videos (default)
  python generate.py --count 1
  python generate.py --id 5          # make one specific queue id
  python generate.py --no-voice      # silent test render (no internet needed for voice)
"""
import argparse
import asyncio
import csv
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import wave
from pathlib import Path

import numpy as np
import fx
import voice as vc
from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

ROOT = Path(__file__).resolve().parent
FONTS = ROOT / "assets" / "fonts"
CACHE = ROOT / ".cache"
OUT = ROOT / "output"
STATE = ROOT / "state.json"
QUEUE = ROOT / "queue.csv"

# ------------------------------------------------------------------ settings
CHANNEL_NAME = "Pearls of the Prophet \uFDFA"   # <- your page name
ENGINE = "edge"                        # "edge" (Microsoft free voices) or "kokoro" (offline). The other one is the backup.
EDGE_VOICE = "en-US-ChristopherNeural" # American, deep & commanding. Others: en-US-GuyNeural, en-US-AndrewMultilingualNeural, en-US-BrianMultilingualNeural
EDGE_RATE = "+8%"                      # faster = more confident/energetic (was -5%)
EDGE_PITCH = "+0Hz"
AMBIENT = True                         # soft wind/hum bed under the voice (set False for voice only)
SFX = True                             # subtle whoosh at scene changes
EFFECTS = True                         # floating light particles + light rays + breathing glow
PEXELS_KEY_ENV = "PEXELS_API_KEY"      # optional free key -> real cinematic video backgrounds
W, H, FPS = 1080, 1920, 30
API = "https://raw.githubusercontent.com/fawazahmed0/hadith-api/1/editions"
FONT_URLS = {
    "Amiri-Regular.ttf": "https://raw.githubusercontent.com/google/fonts/main/ofl/amiri/Amiri-Regular.ttf",
    "Amiri-Bold.ttf": "https://raw.githubusercontent.com/google/fonts/main/ofl/amiri/Amiri-Bold.ttf",
}
COLLECTION_LABEL = {"bukhari": "Sahih al-Bukhari", "muslim": "Sahih Muslim"}
RADI_DEVANAGARI = {"him": "रज़ियल्लाहु अन्हु", "her": "रज़ियल्लाहु अन्हा", "both": "रज़ियल्लाहु अन्हुमा"}
RADI_LATIN = {"him": "Radiyallahu anhu", "her": "Radiyallahu anha", "both": "Radiyallahu anhuma"}
FEMALE = {"Aisha"}
BOTH = {"Abdullah ibn Umar", "Abdullah ibn Abbas"}
PBUH = "\uFDFA"

THEMES = [
    dict(top=(6, 44, 38), bot=(2, 16, 16), accent=(226, 190, 110), text=(255, 248, 235), arabic=(246, 218, 150), pattern=0),
    dict(top=(12, 22, 54), bot=(3, 6, 20), accent=(170, 205, 255), text=(244, 248, 255), arabic=(226, 236, 255), pattern=1),
    dict(top=(62, 12, 28), bot=(20, 4, 10), accent=(232, 184, 112), text=(255, 246, 238), arabic=(250, 214, 150), pattern=2),
    dict(top=(8, 54, 62), bot=(3, 20, 26), accent=(240, 205, 150), text=(255, 250, 240), arabic=(250, 226, 176), pattern=0),
    dict(top=(26, 30, 32), bot=(8, 10, 12), accent=(90, 214, 164), text=(246, 252, 250), arabic=(168, 240, 206), pattern=1),
    dict(top=(32, 18, 72), bot=(10, 6, 30), accent=(255, 198, 96), text=(255, 248, 238), arabic=(255, 220, 150), pattern=2),
]

HAVE_RAQM = features.check("raqm")


# ------------------------------------------------------------------ helpers
def log(*a):
    print(*a, flush=True)


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("Command failed: " + " ".join(map(str, cmd)) + "\n" + r.stderr[-1500:])
    return r


def http_get(url, tries=4):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "hadith-channel/1.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"Could not download {url}: {last}")


def ensure_fonts():
    FONTS.mkdir(parents=True, exist_ok=True)
    for name, url in FONT_URLS.items():
        p = FONTS / name
        if not p.exists() or p.stat().st_size < 10000:
            log("Downloading font", name)
            p.write_bytes(http_get(url))


def fetch_hadith(collection, api_number):
    """Returns (english_text, arabic_full_text) from the open Hadith database (cached)."""
    CACHE.mkdir(exist_ok=True)
    res = []
    for lang in ("eng", "ara"):
        ed = f"{lang}-{collection}"
        cp = CACHE / f"{ed}-{api_number}.json"
        if cp.exists():
            data = json.loads(cp.read_text(encoding="utf-8"))
        else:
            data = json.loads(http_get(f"{API}/{ed}/{api_number}.json").decode("utf-8"))
            cp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        res.append(data["hadiths"][0]["text"])
    return res[0], res[1]


def arabic_matn(full):
    """The Arabic text contains the chain of narrators first; the Prophet's words are inside quotes."""
    t = full.replace("\\u200f", "").replace("\u200f", "")
    i = t.find('"')
    if i < 0:
        return None
    rest = t[i + 1:]
    j = rest.find('"')
    if j >= 0:
        rest = rest[:j]
    rest = re.sub(r"\s+", " ", rest).strip()
    return rest or None


def speech_text(s):
    s = s.replace(" " + PBUH, ", peace be upon him,").replace(PBUH, "peace be upon him")
    s = re.sub(r",\s*([:.,;!?])", r"\1", s)
    return re.sub(r",\s*$", "", s)


# Spelling tweaks so American voices say Arabic words correctly (only the voice hears these; the screen is unchanged)
RESPELL = [
    (r"al-Bukhari", "al Bukhaaree"), (r"Bukhari", "Bukhaaree"), (r"Sahih", "Saheeh"),
    (r"Qur'an", "Kuraan"), (r"Quran", "Kuraan"), (r"hadith", "hadeeth"),
    (r"Aisha", "Aaeesha"), (r"sujood", "sujood"),
]


def edge_respell(text):
    if EDGE_VOICE.startswith("hi-"):
        return text
    for pat, rep in RESPELL:
        text = re.sub(r"(?<![\w'])" + pat + r"(?![\w'])", rep, text, flags=re.IGNORECASE)
    return text


def chunk_text(t, max_words=17):
    sents = re.split(r"(?<=[.!?:;])\s+", t.strip())
    chunks, cur = [], ""
    for s in sents:
        if cur and len((cur + " " + s).split()) > max_words:
            chunks.append(cur)
            cur = s
        else:
            cur = (cur + " " + s).strip()
    if cur:
        chunks.append(cur)
    out = []
    for c in chunks:  # split very long chunks at the comma closest to the middle
        if len(c.split()) > 26 and "," in c:
            idx = [m.start() for m in re.finditer(",", c)]
            mid = len(c) / 2
            k = min(idx, key=lambda i: abs(i - mid))
            out += [c[:k + 1].strip(), c[k + 1:].strip()]
        else:
            out.append(c)
    return out


# ------------------------------------------------------------------ fonts / text drawing
def load_font(name, size):
    path = str(FONTS / name)
    if HAVE_RAQM:
        return ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.RAQM)
    return ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.BASIC)


def shape_ar(s):
    if HAVE_RAQM:
        return s
    import arabic_reshaper
    from bidi.algorithm import get_display
    return get_display(arabic_reshaper.reshape(s))


def kw(arabic):
    if not HAVE_RAQM:
        return {}
    return {"direction": "rtl", "language": "ar"} if arabic else {"direction": "ltr"}


def measure(font, text, arabic):
    t = shape_ar(text) if arabic else text
    return font.getlength(t, **kw(arabic))


def wrap(words, font, max_w, arabic):
    lines, cur = [], []
    for w in words:
        trial = " ".join(cur + [w])
        if cur and measure(font, trial, arabic) > max_w:
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    return lines


def fit_text(text, fontfile, box_w, box_h, max_size, min_size, arabic=False, gap=None):
    gap = gap or (1.95 if arabic else 1.3)
    words = text.split()
    font = lines = None
    lh = 0
    for size in range(max_size, min_size - 1, -4):
        font = load_font(fontfile, size)
        lines = wrap(words, font, box_w, arabic)
        lh = int(size * gap)
        if len(lines) * lh <= box_h and all(measure(font, l, arabic) <= box_w for l in lines):
            break
    return font, lines, lh


def new_layer():
    return Image.new("RGBA", (W, H), (0, 0, 0, 0))


def draw_block(layer, lines, font, lh, box, fill, arabic=False, shadow=True):
    """Draw centred lines vertically centred inside box=(x0,y0,x1,y1)."""
    x0, y0, x1, y1 = box
    cx = (x0 + x1) // 2
    top = y0 + ((y1 - y0) - len(lines) * lh) // 2
    k = kw(arabic)
    if shadow:
        sh = new_layer()
        sd = ImageDraw.Draw(sh)
        for i, l in enumerate(lines):
            sd.text((cx, top + i * lh + 5), shape_ar(l) if arabic else l, font=font, fill=(0, 0, 0, 210), anchor="ma", **k)
        sh = sh.filter(ImageFilter.GaussianBlur(8))
        layer.alpha_composite(sh)
    d = ImageDraw.Draw(layer)
    for i, l in enumerate(lines):
        d.text((cx, top + i * lh), shape_ar(l) if arabic else l, font=font, fill=fill + (255,), anchor="ma", **k)


def glass(layer, box, accent, radius=48, fill=(0, 0, 0, 105), outline_alpha=120):
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle(box, radius=radius, fill=fill, outline=accent + (outline_alpha,), width=3)


def star_points(cx, cy, r, rot=0.0):
    import math
    pts = []
    for sq in (0, math.pi / 4):
        for k in range(4):
            a = rot + sq + k * math.pi / 2
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def ornament(layer, cx, cy, accent, size=22):
    """Small eight-pointed star with side lines."""
    d = ImageDraw.Draw(layer)
    for sq in (0, 1):
        import math
        pts = [(cx + size * math.cos(sq * math.pi / 4 + k * math.pi / 2 + math.pi / 4),
                cy + size * math.sin(sq * math.pi / 4 + k * math.pi / 2 + math.pi / 4)) for k in range(4)]
        d.polygon(pts, outline=accent + (255,), width=3)
    d.line([(cx - 330, cy), (cx - size - 28, cy)], fill=accent + (200,), width=3)
    d.line([(cx + size + 28, cy), (cx + 330, cy)], fill=accent + (200,), width=3)


# ------------------------------------------------------------------ background
def make_bg(theme):
    import math
    top = np.array(theme["top"], dtype=np.float32)
    bot = np.array(theme["bot"], dtype=np.float32)
    y = np.linspace(0, 1, H, dtype=np.float32)[:, None, None]
    grad = top * (1 - y) + bot * y
    arr = np.broadcast_to(grad, (H, W, 3)).copy()
    # soft glow near the top centre
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    d = np.sqrt(((xx - W / 2) / (W * 0.75)) ** 2 + ((yy - H * 0.30) / (H * 0.40)) ** 2)
    glow = np.clip(1 - d, 0, 1) ** 2 * 0.55
    acc = np.array(theme["accent"], dtype=np.float32)
    arr += glow[..., None] * acc * 0.20
    # vignette
    v = np.sqrt(((xx - W / 2) / (W * 0.8)) ** 2 + ((yy - H / 2) / (H * 0.8)) ** 2)
    arr *= np.clip(1.15 - v * 0.55, 0.45, 1.0)[..., None]
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).convert("RGBA")

    # geometric pattern (drawn 2x for smooth lines)
    S = 2
    pat = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
    pd = ImageDraw.Draw(pat)
    col = theme["accent"] + (30,)
    step = 230 * S
    p = theme["pattern"]
    for row in range(-1, H * S // step + 2):
        for c in range(-1, W * S // step + 2):
            cx = c * step + (step // 2 if row % 2 else 0)
            cy = row * step
            if p == 0:      # eight-pointed stars
                for sq in (0, math.pi / 4):
                    pts = [(cx + 78 * S * math.cos(sq + k * math.pi / 2 + math.pi / 4),
                            cy + 78 * S * math.sin(sq + k * math.pi / 2 + math.pi / 4)) for k in range(4)]
                    pd.polygon(pts, outline=col, width=3 * S // 2)
                pd.ellipse((cx - 22 * S, cy - 22 * S, cx + 22 * S, cy + 22 * S), outline=col, width=2 * S // 2)
            elif p == 1:    # interlocking rings
                for r in (60, 96):
                    pd.ellipse((cx - r * S, cy - r * S, cx + r * S, cy + r * S), outline=col, width=2 * S // 2)
            else:           # diamond lattice
                r = 100 * S
                pd.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], outline=col, width=3 * S // 2)
                r2 = 52 * S
                pd.polygon([(cx, cy - r2), (cx + r2, cy), (cx, cy + r2), (cx - r2, cy)], outline=col, width=2 * S // 2)
    pat = pat.resize((W, H), Image.LANCZOS)
    img.alpha_composite(pat)

    return img.convert("RGB")


STOCK_QUERIES = ["sunrise clouds sky", "desert sand dunes", "ocean waves aerial", "misty forest sunlight",
                 "night sky stars", "mountains fog timelapse", "calm lake reflection", "clouds timelapse"]


def fetch_stock_bg(idx):
    """Optional: real cinematic nature video from Pexels (free key). Returns a path or None."""
    key = os.environ.get(PEXELS_KEY_ENV, "").strip()
    if not key:
        return None
    CACHE.mkdir(exist_ok=True)
    dest = CACHE / f"stock_{idx}.mp4"
    if dest.exists() and dest.stat().st_size > 100000:
        return dest
    try:
        q = STOCK_QUERIES[(idx - 1) % len(STOCK_QUERIES)]
        url = "https://api.pexels.com/videos/search?" + urllib.parse.urlencode(
            {"query": q, "orientation": "portrait", "size": "medium", "per_page": 15})
        req = urllib.request.Request(url, headers={"Authorization": key, "User-Agent": "hadith-channel/1.0"})
        data = json.loads(urllib.request.urlopen(req, timeout=60).read().decode("utf-8"))
        vids = data.get("videos", [])
        if not vids:
            return None
        k = (idx * 3) % len(vids)
        for v in vids[k:] + vids[:k]:
            files = [f for f in v.get("video_files", [])
                     if f.get("file_type") == "video/mp4" and 700 <= (f.get("width") or 0) <= 1500 and (f.get("height") or 0) >= 1100]
            if not files:
                continue
            f = min(files, key=lambda f: abs(f["height"] - 1920))
            dest.write_bytes(http_get(f["link"]))
            return dest
    except Exception as e:  # noqa: BLE001
        log("  (stock video not available, using the designed background):", str(e)[:150])
    return None


# ------------------------------------------------------------------ layers
# ---- platform safe zone (YouTube Shorts / Instagram Reels / Facebook Reels / TikTok-style app buttons) ----
# Right side = like/comment/share buttons, bottom = title + caption + music, top = search / "Reels" bar.
SAFE_L, SAFE_R = 70, 950          # everything important stays between these x values (right margin 130px)
SAFE_TOP, SAFE_BOTTOM = 200, 1470  # ... and between these y values
CX = (SAFE_L + SAFE_R) // 2        # centre of the safe area (510)


def build_layers(row, theme, matn, parts):
    """Returns dict of RGBA layers. parts = dict(chunks=[...], intro=str). All text stays inside the safe zone."""
    acc, txt, arc = theme["accent"], theme["text"], theme["arabic"]
    coll = COLLECTION_LABEL[row["collection"]]
    L = {}
    TW = SAFE_R - SAFE_L - 60          # usable text width inside a panel (820)

    # brand (always visible) - top, below the app's top bar
    b = new_layer()
    font, lines, lh = fit_text(CHANNEL_NAME.upper(), "Amiri-Bold.ttf", SAFE_R - SAFE_L, 80, 58, 34, gap=1.2)
    draw_block(b, lines[:1], font, 70, (SAFE_L, SAFE_TOP, SAFE_R, SAFE_TOP + 80), acc)
    ornament(b, CX, SAFE_TOP + 112, acc, 16)
    draw_block(b, [f"{coll}  \u2022  Hadith {row['ref_number']}"], load_font("Amiri-Regular.ttf", 38), 50,
               (SAFE_L, SAFE_TOP + 140, SAFE_R, SAFE_TOP + 190), tuple(int(c * 0.85) for c in txt), shadow=False)
    L["brand"] = b

    # hook (centre of the screen)
    hk = new_layer()
    font, lines, lh = fit_text(row["hook"], "Amiri-Bold.ttf", TW, 480, 112, 64)
    ornament(hk, CX, 650, acc, 26)
    draw_block(hk, lines, font, lh, (SAFE_L + 30, 700, SAFE_R - 30, 1180), txt)
    L["hook"] = hk

    # Arabic (stays on screen while the hadith is read)
    has_ar = bool(matn)
    if has_ar:
        ab = new_layer()
        glass(ab, (SAFE_L, 430, SAFE_R, 900), acc)
        font, lines, lh = fit_text(matn, "Amiri-Regular.ttf", TW, 400, 90, 40, arabic=True)
        draw_block(ab, lines, font, lh, (SAFE_L + 30, 445, SAFE_R - 30, 885), arc, arabic=True)
        L["arabic"] = ab

    # English area
    ey0, ey1 = (940, SAFE_BOTTOM) if has_ar else (520, 1380)

    def eng_layer(text, max_size=76, min_size=44):
        el = new_layer()
        glass(el, (SAFE_L, ey0, SAFE_R, ey1), acc)
        font, lines, lh = fit_text(text, "Amiri-Regular.ttf", TW, (ey1 - ey0) - 80, max_size, min_size)
        draw_block(el, lines, font, lh, (SAFE_L + 30, ey0 + 15, SAFE_R - 30, ey1 - 15), txt)
        return el

    if parts["intro"]:
        L["intro"] = eng_layer(parts["intro"], 70, 44)
    for i, c in enumerate(parts["chunks"]):
        L[f"chunk{i}"] = eng_layer(c)

    # takeaway (optional)
    if row.get("takeaway"):
        t = new_layer()
        draw_block(t, ["KEY LESSON"], load_font("Amiri-Bold.ttf", 54), 70, (SAFE_L, 520, SAFE_R, 600), acc)
        ornament(t, CX, 650, acc, 20)
        glass(t, (SAFE_L, 700, SAFE_R, 1200), acc)
        font, lines, lh = fit_text(row["takeaway"], "Amiri-Bold.ttf", TW, 400, 90, 52)
        draw_block(t, lines, font, lh, (SAFE_L + 30, 715, SAFE_R - 30, 1185), txt)
        L["takeaway"] = t

    # reference + call to action
    r = new_layer()
    glass(r, (SAFE_L, 450, SAFE_R, 1390), acc)
    draw_block(r, ["SOURCE"], load_font("Amiri-Regular.ttf", 46), 60, (SAFE_L, 505, SAFE_R, 575), acc, shadow=False)
    font, lines, lh = fit_text(coll.upper(), "Amiri-Bold.ttf", TW, 100, 60, 40)
    draw_block(r, lines, font, lh, (SAFE_L + 30, 590, SAFE_R - 30, 690), txt)
    font, lines, lh = fit_text(f"Hadith No. {row['ref_number']}", "Amiri-Bold.ttf", TW, 130, 100, 56)
    draw_block(r, lines, font, lh, (SAFE_L + 30, 710, SAFE_R - 30, 850), acc)
    font, lines, lh = fit_text(f"Narrated by {row['narrator']} (RA)", "Amiri-Regular.ttf", TW, 70, 46, 30)
    draw_block(r, lines, font, lh, (SAFE_L + 30, 870, SAFE_R - 30, 945), txt, shadow=False)
    ornament(r, CX, 1015, acc, 20)
    font, lines, lh = fit_text("Follow for a new authentic hadith every day", "Amiri-Bold.ttf", TW, 200, 60, 40)
    draw_block(r, lines, font, lh, (SAFE_L + 30, 1060, SAFE_R - 30, 1250), txt)
    draw_block(r, ["Like  \u2022  Share  \u2022  Save"], load_font("Amiri-Regular.ttf", 44), 60, (SAFE_L, 1275, SAFE_R, 1345), acc, shadow=False)
    L["reference"] = r
    return L


def crop_layer(img):
    bbox = img.getchannel("A").getbbox()
    if not bbox:
        bbox = (0, 0, 2, 2)
    return img.crop(bbox), bbox[0], bbox[1]


# ------------------------------------------------------------------ audio
def wav_samples(path):
    with wave.open(str(path), "rb") as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16), w.getframerate()


SR = 44100


def silence(sec):
    return np.zeros(int(sec * SR), dtype=np.int16)


async def _tts(text, out):
    import edge_tts
    await edge_tts.Communicate(text, EDGE_VOICE, rate=EDGE_RATE, pitch=EDGE_PITCH).save(str(out))


def _to_44k(raw_wav, out_wav):
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_wav), "-ar", str(SR), "-ac", "1", "-sample_fmt", "s16", str(out_wav)])


def synth_kokoro(text, work, name):
    samples, sr = vc.kokoro_synth(text)
    pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
    raw = work / f"{name}_raw.wav"
    with wave.open(str(raw), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(pcm.tobytes())
    wav = work / f"{name}.wav"
    _to_44k(raw, wav)
    return wav_samples(wav)[0]


def synth_edge(text, work, name):
    mp3 = work / f"{name}.mp3"
    last = None
    for i in range(4):
        try:
            asyncio.run(_tts(text, mp3))
            if mp3.exists() and mp3.stat().st_size > 1000:
                break
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(3 * (i + 1))
    else:
        raise RuntimeError(f"Edge voice failed ({last})")
    wav = work / f"{name}.wav"
    _to_44k(mp3, wav)
    return wav_samples(wav)[0]


_cur_engine = None


def _radi_text(text, engine):
    """[[RADI:him]] -> 'Radiyallahu anhu' (spoken in Devanagari for the Hindi voice so it is read correctly)."""
    use_dev = engine == "edge" and EDGE_VOICE.startswith("hi-")
    table = RADI_DEVANAGARI if use_dev else RADI_LATIN
    return re.sub(r"\[\[RADI:(\w+)\]\]", lambda m: table[m.group(1)], text)


def synth(text, work, name, no_voice):
    """Returns int16 samples at 44.1kHz. One engine per video; backup engine only if the very first line fails."""
    global _cur_engine
    if _cur_engine is None:
        _cur_engine = ENGINE
    text = speech_text(text)
    if no_voice:
        return silence(max(1.2, len(re.sub(r"\[\[RADI:\w+\]\]", "radiyallahu anhu", text).split()) / 2.7))
    fn = {"edge": synth_edge, "kokoro": synth_kokoro}
    try:
        return fn[_cur_engine](_radi_text(edge_respell(text) if _cur_engine == "edge" else text, _cur_engine), work, name)
    except Exception as e:  # noqa: BLE001
        if name != "hook":
            raise
        alt = "kokoro" if _cur_engine == "edge" else "edge"
        log(f"  {_cur_engine} voice failed ({str(e)[:120]}), using {alt} for this video")
        _cur_engine = alt
        return fn[alt](_radi_text(edge_respell(text) if alt == "edge" else text, alt), work, name)


def make_script(row):
    """Everything the voice says, in order. (Narrator name appears only on the end card, not at the start.)"""
    narrative = row.get("narrative", "") == "1"
    return dict(
        hook=row["hook"],
        intro=None if narrative else f"The Prophet {PBUH} said:",
        chunks=chunk_text(row["simple"]),
        takeaway=("Remember this: " + row["takeaway"]) if row.get("takeaway") else None,
        ref=f"Source: {COLLECTION_LABEL[row['collection']]}, hadith number {vc.say_number(row['ref_number'])}. Follow for a new hadith, every day!",
    )


def _end_punct(t):
    """Every line must end with punctuation, otherwise one-take reading runs the lines together."""
    t = t.rstrip()
    return t if t and t[-1] in ".!?:;" else t + "."


def segments_of(sc):
    segs = [("hook", sc["hook"])]
    if sc["intro"]:
        segs.append(("intro", sc["intro"]))
    for i, c in enumerate(sc["chunks"]):
        segs.append((f"chunk{i}", c))
    if sc["takeaway"]:
        segs.append(("takeaway", sc["takeaway"]))
    segs.append(("reference", sc["ref"]))
    return segs


async def _edge_stream(text, out_mp3):
    """One single take; returns [(seconds, text), ...] boundary events from the server."""
    import edge_tts
    try:
        comm = edge_tts.Communicate(text, EDGE_VOICE, rate=EDGE_RATE, pitch=EDGE_PITCH, boundary="WordBoundary")
    except TypeError:
        comm = edge_tts.Communicate(text, EDGE_VOICE, rate=EDGE_RATE, pitch=EDGE_PITCH)
    events = []
    with open(out_mp3, "wb") as f:
        async for ch in comm.stream():
            if ch["type"] == "audio":
                f.write(ch["data"])
            elif ch["type"] in ("WordBoundary", "SentenceBoundary"):
                events.append((ch["offset"] / 1e7, ch["text"]))
    return events


def synth_continuous(sc, work):
    """Natural one-take reading (no 'child reading line by line' feel). Returns (samples, T) or None."""
    import bisect
    segs = segments_of(sc)
    parts = [_end_punct(edge_respell(speech_text(t))) for _, t in segs]
    full = " ".join(parts)
    starts, p = [], 0
    for t in parts:
        starts.append(p)
        p += len(t) + 1
    mp3 = work / "all.mp3"
    events = None
    for i in range(3):
        try:
            events = asyncio.run(_edge_stream(full, mp3))
            if mp3.exists() and mp3.stat().st_size > 1000 and events:
                break
        except Exception as e:  # noqa: BLE001
            log("  one-take voice attempt failed:", str(e)[:120])
        time.sleep(3 * (i + 1))
    else:
        return None
    wav = work / "all.wav"
    _to_44k(mp3, wav)
    samples = wav_samples(wav)[0]
    pos_t, cur = [], 0
    for t, txt in events:
        txt = txt.strip()
        if not txt:
            continue
        k = full.find(txt, cur)
        if k < 0:
            continue
        pos_t.append((k, t))
        cur = k + len(txt)
    if len(pos_t) < 2:
        return None
    ks = [k for k, _ in pos_t]
    times = []
    for st in starts:
        j = bisect.bisect_left(ks, st)
        if j >= len(pos_t):
            return None
        times.append(pos_t[j][1])
    if any(b <= a for a, b in zip(times, times[1:])):
        return None
    dur = len(samples) / SR
    T = {}
    for i, (n, _) in enumerate(segs):
        T[n] = (times[i], times[i + 1] if i + 1 < len(segs) else dur)
    return samples, T


# ------------------------------------------------------------------ one video
def make_video(row, outdir, no_voice=False):
    global _cur_engine
    _cur_engine = None
    idx = int(row["id"])
    theme = THEMES[(idx - 1) % len(THEMES)]
    coll = row["collection"]
    work = outdir / "_work"
    work.mkdir(parents=True, exist_ok=True)

    # 1) exact text from the database + safety check
    en, ar_full = fetch_hadith(coll, row["api_number"])
    if row.get("check") and row["check"].lower() not in en.lower():
        raise RuntimeError(f"SAFETY CHECK FAILED for id {idx}: database text does not contain '{row['check']}'. Video NOT made.")
    matn = arabic_matn(ar_full) if str(row.get("arabic", "1")) != "0" else None

    narrator = row["narrator"]
    sc = make_script(row)
    chunks = sc["chunks"]
    parts = dict(intro=sc["intro"], chunks=chunks)

    # 2) voice + timeline
    T = {}
    one_take = None
    if not no_voice and ENGINE == "edge":
        one_take = synth_continuous(sc, work)
    if one_take:
        samples, T0 = one_take
        lead = 0.5
        T = {k: (a + lead, b + lead) for k, (a, b) in T0.items()}
        audio = np.concatenate([silence(lead), samples, silence(0.9)])
        total = len(audio) / SR
        log("  voice: one natural take")
    else:
        pieces, t = [], 0.0

        def add(samples):
            nonlocal t
            pieces.append(samples)
            t0 = t
            t += len(samples) / SR
            return t0, t

        add(silence(0.4))
        T["hook"] = add(synth(sc["hook"], work, "hook", no_voice)); add(silence(0.3))
        if sc["intro"]:
            T["intro"] = add(synth(sc["intro"], work, "intro", no_voice)); add(silence(0.15))
        for i, c in enumerate(chunks):
            T[f"chunk{i}"] = add(synth(c, work, f"c{i}", no_voice)); add(silence(0.15))
        add(silence(0.1))
        if sc["takeaway"]:
            T["takeaway"] = add(synth(sc["takeaway"], work, "take", no_voice)); add(silence(0.3))
        T["reference"] = add(synth(sc["ref"], work, "ref", no_voice)); add(silence(0.8))
        total = t
        audio = np.concatenate(pieces)
    voice_wav = work / "voice.wav"
    with wave.open(str(voice_wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(audio.tobytes())
    if not no_voice:
        mastered = work / "voice_master.wav"
        vc.master(voice_wav, mastered)
        voice_wav = mastered

    # 3) visuals
    layers = build_layers(row, theme, matn, parts)
    bg = make_bg(theme)
    bg_path = work / "bg.png"
    bg.save(bg_path)

    # when each layer is visible: (start, end)
    last_chunk = f"chunk{len(chunks) - 1}"
    vis = []
    vis.append(("brand", 0.0, total))
    vis.append(("hook", 0.15, T["hook"][1] + 0.45))
    first = T["intro"][0] if "intro" in T else T["chunk0"][0]
    body_start, body_end = first - 0.1, T[last_chunk][1] + 0.5
    if "arabic" in layers:
        vis.append(("arabic", body_start, body_end))
    if "intro" in T:
        vis.append(("intro", T["intro"][0] - 0.1, T["intro"][1] + 0.3))
    for i in range(len(chunks)):
        a, b = T[f"chunk{i}"]
        vis.append((f"chunk{i}", a - 0.1, b + 0.3))
    if "takeaway" in T:
        vis.append(("takeaway", T["takeaway"][0] - 0.15, T["takeaway"][1] + 0.5))
    vis.append(("reference", T["reference"][0] - 0.15, total))

    glow = ",eq=brightness='0.03*sin(2*PI*t/6)':eval=frame" if EFFECTS else ""
    stock = fetch_stock_bg(idx)
    if stock:
        shade = bg.convert("RGBA")
        shade.putalpha(150)
        layers["shade"] = shade
        vis.insert(0, ("shade", 0.0, total))
        inputs = [str(stock)]
        filt = [f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps={FPS},eq=brightness=-0.10:saturation=0.9,format=yuv420p{glow}[bg]"]
    else:
        inputs = [str(bg_path)]
        filt = [f"[0:v]scale=w='trunc({W}*(1+0.06*t/{total:.2f})/2)*2':h='trunc({H}*(1+0.06*t/{total:.2f})/2)*2':eval=frame,crop={W}:{H},format=yuv420p{glow}[bg]"]
    prev = "bg"
    n = 0
    rise = ("hook", "intro", "takeaway", "reference")

    def add_layer(name, s0, e0):
        nonlocal prev, n
        img, x, y = crop_layer(layers[name])
        p = work / f"L_{name}.png"
        img.save(p)
        inputs.append(str(p))
        n += 1
        d_in = 0.30 if s0 > 0.05 else 0.01
        filt.append(f"[{n}:v]format=rgba,fade=t=in:st={max(s0, 0):.2f}:d={d_in}:alpha=1,fade=t=out:st={max(e0 - 0.30, 0):.2f}:d=0.30:alpha=1[L{n}]")
        if name.startswith("chunk") or name in rise:
            ypos = f"'{y}+36*max(0,1-(t-{max(s0, 0):.2f})/0.5)'"
        else:
            ypos = str(y)
        filt.append(f"[{prev}][L{n}]overlay={x}:{ypos}:format=auto[o{n}]")
        prev = f"o{n}"

    def add_fx():
        """Floating light particles (2 depth layers) + swaying light rays."""
        nonlocal prev, n
        acc = theme["accent"]
        rp, pa, pb = work / "fx_rays.png", work / "fx_pa.png", work / "fx_pb.png"
        fx.make_rays(acc).save(rp)
        fx.make_particles(acc, idx * 7 + 1, 75, 2, 6, 150).save(pa)
        fx.make_particles(acc, idx * 7 + 2, 24, 5, 11, 105).save(pb)
        for path, xe, ye in ((rp, "'-110+70*sin(t/2.4)'", "0"),
                             (pa, "0", f"'-mod(t*42,{H})'"),
                             (pb, "0", f"'-mod(t*95,{H})'")):
            inputs.append(str(path))
            n += 1
            filt.append(f"[{n}:v]format=rgba[F{n}]")
            filt.append(f"[{prev}][F{n}]overlay=x={xe}:y={ye}:format=auto[o{n}]")
            prev = f"o{n}"

    for name, s0, e0 in [v for v in vis if v[0] == "shade"]:
        add_layer(name, s0, e0)
    if EFFECTS:
        add_fx()
    for name, s0, e0 in [v for v in vis if v[0] != "shade"]:
        add_layer(name, s0, e0)
    filt.append(f"[{prev}]format=yuv420p[vout]")

    sfx_times = [T["hook"][0], first, T["reference"][0]] + ([T["takeaway"][0]] if "takeaway" in T else [])
    final_audio = fx.mix_audio(voice_wav, total, sfx_times, work / "final_audio.wav",
                               music_path=ROOT / "assets" / "music.mp3", ambient=AMBIENT, sfx=SFX)
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for k, p in enumerate(inputs):
        if k == 0 and stock:
            cmd += ["-stream_loop", "-1", "-t", f"{total:.2f}", "-i", p]
        else:
            cmd += ["-framerate", str(FPS), "-loop", "1", "-t", f"{total:.2f}", "-i", p]
    cmd += ["-i", str(final_audio)]
    amap = f"{len(inputs)}:a"
    video = outdir / "video.mp4"
    cmd += ["-filter_complex", ";".join(filt), "-map", "[vout]", "-map", amap,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "160k", "-t", f"{total:.2f}", "-movflags", "+faststart", str(video)]
    log(f"  rendering {total:.1f}s video ...")
    run(cmd)

    # 4) cover image + caption
    cover = bg.copy().convert("RGBA")
    for name in ("brand", "hook"):
        cover.alpha_composite(layers[name])
    cover.convert("RGB").save(outdir / "cover.jpg", quality=92)

    coll_label = COLLECTION_LABEL[coll]
    tags = "#hadith #dailyhadith #sunnah #islam #prophetmuhammad #" + ("sahihbukhari" if coll == "bukhari" else "sahihmuslim") + " #islamicreminder #muslim #shorts"
    title = f"{row['hook']} | Hadith of the Day #shorts"
    caption = (
        f"{title}\n\n"
        f"{row['hook']}\n\n"
        f"\u201c{row['simple']}\u201d\n\n"
        f"\U0001F4D6 Source: {coll_label}, Hadith {row['ref_number']}\n"
        f"Narrated by {narrator} (RA)\n\n"
        + (f"\u2728 Lesson: {row['takeaway']}\n\n" if row.get("takeaway") else "") +
        f"Follow for a new authentic hadith every day (Sahih al-Bukhari & Sahih Muslim only).\n\n"
        f"{tags}\n"
    )
    (outdir / "caption.txt").write_text(caption, encoding="utf-8")
    shutil.rmtree(work, ignore_errors=True)
    return video



def write_scripts(rows):
    lines = []
    for row in rows:
        sc = make_script(row)
        en, ar_full = fetch_hadith(row["collection"], row["api_number"])
        lines.append("=" * 70)
        lines.append(f"#{row['id']}  {COLLECTION_LABEL[row['collection']]} {row['ref_number']}   (narrator on end card: {row['narrator']} (RA))")
        lines.append("=" * 70)
        lines.append("ARABIC ON SCREEN:  " + (arabic_matn(ar_full) or "-"))
        lines.append("")
        lines.append("VOICE SAYS, IN ORDER:")
        n = 1
        for key in ("hook", "intro"):
            if sc[key]:
                lines.append(f"  {n}. {speech_text(sc[key])}"); n += 1
        for c in sc["chunks"]:
            lines.append(f"  {n}. {speech_text(c)}"); n += 1
        if sc['takeaway']:
            lines.append(f"  {n}. {speech_text(sc['takeaway'])}"); n += 1
        lines.append(f"  {n}. {speech_text(sc['ref'])}")
        lines.append("")
        lines.append("DATABASE ENGLISH (for checking): " + re.sub(r"\s+", " ", en)[:600])
        lines.append("")
    text = "\n".join(lines)
    (ROOT / "scripts.txt").write_text(text, encoding="utf-8")
    print(text)

# ------------------------------------------------------------------ main
def load_queue():
    with open(QUEUE, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=3)
    ap.add_argument("--id", type=int, help="make one specific queue id")
    ap.add_argument("--no-voice", action="store_true", help="silent test render")
    ap.add_argument("--dry", action="store_true", help="do not advance state.json")
    ap.add_argument("--script", action="store_true", help="only print/write the scripts (no video)")
    ap.add_argument("--auto", action="store_true", help="walk through the WHOLE Bukhari + Muslim automatically (see autoqueue.py)")
    a = ap.parse_args()

    for tool in ("ffmpeg",):
        if not shutil.which(tool):
            sys.exit("ffmpeg is not installed. See README step 1.")
    ensure_fonts()
    rows = load_queue()
    if a.script:
        write_scripts([r for r in rows if not a.id or int(r["id"]) == a.id])
        return
    state = json.loads(STATE.read_text()) if STATE.exists() else {"next": 0}

    new_auto_state = None
    manual_used = 0
    if a.auto:
        import autoqueue
        todo, new_auto_state = autoqueue.next_rows(a.count)
        if len(todo) < a.count:
            log("AI helper unavailable/skipped some -> filling with hand-checked hadith from queue.csv")
            extra = [rows[(state["next"] + i) % len(rows)] for i in range(a.count - len(todo))]
            todo += extra
            manual_used = len(extra)
        if not todo:
            sys.exit("auto queue produced no hadith today")
    elif a.id:
        todo = [r for r in rows if int(r["id"]) == a.id]
        if not todo:
            sys.exit(f"id {a.id} not found in queue.csv")
    else:
        todo = [rows[(state["next"] + i) % len(rows)] for i in range(a.count)]

    today = datetime.date.today().isoformat()
    made = []
    for n, row in enumerate(todo, 1):
        outdir = OUT / today / f"{n:02d}_{row['collection']}_{row['ref_number']}"
        outdir.mkdir(parents=True, exist_ok=True)
        log(f"[{n}/{len(todo)}] id {row['id']}: {COLLECTION_LABEL[row['collection']]} {row['ref_number']} - {row['hook']}")
        made.append(make_video(row, outdir, a.no_voice))

    if a.auto and not a.dry:
        autoqueue.save_state(new_auto_state)
        if manual_used:
            state["next"] = (state["next"] + manual_used) % len(rows)
            STATE.write_text(json.dumps(state))
    elif not a.id and not a.dry:
        state["next"] = (state["next"] + len(todo)) % len(rows)
        STATE.write_text(json.dumps(state))
    log("\nDone. Videos are in:", OUT / today)


if __name__ == "__main__":
    main()
