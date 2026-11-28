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
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

ROOT = Path(__file__).resolve().parent
FONTS = ROOT / "assets" / "fonts"
CACHE = ROOT / ".cache"
OUT = ROOT / "output"
STATE = ROOT / "state.json"
QUEUE = ROOT / "queue.csv"

# ------------------------------------------------------------------ settings
CHANNEL_NAME = "Daily Hadith"          # <- change to your page name
VOICE = "en-GB-RyanNeural"             # other good ones: en-US-GuyNeural, en-US-AndrewNeural
VOICE_RATE = "-6%"                     # slightly slower = calmer
W, H, FPS = 1080, 1920, 30
API = "https://raw.githubusercontent.com/fawazahmed0/hadith-api/1/editions"
FONT_URLS = {
    "Amiri-Regular.ttf": "https://raw.githubusercontent.com/google/fonts/main/ofl/amiri/Amiri-Regular.ttf",
    "Amiri-Bold.ttf": "https://raw.githubusercontent.com/google/fonts/main/ofl/amiri/Amiri-Bold.ttf",
}
COLLECTION_LABEL = {"bukhari": "Sahih al-Bukhari", "muslim": "Sahih Muslim"}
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
    return s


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

    # double border frame
    fd = ImageDraw.Draw(img)
    fd.rounded_rectangle((34, 34, W - 34, H - 34), radius=40, outline=theme["accent"] + (150,), width=3)
    fd.rounded_rectangle((52, 52, W - 52, H - 52), radius=30, outline=theme["accent"] + (70,), width=1)
    return img.convert("RGB")


