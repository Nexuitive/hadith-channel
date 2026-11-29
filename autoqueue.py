"""
AUTO QUEUE - walks through the WHOLE Sahih al-Bukhari and Sahih Muslim (open Hadith database), one hadith after another,
and prepares each one for a short video:

  1. picks the next suitable hadith (alternating Bukhari / Muslim)
  2. simplifies the English with a FREE AI (GitHub Models, no key needed inside GitHub Actions)
  3. a second AI pass VERIFIES that the simple version keeps exactly the same meaning (if not -> skipped)
  4. writes everything to auto_log.jsonl so you can audit every video later

The hadith text itself ALWAYS comes from the database by number - the AI never invents a hadith.
Not suitable for a 30-second video (skipped automatically): very long narrations, repeated hadith (same words in
another chapter), detailed rulings / sensitive topics (war, intimacy, punishments...), anything the AI is unsure about.
"""
import datetime
import json
import os
import re
import time
import unicodedata
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / ".cache"
STATE = ROOT / "auto_state.json"
LOG = ROOT / "auto_log.jsonl"
API = "https://raw.githubusercontent.com/fawazahmed0/hadith-api/1/editions"
MODELS_URL = "https://models.github.ai/inference/chat/completions"
MODEL_ORDER = ["openai/gpt-4.1-mini", "openai/gpt-4o-mini", "openai/gpt-4.1"]

MAX_WORDS = 95          # longer narrations do not fit a short video
SIMPLE_MAX_WORDS = 60
EXCLUDE = re.compile(
    r"intercourse|menstru|menses|semen|sexual|private part|adulter|fornicat|stoned|slave girl|captive|concubine|"
    r"\bkill|\bwar\b|battle|fight|raid\b|raids|expedition|sword|blood|\bwine\b|intoxicant|divorce|janaba|urine|"
    r"faeces|feces|excrement|naked|\bpig|\bdogs?\b|spear|arrow|enemy|enemies|slave|bloodshed|massacre|prostitut|"
    r"lewd|circumcis|genital|womb|pregnan|breast|husband's|beating|beat him|flog|lash", re.I)

HOOK_FALLBACK = ["A reminder from the Prophet \uFDFA", "Listen to this hadith", "Words every Muslim should know",
                 "A short hadith with a big message", "Do you know this hadith?", "Stop and think about this hadith"]


def log(*a):
    print(*a, flush=True)


def http_get(url, tries=4):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "hadith-channel/1.0"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"download failed {url}: {last}")


def _strip_marks(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s)
                   if not unicodedata.combining(c) and not "\u064b" <= c <= "\u065f" and c not in "\u0670\u0640")


def arabic_matn(full):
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


def ref_label(a):
    """Sahih Muslim numbers like 55.01 are written 55a on sunnah.com."""
    a = str(a)
    if "." in a:
        n, d = a.split(".", 1)
        try:
            k = int(d)
            return n + (chr(ord("a") + k - 1) if 1 <= k <= 26 else d)
        except ValueError:
            return n
    return a


def load_edition(name):
    CACHE.mkdir(exist_ok=True)
    p = CACHE / f"{name}.json"
    if not p.exists() or p.stat().st_size < 100000:
        log("Downloading", name, "...")
        p.write_bytes(http_get(f"{API}/{name}.json"))
    return json.loads(p.read_text(encoding="utf-8"))["hadiths"]


def build_candidates():
    """Ordered list of suitable hadith for each book."""
    eb, ab = load_edition("eng-bukhari"), {h["hadithnumber"]: h for h in load_edition("ara-bukhari")}
    em, am = load_edition("eng-muslim"), {h["hadithnumber"]: h for h in load_edition("ara-muslim")}
    seen, out = set(), {"bukhari": [], "muslim": []}
    for col, eng, ara in (("bukhari", eb, ab), ("muslim", em, am)):
        for h in eng:
            ar = ara.get(h["hadithnumber"])
            if not ar:
                continue
            if col == "muslim":
                a = str(h.get("arabicnumber"))
                if not re.fullmatch(r"\d+(\.\d+)?", a):
                    continue
                ref = ref_label(a)
            else:
                ref = str(h["hadithnumber"])
            en = re.sub(r"\s+", " ", h["text"]).strip()
            n = len(en.split())
            if n > MAX_WORDS or n < 6 or EXCLUDE.search(en):
                continue
            mt = arabic_matn(ar["text"])
            key = _strip_marks(mt) if mt else _strip_marks(re.sub(r"\s+", " ", ar["text"]))[-120:]
            if key in seen:
                continue
            seen.add(key)
            out[col].append(dict(api_number=h["hadithnumber"], ref=ref, en=en, has_matn=bool(mt)))
    return out


