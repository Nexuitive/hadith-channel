"""
Compares FREE American voices (energetic one-take delivery + studio processing).
Run: GitHub -> Actions -> "Voice samples" -> Run workflow -> download artifact "voice-samples".
"""
import asyncio
import pathlib
import subprocess

import edge_tts

OUT = pathlib.Path("voice-samples")
OUT.mkdir(exist_ok=True)

# Arabic words are respelled for the voice only (same as the video pipeline)
TEXT = ("Who is truly strong? The Prophet, peace be upon him, said: "
        "The strong person is not the one who overpowers others. "
        "The strong person is the one who controls himself when he is angry. "
        "Remember this: Real strength is self-control. "
        "Source: Saheeh al Bukhaaree, hadeeth number six, one, one, four. "
        "Be gentle, O Aaeesha. Learn the Kuraan and teach it. "
        "Follow for a new hadeeth, every day!")

VOICES = [
    "en-US-ChristopherNeural",
    "en-US-GuyNeural",
    "en-US-AndrewMultilingualNeural",
    "en-US-BrianMultilingualNeural",
    "en-US-AndrewNeural",
    "en-US-EricNeural",
]

MASTER = ("highpass=f=70,equalizer=f=110:t=q:w=1.0:g=3.5,equalizer=f=250:t=q:w=1.2:g=-1.5,"
          "equalizer=f=3200:t=q:w=1.1:g=3.5,equalizer=f=9000:t=q:w=1.0:g=1.5,"
          "acompressor=threshold=-23dB:ratio=4:attack=5:release=110:makeup=5,"
          "aecho=0.85:0.9:48|110:0.16|0.09,alimiter=limit=0.93,loudnorm=I=-14:TP=-1.5:LRA=7")


async def main():
    for v in VOICES:
        raw = OUT / f"raw_{v}.mp3"
        final = OUT / f"AMERICAN__{v}.mp3"
        try:
            await edge_tts.Communicate(TEXT, v, rate="+8%", pitch="+0Hz").save(str(raw))
            r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-af", MASTER,
                                "-ar", "44100", "-b:a", "160k", str(final)], capture_output=True, text=True)
            if r.returncode == 0:
                raw.unlink()
            print("OK  ", final.name)
        except Exception as e:  # noqa: BLE001
            print("FAIL", v, "->", str(e)[:200])


asyncio.run(main())
