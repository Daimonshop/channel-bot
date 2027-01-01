import os, json, random, hashlib, logging, subprocess, tempfile
from pathlib import Path
from urllib.parse import quote
import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("SPORTS_MOMENTS_BOT")
TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
CHANNEL = (os.getenv("CHANNEL_ID") or os.getenv("VIDEO_CHANNEL_ID") or "").strip()
DRY_RUN = os.getenv("DRY_RUN", "false").lower() == "true"
HISTORY_FILE = Path("goals_sent.json")
LOGO_FILE = Path("1xbet_logo.png")
ONE_XBET_URL = os.getenv("ONE_XBET_URL", "").strip() or "https://refpa-78460.com/L?tag=d_982795m_1237c_&site=982795&ad=1237"
API = "https://commons.wikimedia.org/w/api.php"
IA_SEARCH = "https://archive.org/advancedsearch.php"
IA_META = "https://archive.org/metadata/"
UA = "DaimonSportsPublisher/1.0 (GitHub Actions; licensed media)"
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA, "Accept": "application/json"})
MIN_DURATION, MAX_DURATION, MIN_WIDTH = 4, 120, 480
MAX_SIZE, MAX_POSTS = 45 * 1024 * 1024, 1
TERMS = ["football","soccer","basketball","volleyball","tennis","cricket","rugby","ice hockey","motorsport","gymnastics","skateboarding","swimming","boxing","athletics","table tennis","cycling","baseball","handball","wrestling","badminton"]
ALLOWED = ("cc by", "cc-by", "cc0", "public domain", "pdm")

def load_history():
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("videos"), list): return data
    except (OSError, ValueError, TypeError): pass
    return {"videos": []}

def save_history(history):
    history["videos"] = list(dict.fromkeys(history.get("videos", [])))[-5000:]
    tmp = HISTORY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, HISTORY_FILE)

def key(url): return hashlib.sha256(url.encode("utf-8")).hexdigest()

def license_ok(value):
    raw = str(value or "").lower().replace("_", "-")
    # Reject restrictive Creative Commons variants before checking the base license.
    if any(x in raw for x in ("noncommercial", "non-commercial", "by-nc", "by-nd", "no derivatives", "noderivatives")):
        return False
    compact = raw.replace(" ", "").replace("-", "")
    return (
        "creativecommons.org/licenses/by/" in raw
        or "creativecommons.org/licenses/by-sa/" in raw
        or "creativecommons.org/publicdomain/zero" in raw
        or "creativecommons.org/publicdomain/mark" in raw
        or "publicdomain" in compact
        or "ccby" in compact
        or "cc0" in compact
        or "attribution 4.0" in raw
        or "attribution 3.0" in raw
        or "attribution-sharealike" in raw
    )

