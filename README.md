# Daily Hadith Video Maker (100% free)

Har din **3 videos** banata hai (1080x1920, Shorts/Reels/Facebook Reels) - Arabic + easy English,
voice-over, cover image aur ready caption ke saath. Sirf **Sahih Bukhari** aur **Sahih Muslim**.

## Accuracy safety
- Hadith ka asal text free open database se aata hai (number se), AI se nahi.
- `queue.csv` mein har hadith ka `check` phrase hai. Agar database ka text match na kare to video **banta hi nahi**.
- "Easy English" wording `queue.csv` ke `simple` column mein hai. **Pehli baar post karne se pehle kisi aalim/knowledgeable
  insaan se review zaroor karwa lein.** Aap khud bhi `simple` column edit kar sakte hain.

## GitHub par chalane ke steps (computer par kuch install nahi karna)
1. github.com par free account banayein -> **New repository** -> naam `hadith-channel` -> **Public** -> Create.
2. Is zip ko unzip karein. Repository page par **"uploading an existing file"** par click karein.
   Unzip kiye hue folder ke **andar ki saari files aur folders** (`.github`, `assets`, `generate.py`, `queue.csv`, ...) drag & drop karein -> **Commit changes**.
3. **Actions** tab kholein -> agar poochay to **"I understand my workflows, enable them"**.
4. Left side par **Daily Hadith Videos** -> **Run workflow** -> **Run workflow** (green button).
5. 5-10 minute baad run complete ho jayega. Run ke page par neeche **Artifacts** mein `hadith-videos-1` download karein.
   Andar 3 folders hongay: `video.mp4`, `cover.jpg`, `caption.txt`.
6. Us ke baad ye **har roz subah 7 baje (Pakistan time)** khud chalega. Aap sirf videos download karke upload karein
   (auto-upload agla step hai).

## Apna page name lagana
`generate.py` ki top par `CHANNEL_NAME = "Daily Hadith"` ko apne page ke naam se badal dein.

## Optional: background music
Koi royalty-free `music.mp3` `assets/` folder mein daal dein, wo halki awaaz mein khud mix ho jayegi.
(Music ka license check karna aapki zimmedari hai.)

## Computer par chalana (optional)
```
pip install -r requirements.txt
python generate.py --count 3
```
(ffmpeg install hona chahiye.) Test ke liye: `python generate.py --id 5 --no-voice`

## Queue
`queue.csv` mein abhi 30 verified hadith hain (10 din ke liye). Khatam hone par wapis shuru se chalta hai,
isliye naye hadith add karwate rahein.
