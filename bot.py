import os
import json
import time
import random
import hashlib
import asyncio
import textwrap
from datetime import datetime, timezone
from io import BytesIO

import requests
import feedparser
import edge_tts
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from pilmoji import Pilmoji
from pilmoji.source import Twemoji
from moviepy.editor import ImageClip, AudioFileClip, CompositeAudioClip
from atproto import Client as BskyClient
from google import genai
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# ==========================================
# KONFIGURASI ENVIRONMENT (GITHUB SECRETS)
# ==========================================
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

BSKY_HANDLE = os.environ["BSKY_HANDLE"]
BSKY_APP_PASSWORD = os.environ["BSKY_APP_PASSWORD"]

FB_PAGE_ID = os.environ["FB_PAGE_ID"]
FB_ACCESS_TOKEN = os.environ["FB_ACCESS_TOKEN"]

THREADS_USER_ID = os.environ["THREADS_USER_ID"]
THREADS_ACCESS_TOKEN = os.environ["THREADS_ACCESS_TOKEN"]

YOUTUBE_CLIENT_ID = os.environ.get("YOUTUBE_CLIENT_ID")
YOUTUBE_CLIENT_SECRET = os.environ.get("YOUTUBE_CLIENT_SECRET")
YOUTUBE_REFRESH_TOKEN = os.environ.get("YOUTUBE_REFRESH_TOKEN")

# Protokol dipisah agar tidak berubah jadi link Markdown saat copy-paste
PROTO = "https" + "://"

# File state & aset
POSTED_IDS_FILE = "data/posted_ids.json"
POSTED_HEROES_FILE = "data/posted_heroes.json"
FONT_TITLE_PATH = "assets/Poppins-ExtraBold.ttf"
FONT_BODY_PATH = "assets/Poppins-SemiBold.ttf"
BGM_DIR = "assets/bgm"

# Warna aksen per mode (RGB)
MODE_ACCENT_COLORS = {
    "makro": (56, 189, 248),       # Biru Cyan
    "bedah_hero": (255, 215, 0),   # Kuning Emas
    "lore": (192, 132, 252),       # Ungu
    "update_meta": (251, 113, 133),# Merah-Oranye
    "komunitas": (52, 211, 153),   # Hijau Mint
}

# Pilihan suara narator Bahasa Indonesia
TTS_VOICES = ["id-ID-ArdiNeural", "id-ID-GadisNeural"]

# RSS Khusus Update Resmi Moonton & Event/Esports Asia / SEA
RSS_URLS = [
    PROTO + "news.google.com/rss/search?q=site:mobilelegends.com+patch+notes+when:7d&hl=en&gl=US&ceid=US:en",
    PROTO + "news.google.com/rss/search?q=(MLBB+OR+%22Mobile+Legends%22)+(%22MPL+ID%22+OR+%22MCT+SEA%22+OR+%22MCT+EA%22+OR+%22MPL+PH%22+OR+%22MPL+MY%22+OR+%22event%22)+when:1d&hl=id&gl=ID&ceid=ID:id",
]

gemini = genai.Client(api_key=GEMINI_API_KEY)


# ==========================================
# HELPER: STATE, FONT & PENENTUAN JADWAL
# ==========================================
def load_json_set(path):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()


def save_json_set(path, data_set, max_items=300):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(list(data_set)[-max_items:], f, indent=2)


