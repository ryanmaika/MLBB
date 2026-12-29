import os
import json
import time
import datetime
import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

ACTION = os.environ["REVIEW_ACTION"]       # "approve" atau "reject"
VIDEO_ID = os.environ["REVIEW_VIDEO_ID"]
CHAT_ID = os.environ["REVIEW_CHAT_ID"]
MESSAGE_ID = os.environ["REVIEW_MESSAGE_ID"]

YOUTUBE_CLIENT_ID = os.environ["YOUTUBE_CLIENT_ID"]
YOUTUBE_CLIENT_SECRET = os.environ["YOUTUBE_CLIENT_SECRET"]
YOUTUBE_REFRESH_TOKEN = os.environ["YOUTUBE_REFRESH_TOKEN"]
TG_BOT_TOKEN = os.environ["TG_BOT_TOKEN"]

BSKY_HANDLE = os.environ.get("BSKY_HANDLE", "")
BSKY_APP_PASSWORD = os.environ.get("BSKY_APP_PASSWORD", "")
THREADS_USER_ID = os.environ.get("THREADS_USER_ID", "")
THREADS_ACCESS_TOKEN = os.environ.get("THREADS_ACCESS_TOKEN", "")
FB_PAGE_ID = os.environ.get("FB_PAGE_ID", "")
FB_ACCESS_TOKEN = os.environ.get("FB_ACCESS_TOKEN", "")

HISTORY_FILE = "history.json"


def get_youtube_client():
    creds = Credentials(
        token=None,
        refresh_token=YOUTUBE_REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=YOUTUBE_CLIENT_ID,
        client_secret=YOUTUBE_CLIENT_SECRET,
    )
    return build("youtube", "v3", credentials=creds)


def get_caption(video_id):
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("pending_posts", {}).get(video_id, "Momen MLBB terbaru! Tonton sampai habis 🔥")
    return "Momen MLBB terbaru! Tonton sampai habis 🔥"


def post_to_bluesky(caption, yt_url):
    if not (BSKY_HANDLE and BSKY_APP_PASSWORD):
        return "Skip"
    try:
        s = requests.post(
            "https://bsky.social/xrpc/com.atproto.server.createSession",
            json={"identifier": BSKY_HANDLE, "password": BSKY_APP_PASSWORD},
            timeout=15,
        )
        s.raise_for_status()
        did, jwt = s.json()["did"], s.json()["accessJwt"]

        prefix = f"{caption}\n\n"
        full_text = f"{prefix}{yt_url}"
        b_start = len(prefix.encode("utf-8"))
        b_end = b_start + len(yt_url.encode("utf-8"))

        record = {
            "$type": "app.bsky.feed.post",
            "text": full_text,
            "createdAt": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "facets": [{
                "index": {"byteStart": b_start, "byteEnd": b_end},
                "features": [{"$type": "app.bsky.richtext.facet#link", "uri": yt_url}],
            }],
        }
        r = requests.post(
            "https://bsky.social/xrpc/com.atproto.repo.createRecord",
            headers={"Authorization": f"Bearer {jwt}"},
            json={"repo": did, "collection": "app.bsky.feed.post", "record": record},
            timeout=15,
        )
        r.raise_for_status()
        return "Berhasil"
    except Exception as e:
        return f"Gagal ({e})"


def post_to_threads(caption, yt_url):
    if not (THREADS_USER_ID and THREADS_ACCESS_TOKEN):
        return "Skip"
    try:
        c = requests.post(
            f"https://graph.threads.net/v1.0/{THREADS_USER_ID}/threads",
            data={"media_type": "TEXT", "text": f"{caption}\n\n{yt_url}", "access_token": THREADS_ACCESS_TOKEN},
            timeout=20,
        )
        c.raise_for_status()
        time.sleep(3)
        p = requests.post(
            f"https://graph.threads.net/v1.0/{THREADS_USER_ID}/threads_publish",
            data={"creation_id": c.json()["id"], "access_token": THREADS_ACCESS_TOKEN},
            timeout=20,
        )
        p.raise_for_status()
        return "Berhasil"
    except Exception as e:
        return f"Gagal ({e})"


def post_to_fb_page(caption, yt_url):
    if not (FB_PAGE_ID and FB_ACCESS_TOKEN):
        return "Skip"
    try:
        r = requests.post(
            f"https://graph.facebook.com/v21.0/{FB_PAGE_ID}/feed",
            data={
                "message": f"{caption}\n\n#mlbb #mobilelegends #mlbbindonesia",
                "link": yt_url,
                "access_token": FB_ACCESS_TOKEN,
            },
            timeout=20,
        )
        r.raise_for_status()
        return "Berhasil"
    except Exception as e:
        return f"Gagal ({e})"


def main():
    youtube = get_youtube_client()
    yt_url = f"https://youtube.com/shorts/{VIDEO_ID}"

    if ACTION == "approve":
        youtube.videos().update(
            part="status",
            body={
                "id": VIDEO_ID,
                "status": {
                    "privacyStatus": "public",
                    "selfDeclaredMadeForKids": False,
                },
            },
        ).execute()

        caption = get_caption(VIDEO_ID)
        bsky = post_to_bluesky(caption, yt_url)
        threads = post_to_threads(caption, yt_url)
        fb = post_to_fb_page(caption, yt_url)

        status_text = (
            f"✅ *Sukses Rilis (Approve)!*\n\n"
            f"📺 YouTube: {yt_url}\n"
            f"🦋 Bluesky: {bsky}\n"
            f"🧵 Threads: {threads}\n"
            f"📘 FB Page: {fb}"
        )

    elif ACTION == "reject":
        youtube.videos().delete(id=VIDEO_ID).execute()
        status_text = f"❌ *Sukses Hapus (Reject)!*\nVideo `{VIDEO_ID}` berhasil dihapus dari YouTube dan tidak diposting ke media sosial."
    else:
        return

    # Hapus tombol agar tidak diklik dua kali
    requests.post(
        f"https://api.telegram.org/bot{TG_BOT_TOKEN}/editMessageReplyMarkup",
        json={"chat_id": CHAT_ID, "message_id": int(MESSAGE_ID), "reply_markup": {"inline_keyboard": []}},
        timeout=15,
    )

    # Kirim balasan konfirmasi ke Telegram
    requests.post(
        f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
        json={
            "chat_id": CHAT_ID,
            "reply_to_message_id": int(MESSAGE_ID),
            "text": status_text,
            "parse_mode": "Markdown",
        },
        timeout=15,
    )


if __name__ == "__main__":
    main()