def search_archive():
    # Ask the Archive search index for explicitly licensed items instead of
    # scanning arbitrary sports videos and hoping their metadata contains rights.
    query = 'mediatype:movies AND (subject:sports OR subject:football OR subject:soccer OR subject:basketball OR subject:volleyball OR subject:tennis OR subject:cricket OR subject:rugby OR subject:ice hockey OR subject:motorsport OR subject:skateboarding OR subject:swimming OR subject:boxing OR subject:athletics OR subject:cycling OR subject:baseball OR subject:handball OR subject:wrestling OR subject:badminton) AND (licenseurl:http*by* OR licenseurl:http*zero* OR licenseurl:http*mark*)'
    params = {"q":query,"fl[]":["identifier","title","creator","licenseurl"],"rows":120,"page":1,"output":"json"}
    items = []
    try:
        response = SESSION.get(IA_SEARCH,params=params,timeout=35)
        response.raise_for_status()
        docs = response.json().get("response",{}).get("docs",[])
        log.info("INTERNET ARCHIVE SEARCH RESULTS: %d",len(docs))
    except Exception as exc:
        log.warning("INTERNET ARCHIVE SEARCH FAILED: %s",str(exc)[:180])
        return items
    random.shuffle(docs)
    checked = 0
    for doc in docs:
        identifier = str(doc.get("identifier") or "")
        if not identifier: continue
        try:
            mr = SESSION.get(IA_META + quote(identifier,safe=""),timeout=30)
            mr.raise_for_status()
            data = mr.json()
            meta = data.get("metadata",{})
            # Require a real highlight phrase in the item's TITLE. Generic sports labels
            # are not enough: they caused gameplay, training and ordinary footage to post.
            title_text = str(meta.get("title") or doc.get("title") or "").lower()
            subjects = meta.get("subject") or []
            if isinstance(subjects, str): subjects = [subjects]
            sports_text = " ".join([title_text] + [str(x) for x in subjects]).lower()
            if not any(term in sports_text for term in TERMS):
                continue
            action_terms = (
                "highlight", "highlights", "best moments", "top moments", "goal", "scored",
                "scoring", "dunk", "slam dunk", "knockout", "tko", "submission",
                "match point", "matchpoint", "winning point", "game winner", "buzzer beater",
                "last second", "final lap", "finish line", "sprint finish", "overtake",
                "great save", "amazing save", "incredible save", "penalty kick", "free kick",
                "bicycle kick", "rally", "ace", "home run", "touchdown", "trick shot",
                "skill move", "spectacular", "record breaking", "world record"
            )
            unwanted_terms = (
                "gameplay", "video game", "playstation", "sega", "sports news", "news report",
                "news bulletin", "breaking news", "press conference", "interview",
                "commentary", "analysis", "preview", "talk show", "podcast",
                "studio discussion", "transfer news", "rumours", "rumors",
                "documentary", "biography", "training", "practice", "tutorial"
            )
            if any(term in sports_text for term in unwanted_terms):
                continue
            # Crucial quality gate: the title itself must identify a highlight/action.
            if not any(term in title_text for term in action_terms):
                log.info("SKIP: no explicit highlight/action in title: %s", title_text[:100])
                continue
            # Archive.org search records often omit license fields; read the item metadata first.
            license_parts = []
            indexed_license = doc.get("licenseurl")
            if isinstance(indexed_license,list): license_parts.extend(str(x) for x in indexed_license)
            elif indexed_license: license_parts.append(str(indexed_license))
            for field in ("licenseurl","rights","license","access-restricted-item"):
                value = meta.get(field)
                if isinstance(value,list): license_parts.extend(str(x) for x in value)
                elif value: license_parts.append(str(value))
            full_license = " | ".join(dict.fromkeys(license_parts))
            if not license_ok(full_license):
                continue
            files = data.get("files",[])
            candidates = []
            for f in files:
                name = str(f.get("name") or "")
                fmt = str(f.get("format") or "").lower()
                size = int(f.get("size") or 0)
                if name.lower().endswith((".mp4",".m4v",".mov")) and size and size <= MAX_SIZE:
                    candidates.append((name,size,fmt))
            if not candidates: continue
            candidates.sort(key=lambda x:(0 if ("mpeg4" in x[2] or "h.264" in x[2]) else 1,x[1]))
            filename,size,fmt = candidates[0]
            url = "https://archive.org/download/" + quote(identifier,safe="") + "/" + quote(filename,safe="")
            items.append({"url":url,"title":str(meta.get("title") or doc.get("title") or identifier),
                "page_url":"https://archive.org/details/" + quote(identifier,safe=""),
                "license":full_license,"license_url":full_license,
                "artist":str(meta.get("creator") or doc.get("creator") or "Internet Archive"),
                "size":size,"source":"Internet Archive"})
            if len(items) >= 35: break
        except Exception as exc:
            checked += 1
            log.info("ARCHIVE ITEM SKIPPED %s: %s",identifier,str(exc)[:120])
    log.info("INTERNET ARCHIVE LICENSED VIDEOS: %d",len(items))
    return items

def search_commons():
    session = requests.Session()
    session.headers.update({"User-Agent":UA,"Accept":"application/json"})
    found = {}
    params = {"action":"query","format":"json","generator":"search","gsrnamespace":6,
        "gsrsearch":"filemime:video (football OR soccer OR basketball OR tennis OR volleyball OR hockey OR athletics OR motorsport OR boxing OR rugby)",
        "gsrlimit":30,"prop":"imageinfo","iiprop":"url|size|mime|extmetadata"}
    try:
        response = session.get(API,params=params,timeout=35)
        response.raise_for_status()
        pages = response.json().get("query",{}).get("pages",{})
        for page in pages.values():
            info = (page.get("imageinfo") or [{}])[0]
            url,mime = info.get("url",""),str(info.get("mime","")).lower()
            if not url or not mime.startswith("video/"): continue
            meta = info.get("extmetadata") or {}
            short = str((meta.get("LicenseShortName") or {}).get("value") or "")
            usage = str((meta.get("UsageTerms") or {}).get("value") or "")
            lic_url = str((meta.get("LicenseUrl") or {}).get("value") or "")
            if not license_ok(lic_url or short or usage): continue
            size = int(info.get("size") or 0)
            if size > MAX_SIZE: continue
            title = page.get("title","Sports video")
            clean_url = url.split("?",1)[0]
            found[clean_url] = {"url":clean_url,"title":title.replace("File:",""),
                "page_url":"https://commons.wikimedia.org/wiki/" + quote(title.replace(" ","_")),
                "license":short or usage or "Creative Commons","license_url":lic_url,
                "artist":str((meta.get("Artist") or {}).get("value") or "Wikimedia Commons"),
                "size":size,"source":"Wikimedia Commons"}
    except Exception as exc:
        log.warning("WIKIMEDIA FALLBACK FAILED: %s",str(exc)[:180])
    results = list(found.values())
    random.shuffle(results)
    log.info("WIKIMEDIA LICENSED VIDEOS: %d",len(results))
    return results

def search_videos():
    items = search_archive()
    if items: return items
    log.warning("No eligible Internet Archive videos; trying Wikimedia Commons.")
    return search_commons()