# ------------------------------------------------------------------ layers
def build_layers(row, theme, matn, parts):
    """Returns dict of RGBA layers. parts = dict(chunks=[...], intro=str)."""
    acc, txt, arc = theme["accent"], theme["text"], theme["arabic"]
    coll = COLLECTION_LABEL[row["collection"]]
    L = {}

    # brand (always visible)
    b = new_layer()
    f = load_font("Amiri-Bold.ttf", 58)
    draw_block(b, [CHANNEL_NAME.upper()], f, 70, (60, 90, W - 60, 170), acc)
    ornament(b, W // 2, 205, acc, 16)
    f2 = load_font("Amiri-Regular.ttf", 38)
    draw_block(b, [f"{coll}  \u2022  Hadith {row['ref_number']}"], f2, 50, (60, H - 150, W - 60, H - 90), tuple(int(c * 0.85) for c in txt), shadow=False)
    L["brand"] = b

    # hook
    hk = new_layer()
    font, lines, lh = fit_text(row["hook"], "Amiri-Bold.ttf", 880, 560, 118, 64)
    ornament(hk, W // 2, 640, acc, 26)
    draw_block(hk, lines, font, lh, (90, 700, W - 90, 1260), txt)
    L["hook"] = hk

    # Arabic + narrator (stay on screen while the hadith is read)
    has_ar = bool(matn)
    if has_ar:
        ab = new_layer()
        glass(ab, (60, 290, W - 60, 840), acc)
        font, lines, lh = fit_text(matn, "Amiri-Regular.ttf", 880, 470, 92, 40, arabic=True)
        draw_block(ab, lines, font, lh, (100, 310, W - 100, 820), arc, arabic=True)
        L["arabic"] = ab
    nb = new_layer()
    ny = 872 if has_ar else 380
    fn = load_font("Amiri-Regular.ttf", 44)
    draw_block(nb, [f"Narrated by {row['narrator']} (RA)"], fn, 60, (60, ny, W - 60, ny + 60), acc, shadow=False)
    L["narrator"] = nb

    # English area
    ey0, ey1 = (950, 1580) if has_ar else (460, 1400)
    def eng_layer(text, max_size=78, min_size=44):
        el = new_layer()
        glass(el, (60, ey0, W - 60, ey1), acc)
        font, lines, lh = fit_text(text, "Amiri-Regular.ttf", 860, (ey1 - ey0) - 90, max_size, min_size)
        draw_block(el, lines, font, lh, (100, ey0 + 20, W - 100, ey1 - 20), txt)
        return el
    L["intro"] = eng_layer(parts["intro"], 70, 44)
    for i, c in enumerate(parts["chunks"]):
        L[f"chunk{i}"] = eng_layer(c)

    # takeaway
    t = new_layer()
    fl = load_font("Amiri-Bold.ttf", 54)
    draw_block(t, ["KEY LESSON"], fl, 70, (60, 560, W - 60, 640), acc)
    ornament(t, W // 2, 690, acc, 20)
    glass(t, (60, 740, W - 60, 1260), acc)
    font, lines, lh = fit_text(row["takeaway"], "Amiri-Bold.ttf", 860, 420, 92, 52)
    draw_block(t, lines, font, lh, (100, 760, W - 100, 1240), txt)
    L["takeaway"] = t

    # reference + call to action
    r = new_layer()
    glass(r, (60, 520, W - 60, 1400), acc)
    fr = load_font("Amiri-Bold.ttf", 60)
    draw_block(r, ["SOURCE"], load_font("Amiri-Regular.ttf", 46), 60, (60, 570, W - 60, 640), acc, shadow=False)
    draw_block(r, [coll.upper()], fr, 80, (80, 660, W - 80, 760), txt)
    draw_block(r, [f"Hadith No. {row['ref_number']}"], load_font("Amiri-Bold.ttf", 104), 120, (80, 780, W - 80, 920), acc)
    draw_block(r, [f"Narrated by {row['narrator']} (RA)"], load_font("Amiri-Regular.ttf", 48), 64, (80, 940, W - 80, 1010), txt, shadow=False)
    ornament(r, W // 2, 1085, acc, 20)
    font, lines, lh = fit_text("Follow for a new authentic hadith every day", "Amiri-Bold.ttf", 820, 200, 62, 40)
    draw_block(r, lines, font, lh, (100, 1120, W - 100, 1310), txt)
    draw_block(r, ["Like  \u2022  Share  \u2022  Save"], load_font("Amiri-Regular.ttf", 44), 60, (80, 1320, W - 80, 1380), acc, shadow=False)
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
    await edge_tts.Communicate(text, VOICE, rate=VOICE_RATE).save(str(out))


def synth(text, work, name, no_voice):
    """Returns int16 samples at 44.1kHz for the spoken text."""
    text = speech_text(text)
    if no_voice:
        secs = max(1.2, len(text.split()) / 2.7)
        return silence(secs)
    mp3 = work / f"{name}.mp3"
    wav = work / f"{name}.wav"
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
        raise RuntimeError(f"Voice generation failed ({last}). Try again, or run with --no-voice to test.")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp3), "-ar", str(SR), "-ac", "1", "-sample_fmt", "s16", str(wav)])
    s, sr = wav_samples(wav)
    assert sr == SR
    return s


# ------------------------------------------------------------------ one video
def make_video(row, outdir, no_voice=False):
    idx = int(row["id"])
    theme = THEMES[(idx - 1) % len(THEMES)]
    coll = row["collection"]
    work = outdir / "_work"
    work.mkdir(parents=True, exist_ok=True)

    # 1) exact text from the database + safety check
    en, ar_full = fetch_hadith(coll, row["api_number"])
    if row["check"].lower() not in en.lower():
        raise RuntimeError(f"SAFETY CHECK FAILED for id {idx}: database text does not contain '{row['check']}'. Video NOT made.")
    matn = arabic_matn(ar_full)

    narrator = row["narrator"]
    rad = "may Allah be pleased with her" if narrator in FEMALE else (
        "may Allah be pleased with them both" if narrator in BOTH else "may Allah be pleased with him")
    narrative = row.get("narrative", "") == "1"
    intro_speech = f"Narrated {narrator}, {rad}." + ("" if narrative else f" The Prophet {PBUH} said:")
    intro_show = f"Narrated by {narrator} (RA)" if narrative else f"The Prophet {PBUH} said:"
    chunks = chunk_text(row["simple"])
    parts = dict(intro=intro_show, chunks=chunks)

    # 2) voice + timeline
    pieces, t, T = [], 0.0, {}

    def add(samples):
        nonlocal t
        pieces.append(samples)
        t0 = t
        t += len(samples) / SR
        return t0, t

    add(silence(0.5))
    T["hook"] = add(synth(row["hook"], work, "hook", no_voice)); add(silence(0.55))
    T["intro"] = add(synth(intro_speech, work, "intro", no_voice)); add(silence(0.35))
    for i, c in enumerate(chunks):
        T[f"chunk{i}"] = add(synth(c, work, f"c{i}", no_voice)); add(silence(0.35))
    add(silence(0.25))
    T["takeaway"] = add(synth("The lesson: " + row["takeaway"], work, "take", no_voice)); add(silence(0.5))
    ref_say = f"Reference: {COLLECTION_LABEL[coll]}, hadith number {row['ref_number']}. Follow for a new hadith every day."
    T["reference"] = add(synth(ref_say, work, "ref", no_voice)); add(silence(0.9))
    total = t
    audio = np.concatenate(pieces)
    voice_wav = work / "voice.wav"
    with wave.open(str(voice_wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(audio.tobytes())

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
    body_start, body_end = T["intro"][0] - 0.1, T[last_chunk][1] + 0.5
    if "arabic" in layers:
        vis.append(("arabic", body_start, body_end))
    vis.append(("narrator", body_start, body_end))
    vis.append(("intro", T["intro"][0] - 0.1, T["intro"][1] + 0.3))
    for i in range(len(chunks)):
        a, b = T[f"chunk{i}"]
        vis.append((f"chunk{i}", a - 0.1, b + 0.3))
    vis.append(("takeaway", T["takeaway"][0] - 0.15, T["takeaway"][1] + 0.5))
    vis.append(("reference", T["reference"][0] - 0.15, total))

    # bar (progress)
    bar = Image.new("RGBA", (W, 12), theme["accent"] + (255,))
    bar_path = work / "bar.png"
    bar.save(bar_path)

    inputs = [str(bg_path)]
    filt = []
    zoom = f"[0:v]scale=w='trunc({W}*(1+0.06*t/{total:.2f})/2)*2':h='trunc({H}*(1+0.06*t/{total:.2f})/2)*2':eval=frame,crop={W}:{H},format=yuv420p[bg]"
    filt.append(zoom)
    prev = "bg"
    n = 0
    for name, s, e in vis:
        img, x, y = crop_layer(layers[name])
        p = work / f"L_{name}.png"
        img.save(p)
        inputs.append(str(p))
        n += 1
        d_in = 0.30 if s > 0.05 else 0.01
        filt.append(f"[{n}:v]format=rgba,fade=t=in:st={max(s, 0):.2f}:d={d_in}:alpha=1,fade=t=out:st={max(e - 0.30, 0):.2f}:d=0.30:alpha=1[L{n}]")
        filt.append(f"[{prev}][L{n}]overlay={x}:{y}:format=auto[o{n}]")
        prev = f"o{n}"
    inputs.append(str(bar_path))
    n += 1
    filt.append(f"[{n}:v]format=rgba[Lb]")
    filt.append(f"[{prev}][Lb]overlay=x='-w+w*t/{total:.2f}':y={H - 14}:format=auto[vout]")

    music = ROOT / "assets" / "music.mp3"
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for k, p in enumerate(inputs):
        cmd += ["-framerate", str(FPS), "-loop", "1", "-t", f"{total:.2f}", "-i", p]
    cmd += ["-i", str(voice_wav)]
    a_idx = len(inputs)
    if music.exists():
        cmd += ["-stream_loop", "-1", "-i", str(music)]
        filt.append(f"[{a_idx}:a]volume=1.0[va];[{a_idx + 1}:a]volume=0.10,atrim=0:{total:.2f}[ma];[va][ma]amix=inputs=2:duration=first:dropout_transition=0[aout]")
        amap = "[aout]"
    else:
        amap = f"{a_idx}:a"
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
        f"\u2728 Lesson: {row['takeaway']}\n\n"
        f"Follow for a new authentic hadith every day (Sahih al-Bukhari & Sahih Muslim only).\n\n"
        f"{tags}\n"
    )
    (outdir / "caption.txt").write_text(caption, encoding="utf-8")
    shutil.rmtree(work, ignore_errors=True)
    return video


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
    a = ap.parse_args()

    for tool in ("ffmpeg",):
        if not shutil.which(tool):
            sys.exit("ffmpeg is not installed. See README step 1.")
    ensure_fonts()
    rows = load_queue()
    state = json.loads(STATE.read_text()) if STATE.exists() else {"next": 0}

    if a.id:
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

    if not a.id and not a.dry:
        state["next"] = (state["next"] + len(todo)) % len(rows)
        STATE.write_text(json.dumps(state))
    log("\nDone. Videos are in:", OUT / today)


if __name__ == "__main__":
    main()
