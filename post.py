import os
import json
import random
import hashlib
import logging
import subprocess
import tempfile
from pathlib import Path

import requests
import yt_dlp

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
log = logging.getLogger("SPORTS_MOMENTS_BOT")

TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
CHANNEL = (os.getenv("CHANNEL_ID") or os.getenv("VIDEO_CHANNEL_ID") or "").strip()
DRY_RUN = os.getenv("DRY_RUN", "false").lower() == "true"

# Optional Netscape-format YouTube cookies supplied as a GitHub Actions secret.
COOKIE_TEXT = os.getenv("YOUTUBE_COOKIES", "").strip()
COOKIE_FILE = None
if COOKIE_TEXT:
    COOKIE_FILE = Path(tempfile.gettempdir()) / "youtube-cookies.txt"
    COOKIE_FILE.write_text(COOKIE_TEXT + "\n", encoding="utf-8")
    COOKIE_FILE.chmod(0o600)
    log.info("YouTube cookies loaded from Actions secret.")
else:
    log.warning("YOUTUBE_COOKIES secret is not configured; YouTube may block automated access.")

HISTORY_FILE = Path("goals_sent.json")
MIN_DURATION = 5
MAX_DURATION = 120
MIN_WIDTH = 480
MAX_SIZE = 45 * 1024 * 1024
MIN_VIEWS = 5000
MAX_POSTS = 1
MAX_SEARCH_RESULTS = 20
MAX_DETAILS = 45

SEARCH_QUERIES = [
    "best sports moments highlights Creative Commons",
    "basketball amazing dunks and skills Creative Commons",
    "tennis incredible rallies and shots Creative Commons",
    "cricket amazing catches and moments Creative Commons",
    "rugby amazing tries and moments Creative Commons",
    "motorsport racing amazing overtakes Creative Commons",
    "gymnastics and skateboarding amazing tricks Creative Commons",
    "football funny moments bloopers Creative Commons",
    "funniest football fails Creative Commons",
    "goalkeeper funny moments Creative Commons",
    "basketball funny moments fails Creative Commons",
    "volleyball funny moments bloopers Creative Commons",
    "tennis funny moments unexpected moments Creative Commons",
    "athlete fails funny sports moments Creative Commons",
    "unexpected hilarious sports moments Creative Commons",
    "football skills funny moments Creative Commons",
    "sports bloopers best moments Creative Commons",
    "funny referee moments sports Creative Commons",
]

BLOCKED_WORDS = [
    "full match", "full game", "full replay", "press conference",
    "interview", "podcast", "news", "reaction", "analysis",
    "live stream", "livestream", "full event",
]

SPORTS_WORDS = [
    "sport", "sports", "football", "soccer", "basketball",
    "volleyball", "tennis", "goalkeeper", "referee", "athlete", "rugby", "cricket", "motorsport", "racing", "gymnastics", "skateboarding", "swimming", "boxing", "hockey",
    "bloopers", "sports fails", "فوتبال", "بسکتبال", "والیبال",
    "تنیس", "ورزش", "گل", "داور",
]

FUN_WORDS = [
    "funny", "hilarious", "fail", "fails", "bloopers", "crazy",
    "unexpected", "amazing", "insane", "epic", "comedy", "highlights", "skills", "goals", "saves", "dunks", "tricks", "celebrations", "incredible", "spectacular", "best moments",
    "خنده دار", "طنز", "سوتی", "باحال",
]


def load_history():
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("videos"), list):
            return data
    except (OSError, ValueError, TypeError):
        pass
    return {"videos": []}


def save_history(history):
    history["videos"] = list(dict.fromkeys(history.get("videos", [])))[-5000:]
    tmp = HISTORY_FILE.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(history, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp, HISTORY_FILE)