def download_video(item, folder):
    suffix = Path(item["url"].split("?")[0]).suffix.lower()
    if suffix not in (".mp4",".webm",".ogv",".mov",".m4v"): suffix = ".video"
    path = Path(folder) / ("commons_video" + suffix)
    try:
        with SESSION.get(item["url"], stream=True, timeout=(20,90)) as r:
            r.raise_for_status()
            total = 0
            with path.open("wb") as out:
                for chunk in r.iter_content(1024*1024):
                    if not chunk: continue
                    total += len(chunk)
                    if total > MAX_SIZE: raise ValueError("Video exceeds upload limit")
                    out.write(chunk)
        return path if path.exists() and path.stat().st_size else None
    except Exception as exc:
        log.warning("DOWNLOAD FAILED: %s", str(exc)[:180])
        path.unlink(missing_ok=True)
        return None

def probe(path):
    cmd = ["ffprobe","-v","error","-show_entries","stream=codec_type,width,height:format=duration","-of","json",str(path)]
    try:
        data = json.loads(subprocess.run(cmd,capture_output=True,text=True,check=True,timeout=30).stdout)
        stream = next(s for s in data.get("streams",[]) if s.get("codec_type")=="video")
        return {"width":int(stream.get("width") or 0),"height":int(stream.get("height") or 0),"duration":float(data["format"]["duration"])}
    except Exception as exc:
        log.warning("VIDEO PROBE FAILED: %s",str(exc)[:160])
        return None

def add_logo(path):
    if not LOGO_FILE.exists():
        log.error("LOGO FILE MISSING: %s", LOGO_FILE)
        return None
    out = path.with_name("sports_1xbet.mp4")
    # Map the filtered video stream ([v]), not the unfiltered original input.
    fc = "[1:v]crop=iw:103:0:157,scale=140:-1[logo];[0:v][logo]overlay=W-w-18:18:format=auto[v]"
    cmd = ["ffmpeg","-y","-i",str(path),"-i",str(LOGO_FILE),"-filter_complex",fc,
           "-map","[v]","-map","0:a?","-c:v","libx264","-preset","veryfast","-crf","22",
           "-c:a","aac","-b:a","128k","-movflags","+faststart",str(out)]
    try:
        subprocess.run(cmd,capture_output=True,text=True,check=True,timeout=240)
        if out.exists() and out.stat().st_size:
            log.info("LOGO OVERLAY SUCCESS: %s bytes", out.stat().st_size)
            return out
        log.error("LOGO OUTPUT FILE WAS NOT CREATED")
    except Exception as exc:
        detail = getattr(exc, "stderr", "") or str(exc)
        log.warning("LOGO OVERLAY FAILED: %s", str(detail)[-900:])
    return None

def caption(item):
    # Keep the referral URL on a dedicated inline button, not in the caption.
    return "🎥 لحظه‌ای هیجان‌انگیز از دنیای ورزش!"

def send(path,item):
    try:
        with path.open("rb") as video:
            r = requests.post("https://api.telegram.org/bot"+TOKEN+"/sendVideo",
                data={"chat_id":CHANNEL,"caption":caption(item),"supports_streaming":"true",
                      "reply_markup":json.dumps({"inline_keyboard":[[{"text":"ورود به وان ایکس","url":ONE_XBET_URL}]]},ensure_ascii=False)},
                files={"video":(path.name,video,"video/mp4")},timeout=240)
        result = r.json()
        if r.ok and result.get("ok") is True:
            log.info("TELEGRAM PUBLISHED: message_id=%s",result.get("result",{}).get("message_id"))
            return True
        log.error("TELEGRAM ERROR %s: %s",r.status_code,str(result)[:400])
    except Exception as exc: log.error("SEND ERROR: %s",str(exc)[:200])
    return False

def main():
    log.info("SPORTS BOT STARTED | sports-only | short Persian caption | one 1xBet link | cookies=disabled")
    if not DRY_RUN and (not TOKEN or not CHANNEL): raise RuntimeError("Missing TELEGRAM_TOKEN or CHANNEL_ID secret")
    if not LOGO_FILE.exists(): raise RuntimeError("1xbet_logo.png missing from repository")
    history = load_history()
    used = set(history.get("videos",[]))
    items = [x for x in search_videos() if key(x["url"]) not in used]
    log.info("NEW LICENSED VIDEOS: %d",len(items))
    posted = 0
    for item in items:
        log.info("CHECKING: %s | %s | %s",item["title"][:100],item["license"],item.get("source",""))
        with tempfile.TemporaryDirectory(prefix="sports-") as folder:
            original = download_video(item,folder)
            if not original: continue
            info = probe(original)
            if not info: continue
            if info["width"] < MIN_WIDTH or not MIN_DURATION <= info["duration"] <= MAX_DURATION:
                log.info("SKIP: unsuitable video dimensions/duration")
                continue
            branded = add_logo(original)
            if not branded: continue
            if branded.stat().st_size > MAX_SIZE: continue
            if DRY_RUN:
                log.info("DRY RUN OK: %s | %.1fs | %sx%s",item["title"],info["duration"],info["width"],info["height"])
                return
            if send(branded,item):
                history["videos"].append(key(item["url"]))
                save_history(history)
                posted += 1
                if posted >= MAX_POSTS: break
    log.info("FINISHED | POSTED: %d",posted)

if __name__ == "__main__":
    main()
