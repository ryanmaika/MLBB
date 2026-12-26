import os
import json
import time
import hashlib
import requests
import feedparser
from io import BytesIO
from PIL import Image
from atproto import Client as BskyClient
from google import genai

# --- KONFIGURASI ENVIRONMENT (GITHUB SECRETS) ---
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

# Bluesky
BSKY_HANDLE = os.environ["BSKY_HANDLE"]
BSKY_APP_PASSWORD = os.environ["BSKY_APP_PASSWORD"]

# Facebook Page
FB_PAGE_ID = os.environ["FB_PAGE_ID"]
FB_ACCESS_TOKEN = os.environ["FB_ACCESS_TOKEN"]

# Threads
THREADS_USER_ID = os.environ["THREADS_USER_ID"]
THREADS_ACCESS_TOKEN = os.environ["THREADS_ACCESS_TOKEN"]

POSTED_FILE = "data/posted_ids.json"

RSS_URLS = [
    "https://news.google.com/rss/search?q=site:mobilelegends.com+patch+notes+when:7d&hl=en&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=(MLBB+OR+%22Mobile+Legends%22)+(patch+notes+OR+MPL+ID+OR+update)+when:1d&hl=id&gl=ID&ceid=ID:id",
]

gemini = genai.Client(api_key=GEMINI_API_KEY)


def load_posted():
    if os.path.exists(POSTED_FILE):
        with open(POSTED_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()


def save_posted(posted_set):
    os.makedirs(os.path.dirname(POSTED_FILE), exist_ok=True)
    # Simpan maksimal 300 ID terakhir agar file JSON tetap ringan
    with open(POSTED_FILE, "w", encoding="utf-8") as f:
        json.dump(list(posted_set)[-300:], f, indent=2)


def get_new_updates(posted_ids):
    items = []
    for url in RSS_URLS:
        feed = feedparser.parse(url)
        for entry in feed.entries[:5]:
            raw_id = entry.get("id") or entry.get("link") or entry.get("title")
            uid = hashlib.md5(raw_id.encode("utf-8")).hexdigest()
            if uid not in posted_ids:
                items.append({
                    "id": uid,
                    "title": entry.get("title", ""),
                    "summary": entry.get("summary", ""),
                    "link": entry.get("link", ""),
                })
    return items


def generate_caption(item):
    prompt = f"""
Kamu adalah admin akun komunitas Mobile Legends: Bang Bang (MLBB) Indonesia.
Buat satu postingan pendek (maksimal 260 karakter) dalam Bahasa Indonesia santai ala player MLBB beneran berdasarkan berita resmi berikut:

Judul: {item['title']}
Ringkasan: {item['summary']}

ATURAN:
- Hanya gunakan fakta dari Judul dan Ringkasan di atas. DILARANG mengarang angka buff/nerf atau skor.
- Jangan pakai sapaan klise AI seperti "Halo gamers!".
- Maksimal 2 hashtag di akhir (misal #MLBB #MobileLegends).
"""
    resp = gemini.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    return resp.text.strip()


def compress_image_bytes(img_url, max_bytes=950_000):
    """Download gambar asli hero/banner dan kompres otomatis jika > 950KB untuk Bluesky."""
    r = requests.get(img_url, timeout=15)
    r.raise_for_status()
    img = Image.open(BytesIO(r.content)).convert("RGB")
    buf = BytesIO()
    quality = 90
    while quality >= 40:
        buf.seek(0)
        buf.truncate()
        img.save(buf, format="JPEG", quality=quality)
        if buf.tell() <= max_bytes:
            return buf.getvalue()
        quality -= 10
    return buf.getvalue()


def post_bluesky(text, img_url=None, alt_text="Mobile Legends"):
    client = BskyClient()
    client.login(BSKY_HANDLE, BSKY_APP_PASSWORD)
    if img_url:
        img_bytes = compress_image_bytes(img_url)
        client.send_image(text=text, image=img_bytes, image_alt=alt_text)
    else:
        client.send_post(text=text)
    print("[Bluesky] Berhasil dipost.")


def post_facebook_page(text, img_url=None):
    if img_url:
        url = f"https://graph.facebook.com/v21.0/{FB_PAGE_ID}/photos"
        payload = {"url": img_url, "caption": text, "access_token": FB_ACCESS_TOKEN}
    else:
        url = f"https://graph.facebook.com/v21.0/{FB_PAGE_ID}/feed"
        payload = {"message": text, "access_token": FB_ACCESS_TOKEN}
    r = requests.post(url, data=payload, timeout=15)
    r.raise_for_status()
    print("[Facebook Page] Berhasil dipost.")


def post_threads(text, img_url=None):
    # Step 1: Buat container
    create_url = f"https://graph.threads.net/v1.0/{THREADS_USER_ID}/threads"
    payload = {"text": text, "access_token": THREADS_ACCESS_TOKEN}
    if img_url:
        payload["media_type"] = "IMAGE"
        payload["image_url"] = img_url
    else:
        payload["media_type"] = "TEXT"

    r1 = requests.post(create_url, data=payload, timeout=15)
    r1.raise_for_status()
    creation_id = r1.json()["id"]

    # Step 2: Publish container
    pub_url = f"https://graph.threads.net/v1.0/{THREADS_USER_ID}/threads_publish"
    r2 = requests.post(
        pub_url,
        data={"creation_id": creation_id, "access_token": THREADS_ACCESS_TOKEN},
        timeout=15,
    )
    r2.raise_for_status()
    print("[Threads] Berhasil dipost.")


def main():
    posted_ids = load_posted()
    updates = get_new_updates(posted_ids)

    if not updates:
        print("Tidak ada update resmi MLBB baru.")
        return

    # Proses maksimal 3 update per run agar tidak spam
    for item in updates[:3]:
        caption = generate_caption(item)
        print(f"Memposting: {item['title']}\n-> {caption}\n")

        try:
            post_bluesky(caption)
        except Exception as e:
            print(f"[Bluesky Error] {e}")

        try:
            post_facebook_page(caption)
        except Exception as e:
            print(f"[Facebook Error] {e}")

        try:
            post_threads(caption)
        except Exception as e:
            print(f"[Threads Error] {e}")

        posted_ids.add(item["id"])
        time.sleep(5)

    save_posted(posted_ids)


if __name__ == "__main__":
    main()