# ------------------------------------------------------------------ text helpers
def parse_narrator(en):
    m = re.match(r"^\s*Narrated\s+(.{1,60}?)\s*:", en)
    if not m:
        m = re.match(r"^\s*(?:It is|It has been) narrated on the authority of\s+(.{1,60}?)\s+(?:that|who|said)\b", en)
    if not m:
        m = re.match(r"^\s*(.{1,50}?)\s+(?:reported|narrated|said)\b", en)
    name = m.group(1) if m else "a Companion"
    name = re.sub(r"[\u2018\u2019'`]", "", name)
    name = re.sub(r"\s+", " ", name).strip(" :,.")
    name = re.sub(r"\b(bin)\b", "ibn", name)
    return name[:40] or "a Companion"


def strip_prefix(en):
    return re.sub(r"^\s*Narrated\s+.{1,60}?\s*:\s*", "", en).strip()


def fallback_rows(c, k):
    """No AI available: only use hadith where the Prophet's own words can be cut out cleanly."""
    body = strip_prefix(c["en"])
    m = re.search(r"(?:said|saying)\s*,?\s*[:]?\s*[\"\u201c\u2018'](.+?)[\"\u201d\u2019']?\s*$", body)
    if not m:
        return None
    saying = m.group(1).strip().strip("\"'\u201c\u201d")
    saying = re.sub(r"\s*\(\s*\u0635[^)]*\)", "", saying)
    saying = saying.replace("(\uFDFA)", "\uFDFA")
    if not (4 <= len(saying.split()) <= SIMPLE_MAX_WORDS):
        return None
    if re.search("[\"\u201c\u201d]", saying) or not saying[:1].isupper():
        return None          # messy cut -> better to skip than to publish a broken line
    return dict(style="saying", simple=saying, hook=HOOK_FALLBACK[k % len(HOOK_FALLBACK)], takeaway="", model="rule-based")


# ------------------------------------------------------------------ AI (GitHub Models, free)
SYSTEM_SIMPLIFY = (
    "You prepare authentic hadith for short educational videos. You receive the English translation of ONE hadith "
    "from Sahih al-Bukhari or Sahih Muslim.\n"
    "RULES:\n"
    "1. The meaning must stay EXACTLY the same. Add nothing, remove nothing important, no commentary, no new rulings, "
    "no explanation that is not in the text.\n"
    "2. Use simple, easy English and short sentences. Keep Islamic terms (Allah, Paradise, Hellfire, Qur'an, zakat). "
    "Write 'the Prophet \uFDFA' for the Messenger of Allah.\n"
    f"3. Keep 'simple' under {SIMPLE_MAX_WORDS} words.\n"
    "4. style='saying' when the Prophet speaks directly: then 'simple' contains ONLY his words (no narrator name, no "
    "'he said'). style='story' when it is a short event: retell it faithfully in simple words.\n"
    "5. 'hook' = a curiosity line of at most 9 words that does not add or change meaning (a question works well).\n"
    "6. 'takeaway' = one short line (max 12 words) that restates a lesson clearly contained in the text. Not a new ruling.\n"
    "7. Set skip=true if the hadith is a detailed legal ruling, dream interpretation, about a specific battle/event that "
    "needs background, has graphic/sexual/violent content, or cannot be shortened without losing meaning.\n"
    'Return ONLY JSON: {"skip":false,"style":"saying","simple":"","hook":"","takeaway":"","reason":""}')