def load_font(path, size):
    """Pakai font Poppins jika ada, jika tidak otomatis pakai font bawaan Ubuntu."""
    candidates = [
        path,
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def get_current_mode():
    hour_utc = datetime.now(timezone.utc).hour
    if hour_utc == 1:
        return "makro"
    elif hour_utc == 5:
        return "bedah_hero"
    elif hour_utc == 8:
        return "lore"
    elif hour_utc == 11:
        return "update_meta"
    elif hour_utc == 14:
        return "komunitas"
    return "bedah_hero"  # default saat workflow_dispatch manual


# ==========================================
# FETCH DATA ASLI (100+ HERO, BUILD & RSS)
# ==========================================
def fetch_hero_catalog():
    """Ambil daftar 100+ hero + build item asli dari repo GitHub (branch master)."""
    base_raw = PROTO + "raw.githubusercontent.com/Ceplin03/database-mlbb.Mobile-Legends-Bang-Bang/master/"
    hero_url = base_raw + "hero.json"
    build_url = base_raw + "build-item.json"
    catalog = []

    # Muat data build item jika tersedia
    builds_map = {}
    try:
        rb = requests.get(build_url, timeout=15)
        if rb.ok:
            for b in rb.json():
                h_name = (b.get("hero_name") or "").strip().lower()
                if h_name:
                    builds_map[h_name] = b
    except Exception as e:
        print(f"[Build Warning] Gagal memuat build-item.json: {e}")

    # Muat daftar hero & gambar
    try:
        r = requests.get(hero_url, timeout=15)
        r.raise_for_status()
        heroes = r.json()
        for h in heroes:
            name = (h.get("name_hero") or h.get("name") or "").strip()
            img_file = h.get("images-hero")
            roles = h.get("role", [])
            if name and img_file:
                b_info = builds_map.get(name.lower(), {})
                top_builds = b_info.get("top_builds", [])
                core_items = top_builds[0].get("items", []) if top_builds else []
                battle_spell = top_builds[0].get("battle_spell", "") if top_builds else ""

                catalog.append({
                    "name": name,
                    "role": ", ".join(roles) if isinstance(roles, list) else str(roles),
                    "speciality": b_info.get("speciality", []),
                    "core_items": core_items,
                    "battle_spell": battle_spell,
                    "image_url": base_raw + "images-hero/" + img_file,
                })
        print(f"[Catalog] Berhasil memuat {len(catalog)} hero lengkap.")
    except Exception as e:
        print(f"[Catalog Warning] Gagal memuat hero.json: {e}")

    # Fallback resmi CDN Moonton jika GitHub raw sedang down
    if not catalog:
        catalog = [
            {
                "name": "Floryn",
                "role": "Support",
                "speciality": ["Poke", "Guard"],
                "core_items": ["Flask of the Oasis", "Fleeting Time"],
                "battle_spell": "Flameshot",
                "image_url": PROTO + "akmweb.youngjoygame.com/web/svnres/img/mlbb/homepage/100_5a57b91e4914cf071a3849e352e530a5.png",
            }
        ]
    return catalog


def get_next_unposted_hero(catalog, posted_heroes):
    """Pilih 1 hero yang belum pernah dibedah."""
    candidates = [h for h in catalog if (h.get("name") or "") not in posted_heroes]
    if not candidates:
        posted_heroes.clear()
        candidates = catalog
    return random.choice(candidates) if candidates else None


def find_hero_image_from_text(text, catalog):
    """Cari gambar hero asli jika namanya disebut di judul berita."""
    text_lower = text.lower()
    for hero in catalog:
        name = hero.get("name", "")
        if name and name.lower() in text_lower:
            return hero.get("image_url")
    # Jika tidak ada nama hero di berita, ambil 1 gambar hero acak agar Shorts tetap jalan
    return random.choice(catalog).get("image_url") if catalog else None


def get_new_rss_updates(posted_ids):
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


# ==========================================
# GEMINI: GENERATE TEKS LUCU + FAKTA + EMOJI
# ==========================================
def generate_post_content(mode, context_data=None):
    context_str = (
        json.dumps(context_data, ensure_ascii=False)
        if context_data
        else "Topik evergreen MLBB (tidak terikat angka patch)."
    )

    mode_instructions = {
        "makro": "Bahas 1 tips makro/strategi evergreen (wave management, freeze lane, rotasi objektif Turtle/Lord, atau item situasional anti-heal).",
        "bedah_hero": "Bedah singkat hero dan jelaskan kenapa item core atau battle spell di data cocok untuk hero tersebut.",
        "lore": "Bagikan 1 fakta lore/faksi Land of Dawn atau nostalgia sejarah MLBB yang menarik.",
        "update_meta": "Rangkum update patch resmi atau berita esports Asia/SEA dari data di bawah.",
        "komunitas": "Buat curhatan solo rank atau hot take/debat ringan yang relate buat player MLBB Indonesia.",
    }

    prompt = f"""
Kamu adalah kreator konten komunitas Mobile Legends: Bang Bang (MLBB) Indonesia yang lucu, kekinian, relatable, tapi tetap akurat berbasis fakta.

MODE: {mode}
TUGAS: {mode_instructions.get(mode, mode_instructions['makro'])}
KONTEKS DATA ASLI:
{context_str}

Keluarkan output JSON mentah (tanpa markdown ```json) persis seperti format berikut:
{{
  "judul_gambar": "Hook singkat maksimal 6 kata yang lucu/bikin penasaran (huruf besar semua)",
  "emoji_judul": "1-2 emoji paling relevan dengan topik (contoh: 😭🔥, 💀, 🤡, ⚡)",
  "teks_fakta": "1-2 kalimat fakta akurat + sentuhan humor player MLBB + maksimal 2 emoji relevan (maksimal 18 kata)",
  "caption_sosmed": "Postingan santai ala player Mythical Glory (maksimal 240 karakter), pakai emoji wajar dan maksimal 2 hashtag (#MLBB #MobileLegends)",
  "judul_youtube": "Judul Shorts menarik + emoji + #MLBB #Shorts (maksimal 70 karakter)",
  "caption_youtube": "Caption santai, lucu, dan memancing komentar. Maksimal 2 kalimat."
}}

ATURAN KETAT:
- DILARANG mengarang angka buff/nerf, cooldown, damage, atau skor turnamen jika tidak ada di KONTEKS DATA ASLI.
- Jangan pakai sapaan klise AI seperti "Halo gamers!" atau "Tahukah kamu?".
- Gunakan Bahasa Indonesia santai ala player MLBB kekinian.
"""
    resp = gemini.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
    )
    raw = resp.text.strip().removeprefix("```json").removesuffix("```").strip()
    return json.loads(raw)