def make_key(url):
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def search_videos():
    candidates, seen = [], set()
    queries = SEARCH_QUERIES[:]
    random.shuffle(queries)

    for query in queries[:8]:
        log.info("SEARCH: %s", query)
        options = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "skip_download": True,
            "ignoreerrors": True,
        **({"cookiefile": str(COOKIE_FILE)} if COOKIE_FILE else {}),
            "socket_timeout": 20,
            **({"cookiefile": str(COOKIE_FILE)} if COOKIE_FILE else {}),
        }
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                result = ydl.extract_info(
                    f"ytsearch{MAX_SEARCH_RESULTS}:{query}",
                    download=False,
                )
            for entry in (result or {}).get("entries") or []:
                if not entry:
                    continue
                video_id = entry.get("id")
                url = entry.get("webpage_url") or (
                    f"https://www.youtube.com/watch?v={video_id}" if video_id else None
                )
                if url and url not in seen:
                    seen.add(url)
                    candidates.append(url)
        except Exception as exc:
            log.warning("SEARCH FAILED: %s", str(exc)[:200])

    log.info("FOUND CANDIDATES: %d", len(candidates))
    return candidates


def get_video_info(url):
    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "socket_timeout": 25,
        "ignoreerrors": True,
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            return ydl.extract_info(url, download=False)
    except Exception as exc:
        log.warning("INFO ERROR: %s", str(exc)[:180])
        return None


def license_allowed(info):
    license_name = str(info.get("license") or "").lower()
    # Only videos explicitly marked for reuse are eligible.
    return "creative commons" in license_name or "cc by" in license_name


def is_valid(info):
    if not isinstance(info, dict):
        return False
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        return False

    title = str(info.get("title") or "").lower()
    description = str(info.get("description") or "").lower()
    if any(word in title for word in BLOCKED_WORDS):
        return False

    content = title + " " + description[:1200]
    if not any(word in content for word in SPORTS_WORDS):
        return False
    if not any(word in content for word in FUN_WORDS):
        return False

    try:
        duration = float(info.get("duration"))
        views = int(info.get("view_count") or 0)
    except (TypeError, ValueError):
        return False

    if not MIN_DURATION <= duration <= MAX_DURATION:
        return False
    if views < MIN_VIEWS:
        return False
    if not license_allowed(info):
        log.info("SKIP: no explicit Creative Commons license: %s", title[:90])
        return False

    formats = info.get("formats") or []
    if not any(
        f.get("vcodec") != "none" and (f.get("height") or 0) >= MIN_WIDTH
        for f in formats
    ):
        return False
    return True


def popularity_score(info):
    views = int(info.get("view_count") or 0)
    likes = int(info.get("like_count") or 0)
    comments = int(info.get("comment_count") or 0)
    title = str(info.get("title") or "").lower()
    bonus = sum(1 for word in FUN_WORDS if word in title)
    return views + likes * 25 + comments * 12 + bonus * 10000


def find_best_videos(history):
    used = set(history.get("videos", []))
    results = []
    for url in search_videos()[:MAX_DETAILS]:
        if make_key(url) in used:
            continue
        info = get_video_info(url)
        if not is_valid(info):
            continue
        info["_source_url"] = url
        info["_score"] = popularity_score(info)
        results.append(info)
        log.info(
            "CANDIDATE: %s | VIEWS: %s | LICENSE: %s",
            str(info.get("title"))[:90],
            info.get("view_count"),
            info.get("license"),
        )
    results.sort(key=lambda item: item["_score"], reverse=True)
    return results


def download_video(url, folder):
    template = str(Path(folder) / "sports.%(ext)s")
    options = {
        "format": "bv*[height<=1080]+ba/b[height<=1080]/best",
        "outtmpl": template,
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 35,
        "retries": 3,
        "fragment_retries": 3,
        **({"cookiefile": str(COOKIE_FILE)} if COOKIE_FILE else {}),
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.download([url])
        files = [
            path for path in Path(folder).glob("sports.*")
            if path.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}
        ]
        return files[0] if files else None
    except Exception as exc:
        log.warning("DOWNLOAD ERROR: %s", str(exc)[:220])
        return None