SYSTEM_VERIFY = (
    "You are a strict Islamic-content reviewer. Compare ORIGINAL (a hadith translation) with SIMPLE, HOOK and TAKEAWAY. "
    "ok=true ONLY if SIMPLE keeps the same meaning with nothing important added or removed, no ruling or emphasis is "
    "changed, and HOOK and TAKEAWAY introduce no new claim. Otherwise ok=false. "
    'Return ONLY JSON: {"ok":true,"reason":""}')


def gh_chat(system, user, model):
    token = os.environ.get("MODELS_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        return None
    body = {"model": model, "temperature": 0.2, "max_tokens": 700, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    req = urllib.request.Request(
        MODELS_URL, data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                 "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.loads(r.read().decode("utf-8"))
    return json.loads(data["choices"][0]["message"]["content"])


def ai_prepare(c):
    """Returns dict(style, simple, hook, takeaway, model) or None if skipped / failed verification."""
    if not (os.environ.get("MODELS_TOKEN") or os.environ.get("GITHUB_TOKEN")):
        return "no-ai"
    original = strip_prefix(c["en"])
    last = None
    for model in MODEL_ORDER:
        try:
            r = gh_chat(SYSTEM_SIMPLIFY, "ORIGINAL:\n" + original, model)
            if not r or r.get("skip"):
                log("   skipped by AI:", (r or {}).get("reason", "")[:100])
                return None
            simple, hook, take = (r.get("simple") or "").strip(), (r.get("hook") or "").strip(), (r.get("takeaway") or "").strip()
            if not simple or len(simple.split()) > SIMPLE_MAX_WORDS + 15 or not hook:
                return None
            v = gh_chat(SYSTEM_VERIFY, f"ORIGINAL:\n{original}\n\nSIMPLE:\n{simple}\n\nHOOK:\n{hook}\n\nTAKEAWAY:\n{take}", model)
            if not v or not v.get("ok"):
                log("   failed verification:", (v or {}).get("reason", "")[:100])
                return None
            return dict(style=r.get("style", "story"), simple=simple, hook=hook, takeaway=take, model=model)
        except Exception as e:  # noqa: BLE001
            last = e
            log(f"   model {model} problem: {str(e)[:120]}")
            time.sleep(2)
    log("   AI not available:", str(last)[:120])
    return "no-ai"


# ------------------------------------------------------------------ state + main entry
def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"bukhari": 0, "muslim": 0, "slot": 0, "video_no": 1000}


def save_state(state):
    STATE.write_text(json.dumps(state))


def next_rows(count):
    """Returns (rows, new_state). Rows have the same fields as queue.csv."""
    cands = build_candidates()
    log(f"Suitable hadith in the database: Bukhari {len(cands['bukhari'])}, Muslim {len(cands['muslim'])}")
    st = load_state()
    rows, tries = [], 0
    while len(rows) < count and tries < 60:
        col = "bukhari" if st["slot"] % 2 == 0 else "muslim"
        if st[col] >= len(cands[col]):
            other = "muslim" if col == "bukhari" else "bukhari"
            if st[other] >= len(cands[other]):
                st["bukhari"] = st["muslim"] = 0        # everything done once -> start the cycle again
                continue
            col = other
        c = cands[col][st[col]]
        st[col] += 1
        tries += 1
        log(f"-> {col} {c['ref']}")
        r = ai_prepare(c)
        if r == "no-ai":
            r = fallback_rows(c, st["video_no"])
        if not r:
            continue
        st["slot"] += 1
        st["video_no"] += 1
        row = dict(
            id=st["video_no"], collection=col, api_number=c["api_number"], ref_number=c["ref"],
            narrator=parse_narrator(c["en"]), hook=r["hook"], simple=r["simple"], takeaway=r.get("takeaway", ""),
            check="", narrative="" if r["style"] == "saying" else "1",
            arabic="1" if (r["style"] == "saying" and c["has_matn"]) else "0")
        rows.append(row)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(date=str(datetime.date.today()), **row, original=c["en"], model=r.get("model")),
                               ensure_ascii=False) + "\n")
    return rows, st


if __name__ == "__main__":
    rows, _ = next_rows(3)
    for r in rows:
        print(json.dumps(r, ensure_ascii=False, indent=1))