# ==========================================
# AUDIO: NARATOR BAHASA INDONESIA (EDGE-TTS)
# ==========================================
def generate_voiceover(text, output_mp3="voiceover.mp3"):
    chosen_voice = random.choice(TTS_VOICES)
    print(f"[TTS] Menggunakan suara: {chosen_voice}")

    async def _run():
        communicate = edge_tts.Communicate(text, chosen_voice, rate="+10%")
        await communicate.save(output_mp3)

    asyncio.run(_run())
    return output_mp3


# ==========================================
# RENDER VISUAL: GAMBAR ASLI + FONT + EMOJI + AUDIO
# ==========================================
def create_visual_and_short(
    moonton_img_url,
    judul_gambar,
    emoji_judul,
    teks_fakta,
    mode="bedah_hero",
    output_jpg="temp_frame.jpg",
    output_mp4="shorts_output.mp4",
    duration=7,
):
    r = requests.get(moonton_img_url, timeout=15)
    r.raise_for_status()
    src_img = Image.open(BytesIO(r.content)).convert("RGBA")

    W, H = 1080, 1920
    accent = MODE_ACCENT_COLORS.get(mode, (255, 215, 0))

    bg = src_img.copy().resize((W, H), Image.Resampling.LANCZOS)
    bg = bg.filter(ImageFilter.GaussianBlur(radius=32))

    ratio = W / src_img.width
    new_h = int(src_img.height * ratio)
    fg = src_img.resize((W, new_h), Image.Resampling.LANCZOS)
    y_center = (H - new_h) // 2 - 140
    bg.paste(fg, (0, y_center), fg)

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw_ov = ImageDraw.Draw(overlay)
    draw_ov.rounded_rectangle(
        [(40, int(H * 0.56)), (W - 40, H - 90)],
        radius=42,
        fill=(10, 12, 18, 215),
        outline=(accent[0], accent[1], accent[2], 150),
        width=4,
    )
    bg = Image.alpha_composite(bg, overlay).convert("RGBA")

    font_title = load_font(FONT_TITLE_PATH, 64)
    font_body = load_font(FONT_BODY_PATH, 42)
    font_small = load_font(FONT_BODY_PATH, 26)

    title_full = f"{judul_gambar.upper()} {emoji_judul}"
    title_lines = textwrap.wrap(title_full, width=18)

    with Pilmoji(bg, source=Twemoji) as pilmoji:
        y_text = int(H * 0.60)
        for line in title_lines:
            pilmoji.text(
                (85, y_text),
                line,
                font=font_title,
                fill=accent,
                stroke_width=3,
                stroke_fill=(0, 0, 0),
                emoji_scale_factor=0.95,
            )
            y_text += 84

        y_text += 12
        draw_line = ImageDraw.Draw(bg)
        draw_line.rectangle([(85, y_text), (260, y_text + 6)], fill=accent)
        y_text += 32

        body_lines = textwrap.wrap(teks_fakta, width=30)
        for line in body_lines:
            pilmoji.text(
                (85, y_text),
                line,
                font=font_body,
                fill=(245, 247, 250),
                stroke_width=2,
                stroke_fill=(0, 0, 0),
                emoji_scale_factor=0.9,
            )
            y_text += 62

        pilmoji.text(
            (85, H - 155),
            "🎮 Visual Asli: Moonton / MLBB Official",
            font=font_small,
            fill=(170, 178, 190),
        )

    bg.convert("RGB").save(output_jpg, quality=92)

    audio_tracks = []
    voice_path = "voiceover.mp3"
    final_duration = duration

    try:
        generate_voiceover(teks_fakta, output_mp3=voice_path)
        voice_clip = AudioFileClip(voice_path)
        audio_tracks.append(voice_clip)
        final_duration = max(duration, voice_clip.duration + 1.0)
    except Exception as e:
        print(f"[TTS Warning] Gagal membuat voiceover: {e}")

    if os.path.isdir(BGM_DIR):
        bgm_files = [
            os.path.join(BGM_DIR, f)
            for f in os.listdir(BGM_DIR)
            if f.lower().endswith(".mp3")
        ]
        if bgm_files:
            chosen_bgm = random.choice(bgm_files)
            print(f"[BGM] Menggunakan musik: {chosen_bgm}")
            bgm_clip = AudioFileClip(chosen_bgm)
            if bgm_clip.duration < final_duration:
                bgm_clip = bgm_clip.audio_loop(duration=final_duration)
            else:
                bgm_clip = bgm_clip.subclip(0, final_duration)
            bgm_clip = bgm_clip.volumex(0.20 if audio_tracks else 0.45)
            audio_tracks.append(bgm_clip)

    clip = ImageClip(output_jpg).set_duration(final_duration)
    if audio_tracks:
        final_audio = CompositeAudioClip(audio_tracks)
        clip = clip.set_audio(final_audio)
        has_audio = True
    else:
        has_audio = False

    clip.write_videofile(
        output_mp4,
        fps=24,
        codec="libx264",
        audio=has_audio,
        audio_codec="aac" if has_audio else None,
        preset="ultrafast",
    )
    clip.close()
    return output_jpg, output_mp4


