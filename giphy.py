import os, re, json, time, random, base64, requests

print("start")
H = {"User-Agent": "Mozilla/5.0"}
TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT = os.environ.get("VIDEO_CHANNEL_ID") or os.environ["CHANNEL_ID"]
GKEY = os.environ["GEMINI_KEY"]
GIPHY = os.environ.get("GIPHY_KEY", "")
DRY = os.environ.get("DRY_RUN") == "true"
FORCE = os.environ.get("FORCE") == "true"
for n_, v_ in (("TELEGRAM_TOKEN", TOKEN), ("CHANNEL_ID", CHAT), ("GEMINI_KEY", GKEY), ("GIPHY_KEY", GIPHY)):
    if not v_:
        print("MISSING SECRET:", n_)
API = "https://api.telegram.org/bot" + TOKEN + "/"
MODELS = ["gemini-flash-latest", "gemini-3.5-flash-lite", "gemini-flash-lite-latest"]
HIST = "clips_sent.json"
MAXB = 9000000
QUERIES = ["football fail", "soccer funny moment", "goalkeeper fail", "own goal", "basketball fail", "dunk fail", "tennis funny", "volleyball fail", "sports bloopers", "athlete funny reaction", "referee funny", "funny sports", "epic fail sports", "celebration fail", "golf fail", "sports reaction funny", "penalty fail", "mascot funny"]
TAG = {"football": "#فوتبال", "tennis": "#تنیس", "basketball": "#بسکتبال", "volleyball": "#والیبال", "other": "#ورزش"}
JPROMPT = ("You are the comedy writer of a Persian-language funny sports channel with a very witty audience. Watch the attached short silent clip. Decide ok: true ONLY if it shows a genuinely funny sports moment (blooper, fail, absurd or surprising moment, hilarious reaction) and is family-friendly (no nudity, vulgarity, gore, serious injury, politics, religion, gambling). Give score from 1 to 10 for how funny it really is; be strict: ordinary highlights, interviews, graphics, logos, text-only or boring clips get 1 to 4. Set dup true if it shows the same moment or joke as one in the published list. Return ONLY a JSON object with keys: ok (boolean), score (number), dup (boolean), sport (one of football, tennis, basketball, volleyball, other), title (witty Persian headline, at most 8 words), caption (Persian comedy text of one or two sentences: describe what ACTUALLY happens in the clip, then land a punchline. Style: Persian stand-up comedy, sarcastic mock-serious tone, exaggeration, relatable everyday comparisons from Iranian life such as family gatherings, traffic, school, exams, bazaar, taxi. Never insult real people, no politics, no religion, no vulgarity).\n\n")


def load():
    st = {"keys": [], "titles": [], "last": 0}
    if os.path.exists(HIST):
        try:
            st.update(json.load(open(HIST)))
        except Exception as e:
            print("history read fail", str(e)[:60])
    return st


def save(st):
    st["keys"] = st["keys"][-3000:]
    st["titles"] = st["titles"][-80:]
    json.dump(st, open(HIST, "w"), ensure_ascii=False)


def gemini(parts):
    dead = set()
    for rnd in range(3):
        for md in MODELS:
            if md in dead:
                continue
            url = "https://generativelanguage.googleapis.com/v1beta/models/" + md + ":generateContent"
            try:
                r = requests.post(url, headers={"x-goog-api-key": GKEY}, json={"contents": [{"parts": parts}], "generationConfig": {"responseMimeType": "application/json"}}, timeout=120)
                print("gemini", md, r.status_code)
                if r.status_code == 200:
                    return json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
                print(r.text[:200])
                if r.status_code == 404:
                    dead.add(md)
                elif r.status_code in (400, 401, 403):
                    return None
            except Exception as e:
                print("gemini error", md, str(e)[:100])
        time.sleep(12 * (rnd + 1))
    return None


def search(q):
    out = []
    try:
        r = requests.get("https://api.giphy.com/v1/gifs/search", params={"api_key": GIPHY, "q": q, "limit": 25, "offset": random.randint(0, 60), "rating": "pg", "lang": "en"}, headers=H, timeout=30)
        print("giphy", q, r.status_code)
        for d in r.json().get("data", []):
            m = (d.get("images") or {}).get("original_mp4") or {}
            try:
                size = int(m.get("mp4_size") or 0)
            except Exception:
                size = 0
            if m.get("mp4") and 30000 < size <= MAXB:
                out.append(dict(id=d["id"], url=m["mp4"], title=d.get("title", ""), user=d.get("username", ""), size=size))
    except Exception as e:
        print("giphy fail", q, str(e)[:60])
    return out


def post(clip, cap):
    r = requests.post(API + "sendAnimation", data={"chat_id": CHAT, "caption": cap}, files={"animation": ("clip.mp4", clip, "video/mp4")}, timeout=120)
    print("telegram animation:", r.status_code, r.text[:100])
    if r.ok:
        return True
    r = requests.post(API + "sendVideo", data={"chat_id": CHAT, "caption": cap}, files={"video": ("clip.mp4", clip, "video/mp4")}, timeout=120)
    print("telegram video:", r.status_code, r.text[:100])
    return r.ok


def main():
    st = load()
    if not DRY and not FORCE and time.time() - st["last"] < 9000:
        print("too soon since last post")
        return
    if not GIPHY:
        print("no giphy key")
        return
    items = []
    for q in random.sample(QUERIES, 4):
        items += search(q)
    keys = set(st["keys"])
    seen = set()
    cand = []
    for x in items:
        t = re.sub(r"\W+", "", x["title"].lower())
        if x["id"] in keys or x["id"] in seen or (t and t in seen):
            continue
        seen.add(x["id"])
        if t:
            seen.add(t)
        cand.append(x)
    random.shuffle(cand)
    print("candidates:", len(cand))
    posted = False
    for x in cand[:5]:
        try:
            clip = requests.get(x["url"], headers=H, timeout=40).content
        except Exception as e:
            print("download fail", str(e)[:60])
            continue
        if not (30000 < len(clip) <= MAXB):
            continue
        parts = [{"inline_data": {"mime_type": "video/mp4", "data": base64.b64encode(clip).decode()}}, {"text": JPROMPT + "Published headlines: " + json.dumps(st["titles"][-30:], ensure_ascii=False)}]
        m = gemini(parts)
        if not isinstance(m, dict):
            print("judging failed")
            break
        try:
            score = float(m.get("score") or 0)
        except Exception:
            score = 0
        print("judged:", score, "|", x["title"][:60], "|", str(m.get("title"))[:50])
        if not m.get("ok") or m.get("dup") or score < 7 or not m.get("title") or not m.get("caption"):
            st["keys"].append(x["id"])
            continue
        s = m.get("sport") if m.get("sport") in TAG else "other"
        tail = ("\n" + CHAT) if CHAT.startswith("@") else ""
        cap = "😂 " + str(m["title"]) + "\n\n" + str(m["caption"])[:600] + "\n\n(منبع: GIPHY" + (" / " + x["user"] if x["user"] else "") + ")\n#طنز_ورزشی #کلیپ_طنز " + TAG[s] + tail
        print(cap)
        if DRY or post(clip, cap):
            posted = True
            if not DRY:
                st["keys"].append(x["id"])
                st["titles"].append(str(m["title"]))
                st["last"] = time.time()
            break
    if not posted:
        print("nothing posted this run")
    if not DRY:
        save(st)


main()
