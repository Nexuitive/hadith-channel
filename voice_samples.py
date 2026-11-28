"""
Makes sample voice-overs with FREE Microsoft neural voices (edge-tts) so you can listen and choose.
Same hadith in every voice. Run it from GitHub: Actions -> "Voice samples" -> Run workflow.
"""
import asyncio
import pathlib

import edge_tts

OUT = pathlib.Path("voice-samples")
OUT.mkdir(exist_ok=True)

EN = ("Narrated Abu Huraira, may Allah be pleased with him. The Prophet, peace be upon him, said: "
      "The strong person is not the one who overpowers others. "
      "The strong person is the one who controls himself when he is angry. "
      "Reference: Sahih al-Bukhari, hadith number 6114.")

UR = ("ابو ہریرہ رضی اللہ عنہ سے روایت ہے کہ رسول اللہ صلی اللہ علیہ وسلم نے فرمایا: "
      "طاقتور وہ نہیں جو لوگوں کو پچھاڑ دے، بلکہ طاقتور وہ ہے جو غصے کے وقت اپنے آپ پر قابو رکھے۔ "
      "حوالہ: صحیح بخاری، حدیث نمبر 6114۔")

# (voice, text, label)
JOBS = [
    ("en-IN-PrabhatNeural", EN, "English_IndianAccent_male"),
    ("hi-IN-MadhurNeural", EN, "English_read_by_Hindi_voice_male"),
    ("en-US-ChristopherNeural", EN, "English_US_deep_male"),
    ("en-GB-RyanNeural", EN, "English_UK_male"),
    ("en-US-AndrewMultilingualNeural", EN, "English_US_warm_male"),
    ("ur-PK-AsadNeural", UR, "URDU_Pakistan_male"),
    ("ur-IN-SalmanNeural", UR, "URDU_India_male"),
]


async def main():
    try:
        voices = await edge_tts.list_voices()
        names = sorted(v["ShortName"] for v in voices if v["ShortName"].split("-")[0] in ("ur", "hi"))
        print("Available Urdu/Hindi voices:", names)
    except Exception as e:  # noqa: BLE001
        print("Could not list voices:", e)
    for voice, text, label in JOBS:
        out = OUT / f"{label}__{voice}.mp3"
        try:
            await edge_tts.Communicate(text, voice, rate="-5%").save(str(out))
            print("OK  ", out.name, out.stat().st_size, "bytes")
        except Exception as e:  # noqa: BLE001
            print("FAIL", voice, "->", str(e)[:200])


asyncio.run(main())