def compress_local_image(img_path, max_bytes=950_000):
    img = Image.open(img_path).convert("RGB")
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


# ==========================================
# FUNGSI POSTING KE 4 PLATFORM
# ==========================================
def post_bluesky(text, img_path=None, alt_text="Mobile Legends"):
    client = BskyClient()
    client.login(BSKY_HANDLE, BSKY_APP_PASSWORD)
    if img_path and os.path.exists(img_path):
        img_bytes = compress_local_image(img_path)
        client.send_image(text=text, image=img_bytes, image_alt=alt_text)
    else:
        client.send_post(text=text)
    print("[Bluesky] Berhasil dipost.")


def post_facebook_page(text, img_url=None):
    host = "graph." + "facebook.com"
    base = f"{PROTO}{host}/v21.0/{FB_PAGE_ID}"
    if img_url:
        url = f"{base}/photos"
        payload = {"url": img_url, "caption": text, "access_token": FB_ACCESS_TOKEN}
    else:
        url = f"{base}/feed"
        payload = {"message": text, "access_token": FB_ACCESS_TOKEN}
    r = requests.post(url, data=payload, timeout=15)
    if not r.ok:
        print("[Facebook Detail]", r.text)
    r.raise_for_status()
    print("[Facebook Page] Berhasil dipost.")


def post_threads(text, img_url=None):
    host = "graph." + "threads.net"
    base = f"{PROTO}{host}/v1.0/{THREADS_USER_ID}"
    create_url = f"{base}/threads"
    payload = {"text": text, "access_token": THREADS_ACCESS_TOKEN}
    if img_url:
        payload["media_type"] = "IMAGE"
        payload["image_url"] = img_url
    else:
        payload["media_type"] = "TEXT"

    r1 = requests.post(create_url, data=payload, timeout=15)
    if not r1.ok:
        print("[Threads Create Detail]", r1.text)
    r1.raise_for_status()
    creation_id = r1.json()["id"]

    time.sleep(5)

    pub_url = f"{base}/threads_publish"
    r2 = requests.post(
        pub_url,
        data={"creation_id": creation_id, "access_token": THREADS_ACCESS_TOKEN},
        timeout=15,
    )
    if not r2.ok:
        print("[Threads Publish Detail]", r2.text)
    r2.raise_for_status()
    print("[Threads] Berhasil dipost.")


