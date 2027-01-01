import os
import json
import glob
import time
import hashlib
import tempfile
from pathlib import Path

import requests
import yt_dlp

ACCOUNTS = [
    "https://www.instagram.com/kryvanto.ai/",
    "https://www.instagram.com/getroastedai/",
]
HISTORY = Path("tgclips_sent.json")
MAX_BYTES = 49 * 1024 * 1024
MAX_PER_PROFILE = 15
VIDEO_CHANNEL = os.getenv("VIDEO_CHANNEL_ID") or os.getenv("CHANNEL_ID")
TOKEN = os.getenv("TELEGRAM_TOKEN")
DRY_RUN = os.getenv("DRY_RUN", "false").lower() == "true"
API = f"https://api.telegram.org/bot{TOKEN}/"

def log(*args):
    print("[instagram-bot]", *args, flush=True)

def load_history():
    try:
        data = json.loads(HISTORY.read_text(encoding="utf-8"))
        return set(data.get("keys", [])) if isinstance(data, dict) else set()
    except Exception:
        return set()

def save_history(keys):
    HISTORY.write_text(
        json.dumps({"keys": sorted(keys)[-4000:]}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

def cookie_file():
    raw = os.getenv("INSTAGRAM_COOKIES", "").strip()
    if not raw:
        return None
    f = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".txt", delete=False)
    f.write(raw)
    f.close()
    return f.name

def ydl_options(cookie_path=None, download=False, outdir=None):
    opts = {
        "quiet": False,
        "no_warnings": False,
        "ignoreerrors": True,
        "noplaylist": False,
        "playlistend": MAX_PER_PROFILE,
        "extract_flat": False,
        "format": "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/best",
        "merge_output_format": "mp4",
        "postprocessors": [{"key": "FFmpegVideoConvertor", "preferedformat": "mp4"}],
        "retries": 2,
        "fragment_retries": 2,
        "socket_timeout": 30,
    }
    if cookie_path:
        opts["cookiefile"] = cookie_path
    if download and outdir:
        opts["outtmpl"] = str(Path(outdir) / "%(id)s.%(ext)s")
    else:
        opts["skip_download"] = True
    return opts

def get_entries(profile, cookie_path):
    log("Scanning:", profile)
    with yt_dlp.YoutubeDL(ydl_options(cookie_path)) as ydl:
        info = ydl.extract_info(profile, download=False)
    if not info:
        return []
    entries = info.get("entries") or [info]
    result = []
    for item in entries:
        if not item or item.get("_type") == "playlist":
            continue
        url = item.get("webpage_url") or item.get("original_url")
        if not url and item.get("id"):
            url = f"https://www.instagram.com/reel/{item['id']}/"
        if not url:
            continue
        media_id = str(item.get("id") or url.rstrip("/").split("/")[-1])
        result.append({
            "id": media_id,
            "url": url,
            "key": f"instagram:{media_id}",
            "timestamp": item.get("timestamp") or 0,
            "title": item.get("title") or "",
        })
    result.sort(key=lambda x: x["timestamp"], reverse=True)
    log("Found video entries:", len(result))
    return result

def locate_video(info, outdir, media_id):
    candidates = []
    if info:
        requested = info.get("requested_downloads") or []
        for item in requested:
            if item.get("filepath"):
                candidates.append(item["filepath"])
        if info.get("_filename"):
            candidates.append(info["_filename"])
    candidates += glob.glob(str(Path(outdir) / f"{media_id}.*"))
    for name in candidates:
        p = Path(name)
        if p.is_file() and p.suffix.lower() in {".mp4", ".m4v", ".mov", ".mkv", ".webm"}:
            return p
    return None

def download_video(entry, cookie_path, outdir):
    log("Downloading:", entry["key"])
    with yt_dlp.YoutubeDL(ydl_options(cookie_path, download=True, outdir=outdir)) as ydl:
        info = ydl.extract_info(entry["url"], download=True)
        path = locate_video(info, outdir, entry["id"])
    if not path:
        log("Download failed / no video file:", entry["key"])
        return None
    size = path.stat().st_size
    log("Downloaded:", path.name, "size:", round(size / 1024 / 1024, 2), "MB")
    if size < 20_000:
        log("Rejected: file is too small")
        return None
    if size > MAX_BYTES:
        log("Rejected: Telegram bot video limit exceeded")
        return None
    return path

def send_video(path):
    endpoint = API + "sendVideo"
    with path.open("rb") as video:
        response = requests.post(
            endpoint,
            data={"chat_id": VIDEO_CHANNEL, "supports_streaming": "true"},
            files={"video": (path.name, video, "video/mp4")},
            timeout=300,
        )
    log("Telegram response:", response.status_code, response.text[:300])
    return response.ok and response.json().get("ok") is True

def main():
    if not TOKEN or not VIDEO_CHANNEL:
        raise RuntimeError("Set TELEGRAM_TOKEN and VIDEO_CHANNEL_ID (or CHANNEL_ID) in GitHub Secrets.")

    keys = load_history()
    cfile = cookie_file()
    sent = False
    scanned_profiles = 0
    scan_errors = []
    try:
        for profile in ACCOUNTS:
            try:
                entries = get_entries(profile, cfile)
                scanned_profiles += 1
            except Exception as exc:
                scan_errors.append(f"{profile}: {str(exc)[:180]}")
                log("Profile scan failed:", profile, str(exc)[:250])
                continue

            for entry in entries:
                if entry["key"] in keys:
                    continue
                with tempfile.TemporaryDirectory(prefix="ig-video-") as tmp:
                    try:
                        path = download_video(entry, cfile, tmp)
                        if not path:
                            continue
                        digest = "md5:" + hashlib.md5(path.read_bytes()).hexdigest()
                        if digest in keys:
                            log("Duplicate video file; skipping:", entry["key"])
                            keys.add(entry["key"])
                            save_history(keys)
                            continue
                        if DRY_RUN:
                            log("DRY RUN: would send", entry["key"])
                            return
                        if send_video(path):
                            keys.add(entry["key"])
                            keys.add(digest)
                            save_history(keys)
                            log("SUCCESS: posted", entry["key"])
                            sent = True
                            break
                        log("Telegram send failed; item will be retried next run.")
                    except Exception as exc:
                        log("Item failed:", entry["key"], str(exc)[:300])
                if sent:
                    break
            if sent:
                break
    finally:
        if cfile and os.path.exists(cfile):
            os.remove(cfile)

    if scanned_profiles == 0:
        details = " | ".join(scan_errors) or "No profile data returned."
        raise RuntimeError(
            "Could not scan either Instagram profile. If Instagram requires login, "
            "add an INSTAGRAM_COOKIES repository secret. Details: " + details
        )

    if not sent:
        log("No new video posted in this run.")

if __name__ == "__main__":
    main()