def probe_video(path):
    command = [
        "ffprobe", "-v", "error", "-show_entries",
        "stream=codec_type,width,height:format=duration",
        "-of", "json", str(path),
    ]
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, check=True, timeout=30
        )
        data = json.loads(result.stdout)
        video_stream = next(
            stream for stream in data.get("streams", [])
            if stream.get("codec_type") == "video"
        )
        return {
            "width": int(video_stream.get("width") or 0),
            "height": int(video_stream.get("height") or 0),
            "duration": float(data["format"]["duration"]),
        }
    except Exception as exc:
        log.warning("VIDEO PROBE FAILED: %s", str(exc)[:150])
        return None


def create_caption(info):
    title = str(info.get("title") or "لحظه جذاب ورزشی").strip()
    uploader = str(info.get("uploader") or info.get("channel") or "نامشخص")
    source = str(info.get("webpage_url") or info.get("_source_url") or "")
    return (
        "لحظه جذاب ورزشی\n\n"
        f"{title[:220]}\n"
        f"منبع: {uploader[:80]}\n"
        f"لینک اصلی: {source[:500]}"
    )[:1024]


def add_1x_watermark(video_path):
    output_path = video_path.with_name("sports_1x.mp4")
    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    video_filter = (
        f"drawtext=fontfile={font_path}:text=1x:"
        "fontcolor=white:fontsize=44:"
        "box=1:boxcolor=0x00A650@0.88:boxborderw=12:"
        "x=w-tw-24:y=24"
    )
    command = [
        "ffmpeg", "-y", "-i", str(video_path),
        "-vf", video_filter,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart", str(output_path),
    ]
    try:
        subprocess.run(command, capture_output=True, text=True, check=True, timeout=240)
        if output_path.exists() and output_path.stat().st_size > 0:
            return output_path
    except Exception as exc:
        log.warning("1X WATERMARK FAILED: %s", str(exc)[:200])
    return None

def send_to_telegram(video_path, info):
    endpoint = f"https://api.telegram.org/bot{TOKEN}/sendVideo"
    try:
        with video_path.open("rb") as video:
            response = requests.post(
                endpoint,
                data={
                    "chat_id": CHANNEL,
                    "caption": create_caption(info),
                    "supports_streaming": "true",
                },
                files={"video": (video_path.name, video, "video/mp4")},
                timeout=240,
            )
        try:
            result = response.json()
        except ValueError:
            result = {}
        if response.ok and result.get("ok") is True:
            log.info("TELEGRAM PUBLISHED: message_id=%s", result.get("result", {}).get("message_id"))
            return True
        log.error("TELEGRAM ERROR %s: %s", response.status_code, str(result)[:500])
    except Exception as exc:
        log.error("SEND ERROR: %s", str(exc)[:220])
    return False


def main():
    log.info("SPORTS HIGHLIGHTS BOT STARTED | no stickers")
    if not DRY_RUN and (not TOKEN or not CHANNEL):
        raise RuntimeError("Missing TELEGRAM_TOKEN or CHANNEL_ID GitHub secret.")

    history = load_history()
    candidates = find_best_videos(history)
    log.info("VALID NEW VIDEOS: %d", len(candidates))

    posted = 0
    for info in candidates:
        url = info["_source_url"]
        key = make_key(url)
        log.info("TRYING: %s", info.get("title"))

        with tempfile.TemporaryDirectory(prefix="sports-video-") as folder:
            original = download_video(url, folder)
            if not original:
                continue

            watermarked = add_1x_watermark(original)
            if not watermarked:
                log.warning("SKIP: could not apply 1x watermark")
                continue
            original = watermarked

            metadata = probe_video(original)
            if not metadata:
                continue
            if metadata["width"] < MIN_WIDTH:
                log.info("SKIP: video resolution too low")
                continue
            if not MIN_DURATION <= metadata["duration"] <= MAX_DURATION:
                log.info("SKIP: video duration outside allowed range")
                continue
            if original.stat().st_size > MAX_SIZE:
                log.info("SKIP: file exceeds Telegram upload limit")
                continue

            if DRY_RUN:
                log.info("DRY RUN OK: %s", info.get("title"))
                return

            if send_to_telegram(original, info):
                history["videos"].append(key)
                save_history(history)
                posted += 1
                if posted >= MAX_POSTS:
                    break

    log.info("FINISHED | POSTED: %d", posted)


if __name__ == "__main__":
    main()
