"""
Compares FREE voices using the NEW energetic delivery (one natural take, faster pace, studio processing).
Run: GitHub -> Actions -> "Voice samples" -> Run workflow -> download artifact "voice-samples".
"""
import asyncio
import pathlib
import subprocess

import edge_tts

OUT = pathlib.Path("voice-samples")
OUT.mkdir(exist_ok=True)

TEXT = ("Who is truly strong? The Prophet, peace be upon him, said: "
        "The strong person is not the one who overpowers others. "
        "The strong person is the one who controls himself when he is angry. "
        "Remember this: Real strength is self-control. "
        "Source: Sahih al-Bukhari, hadith number six, one, one, four. "
        "Follow for a new hadith, every day!")

VOICES = [
    "hi-IN-MadhurNeural",
    "en-IN-PrabhatNeural",
    "en-US-ChristopherNeural",
    "en-US-AndrewMultilingualNeural",
    "en-US-BrianMultilingualNeural",
    "en-US-GuyNeural",
    "en-GB-RyanNeural",
    "en-AU-WilliamMultilingualNeural",
]

MASTER = ("highpass=f=70,equalizer=f=110:t=q:w=1.0:g=3.5,equalizer=f=250:t=q:w=1.2:g=-1.5,"
          "equalizer=f=3200:t=q:w=1.1:g=3.5,equalizer=f=9000:t=q:w=1.0:g=1.5,"
          "acompressor=threshold=-23dB:ratio=4:attack=5:release=110:makeup=5,"
          "aecho=0.85:0.9:48|110:0.16|0.09,alimiter=limit=0.93,loudnorm=I=-14:TP=-1.5:LRA=7")


async def main():
    for v in VOICES:
        raw = OUT / f"raw_{v}.mp3"
        final = OUT / f"ENERGETIC__{v}.mp3"
        try:
            await edge_tts.Communicate(TEXT, v, rate="+8%", pitch="-2Hz").save(str(raw))
            r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-af", MASTER,
                                "-ar", "44100", "-b:a", "160k", str(final)], capture_output=True, text=True)
            if r.returncode == 0:
                raw.unlink()
            print("OK  ", final.name)
        except Exception as e:  # noqa: BLE001
            print("FAIL", v, "->", str(e)[:200])


asyncio.run(main())
