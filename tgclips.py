import os, re, json, html, time, random, base64, hashlib, requests

print("start")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
H = {"User-Agent": UA}
TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT = os.environ.get("VIDEO_CHANNEL_ID") or os.environ["CHANNEL_ID"]
GKEY = os.environ["GEMINI_KEY"]
DRY = os.environ.get("DRY_RUN") == "true"
FORCE = os.environ.get("FORCE") == "true"
for n_, v_ in (("TELEGRAM_TOKEN", TOKEN), ("CHANNEL_ID", CHAT), ("GEMINI_KEY", GKEY)):
    if not v_:
        print("MISSING SECRET:", n_)
API = "https://api.telegram.org/bot" + TOKEN + "/"
MODELS = ["gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-flash-latest"]
HIST = "tgclips_sent.json"
CAPTION = ""
MAXB = 12000000
MINB = 150000
MAXSEC = 120
MIN_SCORE = 7
GAP = 3000
CHANNELS = ["prank", "animals_funny_videos", "memes_comedy"]
JPROMPT = ("You are the strict editor of a funny video channel. Watch AND LISTEN to the attached short video. Set ok to true ONLY if it is genuinely FUNNY, of any kind: a harmless prank, a funny animal, a fail or blooper, a comedy skit, a hilarious reaction or voice-over, an absurd or surprising moment, a funny meme video, or an AI-generated or edited funny video (AI-generated videos are welcome if they are really funny). It must be family-friendly: no nudity or sexual content, vulgar language, gore, serious injury, animal cruelty, cruel or humiliating or frightening pranks, harassment, politics, religion, hate, betting or gambling promotion, and no deepfake that humiliates or misleads about a real person. Give score 1 to 10 for how funny it really is. Be strict: ordinary footage, news, interviews, promos, ads, channel promotions, static images or plain text memes, and clips that are only music over a boring scene get 1 to 4. Return ONLY a JSON object with keys: ok (boolean), score (number), gist (English, at most 10 words describing the moment), dup (true if it shows the same moment or joke as one in the published list).\n\n")


def load():
    st = {"keys": [], "gists": [], "last": 0}
    if os.path.exists(HIST):
        try:
            st.update(json.load(open(HIST)))
        except Exception as e:
            print("history read fail", str(e)[:60])
    return st


def save(st):
    st["keys"] = st["keys"][-4000:]
    st["gists"] = st["gists"][-80:]
    json.dump(st, open(HIST, "w"), ensure_ascii=False)


DEAD = set()


def gemini(parts):
    for rnd in range(2):
        for md in MODELS:
            if md in DEAD:
                continue
            url = "https://generativelanguage.googleapis.com/v1beta/models/" + md + ":generateContent"
            try:
                r = requests.post(url, headers={"x-goog-api-key": GKEY}, json={"contents": [{"parts": parts}], "generationConfig": {"responseMimeType": "application/json"}}, timeout=120)
                print("gemini", md, r.status_code)
                if r.status_code == 200:
                    return json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
                print(r.text[:150])
                if r.status_code in (404, 429):
                    DEAD.add(md)
                elif r.status_code in (400, 401, 403):
                    return None
            except Exception as e:
                print("gemini error", md, str(e)[:100])
        if len(DEAD) >= len(MODELS):
            return None
        time.sleep(10)
    return None


def secs(s):
    n = 0
    for p in s.split(":"):
        n = n * 60 + int(p)
    return n


