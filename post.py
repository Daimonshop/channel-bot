import os
import re
import json
import html
import time
import requests
import xml.etree.ElementTree as ET
from io import BytesIO
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urljoin
from PIL import Image, ImageDraw, ImageFont, ImageFilter

print("START: 1XBET PERSIAN NEWS BOT", flush=True)

PROMO_URL = "https://refpa-78460.com/L?tag=d_982795m_1237c_&site=982795&ad=1237"
PROMO_BUTTON = "🔗 ورود به وب‌سایت 1xBet"

TOKEN = os.getenv("TELEGRAM_TOKEN", "")
CHANNEL = os.getenv("CHANNEL_ID", "")
GEMINI_KEY = os.getenv("GEMINI_KEY", "")
DRY_RUN = os.getenv("DRY_RUN", "false").lower() == "true"

API = f"https://api.telegram.org/bot{TOKEN}/"
HISTORY_FILE = "news_sent.json"
IRAN_TIME = timezone(timedelta(hours=3, minutes=30))

USER_AGENT = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
}

MODELS = ["gemini-3.8-flash", "gemini-3.5-flash-lite"]

SEARCHES = [
    ('"1xBet" (sponsorship OR partnership OR sponsor OR announces OR deal OR launch OR charity OR award) when:14d', "en-US", "US", "US:en"),
    ('"1xBet" when:7d', "en-US", "US", "US:en"),
    ('site:yogonet.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('site:igamingbusiness.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('site:focusgn.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('site:sbcnews.co.uk "1xBet" when:14d', "en-US", "GB", "GB:en"),
    ('site:calvinayre.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('"1xBet" новости when:10d', "ru", "RU", "RU:ru"),
    ('"1xBet" (партнерство OR спонсор) when:14d', "ru", "RU", "RU:ru"),
    ('"1xBet" noticias when:14d', "es", "ES", "ES:es"),
    ('"1xBet" notícias when:14d', "pt-BR", "BR", "BR:pt"),
    ('"1xBet" actualités when:14d', "fr", "FR", "FR:fr"),
]

def rss_url(query, hl, gl, ceid):
    return f"https://news.google.com/rss/search?q={quote(query)}&hl={hl}&gl={gl}&ceid={ceid}"

def load_history():
    data = {"keys": [], "titles": []}
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                old = json.load(f)
                if isinstance(old, list):
                    data["keys"] = old
                elif isinstance(old, dict):
                    data["keys"] = old.get("keys", [])
                    data["titles"] = old.get("titles", [])
        except:
            pass
    return data

def save_history(data):
    data["keys"] = data["keys"][-3000:]
    data["titles"] = data["titles"][-400:]
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def normalize_title(value):
    # نرمال‌سازی قوی‌تر برای جلوگیری از تکراری
    t = (value or "").lower()
    t = re.sub(r"[^\w\s]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    # حذف کلمات خیلی رایج که باعث شباهت کاذب می‌شوند
    stop = {"1xbet", "1x", "bet", "شرکت", "خبر", "اعلام", "کرد", "شد", "است", "به", "از", "در", "با", "و", "که"}
    words = [w for w in t.split() if w not in stop and len(w) > 2]
    return " ".join(words)[:120]

def is_similar(title, old_titles):
    """چک شباهت قوی برای جلوگیری از خبر تکراری"""
    norm = normalize_title(title)
    if not norm:
        return True
    for old in old_titles:
        old_norm = normalize_title(old)
        if not old_norm:
            continue
        # اگر بیش از ۷۰٪ کلمات مشترک باشند → تکراری
        set1 = set(norm.split())
        set2 = set(old_norm.split())
        if not set1 or not set2:
            continue
        intersection = len(set1 & set2)
        union = len(set1 | set2)
        if intersection / union > 0.65:
            return True
    return False

def clean_text(value):
    value = html.unescape(value or "")
    value = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", value).strip()

def xml_value(item, name):
    for child in item:
        if child.tag.split("}")[-1] == name:
            return child.text or ""
    return ""

def extract_rss_images(item):
    images = []
    for element in item.iter():
        name = element.tag.split("}")[-1].lower()
        if name in ("thumbnail", "content", "enclosure"):
            url = element.attrib.get("url")
            if url:
                images.append(url)
    desc = xml_value(item, "description")
    for m in re.findall(r'<img[^>]+src=["\']([^"\']+)', desc, re.I):
        images.append(html.unescape(m))
    return list(dict.fromkeys(images))

def collect_news():
    articles = []
    now = datetime.now(timezone.utc)
    for query, hl, gl, ceid in SEARCHES:
        try:
            r = requests.get(rss_url(query, hl, gl, ceid), headers=USER_AGENT, timeout=30)
            r.raise_for_status()
            root = ET.fromstring(r.content)
            entries = root.findall(".//item")
            print(f"RSS: {hl} → {len(entries)}", flush=True)
            for item in entries:
                title = clean_text(xml_value(item, "title"))
                desc = clean_text(xml_value(item, "description"))
                link = xml_value(item, "link").strip()
                if not title or not link:
                    continue
                if not re.search(r"1\s*x\s*bet|1xbet", title + desc + link, re.I):
                    continue
                try:
                    pub = parsedate_to_datetime(xml_value(item, "pubDate"))
                    if pub.tzinfo is None:
                        pub = pub.replace(tzinfo=timezone.utc)
                    pub = pub.astimezone(timezone.utc)
                    if (now - pub).total_seconds() > 14 * 86400:
                        continue
                except:
                    pub = now
                articles.append({
                    "title": title,
                    "description": desc[:1800],
                    "link": link,
                    "date": pub.isoformat(),
                    "images": extract_rss_images(item)
                })
        except Exception as e:
            print("RSS FAILED:", hl, str(e)[:80], flush=True)

    unique = {a["link"]: a for a in articles}
    result = sorted(unique.values(), key=lambda x: x["date"], reverse=True)
    print("TOTAL UNIQUE NEWS:", len(result), flush=True)
    return result

PROMPT = """
You are a professional news editor for 1xBet.
Only accept REAL company news (sponsorship, partnership, announcement, charity, award, launch).
REJECT predictions, tips, odds, promotions, freebets, how-to.
Translate to natural Persian. Write 3-5 sentences.
Brand must be exactly "1xBet".
Return ONLY JSON array with: i, skip, dup, title, text
"""

def gemini(prompt, max_attempts=4):
    for attempt in range(1, max_attempts + 1):
        print(f"GEMINI ATTEMPT {attempt}/{max_attempts}", flush=True)
        for model in MODELS:
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers={"x-goog-api-key": GEMINI_KEY},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2}
                    },
                    timeout=100
                )
                print("GEMINI:", model, r.status_code, flush=True)
                if r.status_code != 200:
                    continue
                text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
                data = json.loads(text)
                if isinstance(data, list):
                    return data
            except Exception as e:
                print("GEMINI ERROR:", str(e)[:100], flush=True)
        time.sleep(8)
    return None

def get_page_images(url):
    images = []
    try:
        r = requests.get(url, headers=USER_AGENT, timeout=25, allow_redirects=True)
        page = r.text[:1000000]
        patterns = [
            r'og:image["\'][^>]+content=["\']([^"\']+)',
            r'content=["\']([^"\']+)["\'][^>]+og:image',
            r'twitter:image["\'][^>]+content=["\']([^"\']+)',
            r'content=["\']([^"\']+)["\'][^>]+twitter:image',
            r'<img[^>]+(?:src|data-src)=["\']([^"\']+\.(?:jpg|jpeg|png|webp)[^"\']*)["\']',
        ]
        for p in patterns:
            for m in re.findall(p, page, re.I):
                images.append(urljoin(r.url, html.unescape(m.split()[0])))
    except:
        pass
    return list(dict.fromkeys(images))

def is_bad(url):
    u = url.lower()
    return any(x in u for x in ["logo", "icon", "favicon", "avatar", "pixel", "google", "gstatic", "lh3.google"]) or u.endswith((".svg", ".gif", ".ico"))

def make_jpeg_from_url(url, referer):
    try:
        r = requests.get(url, headers={**USER_AGENT, "Referer": referer}, timeout=25)
        if len(r.content) < 5000:
            return None
        img = Image.open(BytesIO(r.content)).convert("RGB")
        w, h = img.size
        if w < 300 or h < 200:
            return None
        img.thumbnail((2000, 2000), Image.Resampling.LANCZOS)
        out = BytesIO()
        img.save(out, "JPEG", quality=88, optimize=True)
        out.seek(0)
        return out
    except:
        return None

def create_fallback_image(title, body):
    """
    طراحی حرفه‌ای و خوانا:
    - پس‌زمینه آبی تیره اما روشن‌تر از قبل
    - عنوان بزرگ و سفید با کنتراست عالی
    - لوگوی آبی 1xBet خیلی واضح
    - ظاهر کارت خبری مدرن
    """
    width, height = 1280, 720

    # پس‌زمینه گرادیان آبی تیره اما قابل خواندن
    img = Image.new("RGB", (width, height), (12, 22, 48))
    draw = ImageDraw.Draw(img)

    # گرادیان نرم از بالا به پایین
    for y in range(height):
        r = int(12 + (y / height) * 8)
        g = int(22 + (y / height) * 12)
        b = int(48 + (y / height) * 25)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # نوار آبی روشن بالا
    draw.rectangle([0, 0, width, 14], fill=(37, 99, 235))

    # دایره‌های نرم تزئینی (حس مدرن)
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.ellipse([950, -80, 1450, 420], fill=(30, 70, 160, 70))
    od.ellipse([-120, 400, 380, 900], fill=(20, 50, 120, 60))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(img)

    # فونت
    try:
        font_title = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 44)
        font_logo = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 40)
        font_small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 20)
    except:
        font_title = ImageFont.load_default()
        font_logo = ImageFont.load_default()
        font_small = ImageFont.load_default()

    # عنوان (کوتاه و خوانا)
    title = title.strip()
    if len(title) > 58:
        title = title[:55] + "..."

    # محاسبه موقعیت مرکز
    bbox = draw.textbbox((0, 0), title, font=font_title)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    x = (width - tw) // 2
    y = (height - th) // 2 - 40

    # سایه قوی برای خوانایی
    for dx, dy in [(3, 3), (2, 2), (1, 1)]:
        draw.text((x + dx, y + dy), title, fill=(0, 0, 0), font=font_title)
    draw.text((x, y), title, fill=(255, 255, 255), font=font_title)

    # خط آبی زیر عنوان
    line_y = y + th + 28
    draw.rectangle([width//2 - 160, line_y, width//2 + 160, line_y + 4], fill=(37, 99, 235))

    # لوگوی 1xBet (پایین راست - خیلی واضح)
    logo = "1xBet"
    bbox = draw.textbbox((0, 0), logo, font=font_logo)
    lw = bbox[2] - bbox[0]
    lh = bbox[3] - bbox[1]
    pad_x, pad_y = 26, 14
    box_w = lw + pad_x * 2
    box_h = lh + pad_y * 2
    bx = width - box_w - 48
    by = height - box_h - 42

    # سایه لوگو
    draw.rounded_rectangle([bx+3, by+3, bx+box_w+3, by+box_h+3], radius=16, fill=(0, 0, 0))
    # خود لوگو
    draw.rounded_rectangle([bx, by, bx+box_w, by+box_h], radius=16, fill=(37, 99, 235))
    draw.text((bx + pad_x, by + pad_y - 2), logo, fill=(255, 255, 255), font=font_logo)

    # نوار آبی پایین
    draw.rectangle([0, height - 10, width, height], fill=(37, 99, 235))

    # متن کوچک
    draw.text((40, height - 38), "1xBet Official News", fill=(180, 200, 240), font=font_small)

    out = BytesIO()
    img.save(out, "JPEG", quality=93, optimize=True)
    out.seek(0)
    print(">>> FALLBACK IMAGE CREATED (clean + high contrast + clear logo)")
    return out

def get_article_photo(article, title, body):
    urls = (article.get("images") or []) + get_page_images(article["link"])
    urls = list(dict.fromkeys(urls))
    print(f"Trying {len(urls)} real images → {article['title'][:45]}")
    
    for url in urls:
        if not url or is_bad(url):
            continue
        photo = make_jpeg_from_url(url, article["link"])
        if photo:
            print("  >>> REAL PHOTO ACCEPTED")
            return photo

    print("  >>> No real photo → creating clean branded image")
    return create_fallback_image(title, body)

def build_caption(title, body):
    footer = "\n\nبرای ثبت نام وارد شوید\n\n🔞 فقط برای افراد ۱۸ سال به بالا و در مناطق مجاز.\n#1xBet #اخبار"
    header = "📰 " + title.strip()
    body = body.strip()
    max_len = 1000 - len(header) - len(footer)
    if len(body) > max_len:
        body = body[:max_len - 1].rsplit(" ", 1)[0] + "…"
    return header + "\n\n" + body + footer

def send_post(photo, title, body):
    caption = build_caption(title, body)
    r = requests.post(
        API + "sendPhoto",
        data={
            "chat_id": CHANNEL,
            "caption": caption,
            "reply_markup": json.dumps({"inline_keyboard": [[{"text": PROMO_BUTTON, "url": PROMO_URL}]]}, ensure_ascii=False)
        },
        files={"photo": ("news.jpg", photo, "image/jpeg")},
        timeout=100
    )
    print("TELEGRAM:", r.status_code, r.text[:250], flush=True)
    return r.ok and r.json().get("ok")

def main():
    if not all([TOKEN, CHANNEL, GEMINI_KEY]):
        raise RuntimeError("Missing credentials")

    history = load_history()
    print("TEHRAN TIME:", datetime.now(IRAN_TIME).strftime("%Y-%m-%d %H:%M"), flush=True)

    articles = collect_news()
    old_keys = set(history["keys"])
    old_titles = history["titles"]

    candidates = []
    for a in articles:
        if a["link"] in old_keys:
            continue
        if is_similar(a["title"], old_titles):
            print("SKIPPED DUPLICATE (similar title):", a["title"][:60])
            continue
        candidates.append(a)

    candidates = candidates[:30]
    print("NEW CANDIDATES:", len(candidates), flush=True)

    if not candidates:
        print("NO NEW NEWS")
        return

    data = {"items": [{"i": i, "title": a["title"], "summary": a["description"]} for i, a in enumerate(candidates)]}
    result = gemini(PROMPT + "\n\n" + json.dumps(data, ensure_ascii=False))
    if not result:
        print("GEMINI FAILED")
        return

    translated = {x.get("i"): x for x in result if isinstance(x, dict)}

    for i, article in enumerate(candidates):
        item = translated.get(i)
        if not item or item.get("skip") or item.get("dup"):
            if item:
                history["keys"].append(article["link"])
            continue

        title = str(item.get("title", "")).strip()
        body = str(item.get("text", "")).strip()
        if len(title) < 10 or len(body) < 50:
            continue

        # دوباره چک تکراری بعد از ترجمه
        if is_similar(title, history["titles"]):
            print("SKIPPED AFTER TRANSLATE (similar):", title)
            history["keys"].append(article["link"])
            continue

        photo = get_article_photo(article, title, body)

        print("\n=== PREVIEW ===")
        print(build_caption(title, body))
        print("===============\n")

        if DRY_RUN:
            print("DRY RUN")
            break

        if send_post(photo, title, body):
            history["keys"].append(article["link"])
            history["titles"].append(title)
            save_history(history)
            print(">>> SUCCESS PUBLISHED <<<")
            break

    save_history(history)

if __name__ == "__main__":
    main()