def upload_to_youtube_shorts(video_path, title, description):
    if not (YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN):
        print("[YouTube] Secrets belum diisi, skip upload.")
        return

    oauth_host = "oauth2." + "googleapis.com"
    scope_host = "www." + "googleapis.com"

    creds = Credentials(
        token=None,
        refresh_token=YOUTUBE_REFRESH_TOKEN,
        token_uri=f"{PROTO}{oauth_host}/token",
        client_id=YOUTUBE_CLIENT_ID,
        client_secret=YOUTUBE_CLIENT_SECRET,
        scopes=[f"{PROTO}{scope_host}/auth/youtube.upload"],
    )
    youtube = build("youtube", "v3", credentials=creds)

    body = {
        "snippet": {
            "title": title[:100],
            "description": f"{description}\n\n#MLBB #MobileLegends #Shorts",
            "tags": ["Mobile Legends", "MLBB", "MLBB Indonesia", "Shorts"],
            "categoryId": "20",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(video_path, chunksize=-1, resumable=True, mimetype="video/mp4")
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = req.execute()
    print(f"[YouTube Shorts] Berhasil upload! Video ID: {resp['id']}")


# ==========================================
# ALUR EKSEKUSI UTAMA
# ==========================================
def main():
    mode = get_current_mode()
    print(f"=== Menjalankan Mode: {mode} ===")

    posted_ids = load_json_set(POSTED_IDS_FILE)
    posted_heroes = load_json_set(POSTED_HEROES_FILE)

    catalog = fetch_hero_catalog()

    context_data = None
    hero_img_url = None
    alt_text = "Mobile Legends"

    if mode == "update_meta":
        updates = get_new_rss_updates(posted_ids)
        if not updates:
            print("Tidak ada update resmi Moonton/Asia baru.")
            return
        item = updates[0]
        context_data = {"title": item["title"], "summary": item["summary"]}
        hero_img_url = find_hero_image_from_text(item["title"], catalog)
        posted_ids.add(item["id"])
        save_json_set(POSTED_IDS_FILE, posted_ids)

    elif mode == "bedah_hero" and catalog:
        hero = get_next_unposted_hero(catalog, posted_heroes)
        if hero:
            context_data = {
                "name": hero.get("name"),
                "role": hero.get("role", ""),
                "speciality": hero.get("speciality", []),
                "core_items": hero.get("core_items", []),
                "battle_spell": hero.get("battle_spell", ""),
            }
            hero_img_url = hero.get("image_url")
            alt_text = f"Hero Mobile Legends {context_data['name']}"
            posted_heroes.add(hero.get("name", ""))
            save_json_set(POSTED_HEROES_FILE, posted_heroes, max_items=200)

    else:
        if catalog:
            sample = random.choice(catalog)
            hero_img_url = sample.get("image_url")
            alt_text = f"Mobile Legends - {sample.get('name', 'Hero')}"

    print(f"[Debug] URL Gambar Hero: {hero_img_url}")

    content = generate_post_content(mode, context_data)
    caption = content["caption_sosmed"]
    print(f"Caption:\n{caption}\n")

    jpg_path, mp4_path = None, None
    if hero_img_url:
        try:
            jpg_path, mp4_path = create_visual_and_short(
                moonton_img_url=hero_img_url,
                judul_gambar=content["judul_gambar"],
                emoji_judul=content["emoji_judul"],
                teks_fakta=content["teks_fakta"],
                mode=mode,
            )
        except Exception as e:
            print(f"[Render Error] {e}")

    try:
        post_bluesky(caption, img_path=jpg_path, alt_text=alt_text)
    except Exception as e:
        print(f"[Bluesky Error] {e}")

    try:
        post_facebook_page(caption, img_url=hero_img_url)
    except Exception as e:
        print(f"[Facebook Error] {e}")

    try:
        post_threads(caption, img_url=hero_img_url)
    except Exception as e:
        print(f"[Threads Error] {e}")

    if mp4_path and os.path.exists(mp4_path):
        try:
            upload_to_youtube_shorts(
                video_path=mp4_path,
                title=content["judul_youtube"],
                description=content["caption_youtube"],
            )
        except Exception as e:
            print(f"[YouTube Error] {e}")

    time.sleep(2)


if __name__ == "__main__":
    main()