def scan(ch):
    out = []
    url = "https://t.me/s/" + ch
    for page in range(3):
        try:
            t = requests.get(url, headers=H, timeout=30).text
        except Exception as e:
            print("channel fail", ch, str(e)[:60])
            break
        ids = []
        for b in re.split(r'(?=<div class="tgme_widget_message_wrap)', t)[1:]:
            p = re.search(r'data-post="([^"]+)"', b)
            if not p:
                continue
            try:
                ids.append(int(p.group(1).split("/")[-1]))
            except Exception:
                pass
            v = re.search(r'<video[^>]+src="([^"]+)"', b)
            if not v:
                continue
            d = re.search(r'message_video_duration[^>]*>([\d:]+)<', b)
            try:
                dur = secs(d.group(1)) if d else 0
            except Exception:
                dur = 0
            out.append(dict(key=p.group(1), url=html.unescape(v.group(1)), dur=dur, ch=ch))
        if not ids:
            break
        url = "https://t.me/s/" + ch + "?before=" + str(min(ids))
    print("channel", ch, "videos:", len(out))
    return out


def download(u):
    try:
        n = 0
        buf = []
        with requests.get(u, headers=H, stream=True, timeout=(15, 60)) as r:
            r.raise_for_status()
            for c in r.iter_content(1 << 16):
                n += len(c)
                if n > MAXB:
                    return None
                buf.append(c)
        data = b"".join(buf)
        return data if len(data) >= MINB else None
    except Exception as e:
        print("download fail", str(e)[:60])
        return None


def has_audio(b):
    for m in re.finditer(b"hdlr", b):
        if b[m.start() + 12:m.start() + 16] == b"soun":
            return True
    return False


def send(data):
    d = {"chat_id": CHAT, "supports_streaming": "true"}
    if CAPTION:
        d["caption"] = CAPTION
    r = requests.post(API + "sendVideo", data=d, files={"video": ("v.mp4", data, "video/mp4")}, timeout=240)
    print("telegram:", r.status_code, r.text[:120])
    return r.ok


def main():
    st = load()
    if not DRY and not FORCE and time.time() - st["last"] < GAP:
        print("too soon since last post")
        return
    vids = []
    for ch in CHANNELS:
        vids += scan(ch)
    keys = set(st["keys"])
    cand = [v for v in vids if v["key"] not in keys and (not v["dur"] or v["dur"] <= MAXSEC)]
    random.shuffle(cand)
    print("candidates:", len(cand))
    tries = 0
    posted = False
    stats = {}
    limit = 10 if DRY else 6
    for v in cand:
        if tries >= limit:
            break
        data = download(v["url"])
        if data is None:
            st["keys"].append(v["key"])
            print("skip: too big or failed |", v["key"])
            continue
        h = "md5:" + hashlib.md5(data).hexdigest()
        if h in keys:
            st["keys"].append(v["key"])
            print("skip: same file already used |", v["key"])
            continue
        audio = has_audio(data)
        print("video", v["key"], "| sec:", v["dur"], "| MB:", round(len(data) / 1e6, 1), "| audio:", audio)
        st["keys"].append(v["key"])
        if not audio:
            continue
        tries += 1
        parts = [{"inline_data": {"mime_type": "video/mp4", "data": base64.b64encode(data).decode()}}, {"text": JPROMPT + "Published list: " + json.dumps(st["gists"][-30:], ensure_ascii=False)}]
        m = gemini(parts)
        if not isinstance(m, dict):
            print("judging failed")
            st["keys"].pop()
            break
        try:
            score = float(m.get("score") or 0)
        except Exception:
            score = 0
        stats.setdefault(v["ch"], []).append(score)
        good = bool(m.get("ok")) and not m.get("dup") and score >= MIN_SCORE
        print("judged:", score, "| ok:", m.get("ok"), "| dup:", m.get("dup"), "|", str(m.get("gist"))[:80], "| ->", "POST" if good else "reject")
        if not good:
            time.sleep(2)
            continue
        st["keys"].append(h)
        if DRY:
            print("WOULD POST:", v["key"])
            continue
        if send(data):
            posted = True
            st["gists"].append(str(m.get("gist")))
            st["last"] = time.time()
            break
        time.sleep(3)
    for ch, sc in stats.items():
        print("channel summary", ch, "judged:", len(sc), "scores:", sc)
    if not posted and not DRY:
        print("nothing posted this run")
    if not DRY:
        save(st)


main()
