"""
FREE YouTube Shorts auto-bot
Script (Gemini free) -> Voice (edge-tts free) -> Images (Pollinations free)
-> Video (moviepy) -> Upload (YouTube Data API v3, free)

Setup:
  pip install google-generativeai edge-tts moviepy==1.0.3 pillow requests \
      google-api-python-client google-auth-oauthlib
  sudo apt-get install -y ffmpeg      # (Colab/GitHub Actions te already thake)

Env vars:
  GEMINI_API_KEY   -> https://aistudio.google.com/apikey (free)
  YT_API_KEY       -> Google Cloud Console > Credentials > API key (free, channel analysis-er jonno)
  CHANNEL_URL      -> tomar channel link, jemon https://youtube.com/@tomarchannel
Files:
  client_secret.json -> Google Cloud Console > YouTube Data API v3 > OAuth (Desktop app)
  token.json         -> `python shorts_bot.py auth` ekbar cholale toiri hobe

Run:
  python shorts_bot.py auth      # prothom bar (PC te), login korbe
  python shorts_bot.py           # video baniye upload
  python shorts_bot.py "topic"   # nijer topic diye
"""
import os, sys, json, random, asyncio, textwrap, time, datetime
import requests
from PIL import Image, ImageDraw, ImageFont
if not hasattr(Image, "ANTIALIAS"):          # moviepy 1.0.3 + notun Pillow fix
    Image.ANTIALIAS = Image.LANCZOS

# ===================== CONFIG (ekhane bodlao) =====================
LANGUAGE   = "bn"                      # "bn" = Bengali, "en" = English
NICHE      = "মজার কার্টুন গল্প ও মজার তথ্য"   # channel-er niche
PRIVACY    = "private"                 # prothome "private" e test koro, bhalo hole "public"
NUM_SCENES = 5                         # 5 scene ~ 25-40 second
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")  # fail korle bot nijei onno model khuje nibe
VOICES = {"bn": "bn-BD-NabanitaNeural", "en": "en-US-AriaNeural"}
W, H = 1080, 1920
FONT_URL = ("https://github.com/notofonts/bengali/raw/main/fonts/"
            "NotoSansBengali/hinted/ttf/NotoSansBengali-Bold.ttf")
FONT_PATH = "NotoSansBengali-Bold.ttf"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
OUT = "output"
# ==================================================================
os.makedirs(OUT, exist_ok=True)


# ---------- Gemini helper (model bondho hole nijei onno model try kore) ----------
def _call_gemini(prompt):
    import google.generativeai as genai
    genai.configure(api_key=os.environ["GEMINI_API_KEY"])
    cfg = {"response_mime_type": "application/json"}
    tried, last = [], None
    candidates = [GEMINI_MODEL]
    refilled = False
    while candidates and len(tried) < 6:
        name = candidates.pop(0)
        if name in tried:
            continue
        tried.append(name)
        try:
            model = genai.GenerativeModel(name, generation_config=cfg)
            text = model.generate_content(prompt).text
            print("Gemini model used:", name)
            return text
        except Exception as e:
            last = e
            print("Model fail:", name, "->", str(e)[:120])
            if not refilled:
                refilled = True
                bad = ("image", "tts", "live", "audio", "vision", "embedding", "robotics", "computer")
                try:
                    found = [m.name.replace("models/", "") for m in genai.list_models()
                             if "generateContent" in m.supported_generation_methods
                             and "flash" in m.name and not any(b in m.name for b in bad)]
                    candidates = sorted(found, reverse=True)
                except Exception as e2:
                    print("list_models fail:", e2)
    raise last


# ---------- 1. SCRIPT (Gemini free) ----------
def make_script(topic=None, top_videos=None):
    lang = "Bengali (Bangla script)" if LANGUAGE == "bn" else "English"
    topic_line = f"Topic: {topic}" if topic else "Pick a fresh, interesting topic yourself."
    if top_videos:
        best = "\n".join(f"- {v['title']} ({v['views']} views, {v['likes']} likes, {v['comments']} comments)"
                         for v in top_videos)
        topic_line += ("\nThese are the best performing videos on this channel. Study what they have in common "
                       "(topic, style, hook) and make a NEW video in the same winning style, not a copy:\n" + best)
    prompt = f"""
You write viral YouTube Shorts scripts. Niche: {NICHE}. Language of narration: {lang}.
{topic_line}
Rules:
- Exactly {NUM_SCENES} scenes, total narration under 90 words.
- Scene 1 must be a strong HOOK in the first 2 seconds.
- Last scene must end with a question asking viewers to comment.
- image_prompt must be in English, vivid, cartoon/3D style, vertical, no text in image.
Return ONLY JSON:
{{"title": "...(under 70 chars, {lang})", "description": "...", "hashtags": ["#shorts", "..."],
  "scenes": [{{"narration": "...", "image_prompt": "..."}}]}}
"""
    data = json.loads(_call_gemini(prompt))
    data["scenes"] = data["scenes"][:NUM_SCENES]
    return data


# ---------- 1b. CHANNEL ANALYSIS (YouTube Data API, free) ----------
def _find_channel(channel_url, key, base):
    def lookup(extra):
        p = {"key": key, "part": "contentDetails"}
        p.update(extra)
        r = requests.get(base + "channels", params=p, timeout=30).json()
        return r["items"][0] if r.get("items") else None
    if "/channel/" in channel_url:
        cid = channel_url.split("/channel/")[1].split("/")[0].split("?")[0]
        ch = lookup({"id": cid})
        if ch:
            return ch
    if "@" in channel_url:
        handle = channel_url.split("@")[1].split("/")[0].split("?")[0]
        ch = lookup({"forHandle": "@" + handle})
        if ch:
            return ch
        s = requests.get(base + "search", timeout=30, params={
            "key": key, "part": "snippet", "type": "channel", "q": handle, "maxResults": 1}).json()
        if s.get("items"):
            ch = lookup({"id": s["items"][0]["snippet"]["channelId"]})
            if ch:
                return ch
    import re
    html = requests.get(channel_url, timeout=30, headers={"User-Agent": "Mozilla/5.0"}).text
    m = re.search(r'"channelId":"(UC[\w-]{22})"', html) or re.search(r'channel/(UC[\w-]{22})', html)
    if m:
        ch = lookup({"id": m.group(1)})
        if ch:
            return ch
    raise ValueError("Channel khuje pawa jayni, CHANNEL_URL ar YT_API_KEY check koro")


def get_top_videos(channel_url, n=5):
    """Channel-er sobcheye beshi view pawa video gulo ber kore."""
    key = os.environ["YT_API_KEY"]
    base = "https://www.googleapis.com/youtube/v3/"
    ch = _find_channel(channel_url, key, base)
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    items = requests.get(base + "playlistItems", timeout=30, params={
        "key": key, "part": "contentDetails", "playlistId": uploads, "maxResults": 50}).json().get("items", [])
    if not items:
        return []
    ids = ",".join(i["contentDetails"]["videoId"] for i in items)
    vids = requests.get(base + "videos", timeout=30, params={
        "key": key, "part": "snippet,statistics", "id": ids}).json().get("items", [])
    vids.sort(key=lambda v: int(v["statistics"].get("viewCount", 0)), reverse=True)
    return [{"title": v["snippet"]["title"],
             "views": v["statistics"].get("viewCount", 0),
             "likes": v["statistics"].get("likeCount", 0),
             "comments": v["statistics"].get("commentCount", 0)} for v in vids[:n]]


# ---------- 2. VOICE (edge-tts free) ----------
async def _tts(text, path):
    import edge_tts
    await edge_tts.Communicate(text, VOICES[LANGUAGE]).save(path)

def make_voice(text, path):
    asyncio.run(_tts(text, path))


# ---------- 3. IMAGE (Pollinations free, no key) ----------
def make_image(prompt, path, seed):
    url = ("https://image.pollinations.ai/prompt/"
           + requests.utils.quote(prompt + ", vertical, high quality")
           + f"?width={W}&height={H}&nologo=true&seed={seed}")
    for attempt in range(2):
        try:
            r = requests.get(url, timeout=45)
            if r.status_code == 200 and len(r.content) > 5000:
                open(path, "wb").write(r.content)
                return
            print("Image fail, status:", r.status_code)
        except Exception as e:
            print("Image fail:", str(e)[:100])
        time.sleep(2)
    # fallback: plain colour background
    Image.new("RGB", (W, H), (random.randint(30, 200),) * 3).save(path)


# ---------- 4. CAPTIONS (PIL) ----------
def get_font(size=64):
    if not os.path.exists(FONT_PATH):
        try:
            open(FONT_PATH, "wb").write(requests.get(FONT_URL, timeout=60).content)
        except Exception:
            return None
    try:
        return ImageFont.truetype(FONT_PATH, size)
    except Exception:
        return None

def add_caption(img_path, text, out_path):
    img = Image.open(img_path).convert("RGB").resize((W, H))
    font = get_font()
    if font:
        draw = ImageDraw.Draw(img, "RGBA")
        lines = textwrap.wrap(text, width=22 if LANGUAGE == "bn" else 28)
        line_h = 90
        total = line_h * len(lines)
        y = int(H * 0.68)
        draw.rectangle([40, y - 30, W - 40, y + total + 30], fill=(0, 0, 0, 140))
        for ln in lines:
            w = draw.textlength(ln, font=font)
            draw.text(((W - w) / 2, y), ln, font=font, fill="white",
                      stroke_width=3, stroke_fill="black")
            y += line_h
    img.save(out_path)


# ---------- 5. VIDEO (moviepy) ----------
def build_video(script):
    from moviepy.editor import (ImageClip, AudioFileClip, CompositeVideoClip,
                                concatenate_videoclips)
    clips = []
    for i, sc in enumerate(script["scenes"]):
        a_path = f"{OUT}/voice_{i}.mp3"
        i_raw, i_cap = f"{OUT}/img_{i}.jpg", f"{OUT}/cap_{i}.jpg"
        make_voice(sc["narration"], a_path)
        make_image(sc["image_prompt"], i_raw, seed=random.randint(1, 99999))
        add_caption(i_raw, sc["narration"], i_cap)
        audio = AudioFileClip(a_path)
        dur = audio.duration + 0.3
        clip = (ImageClip(i_cap).set_duration(dur)
                .resize(lambda t: 1 + 0.04 * t)      # halka zoom effect
                .set_position("center"))
        clip = CompositeVideoClip([clip], size=(W, H)).set_audio(audio)
        clips.append(clip)
        print(f"scene {i+1}/{len(script['scenes'])} ready")
    final = concatenate_videoclips(clips, method="compose")
    path = f"{OUT}/short.mp4"
    final.write_videofile(path, fps=24, codec="libx264", audio_codec="aac",
                          threads=2, logger=None)
    return path


# ---------- 6. YOUTUBE UPLOAD ----------
def yt_auth():
    from google_auth_oauthlib.flow import InstalledAppFlow
    flow = InstalledAppFlow.from_client_secrets_file("client_secret.json", SCOPES)
    creds = flow.run_local_server(port=0)
    open("token.json", "w").write(creds.to_json())
    print("token.json toiri hoyeche")

def yt_upload(video_path, script):
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    creds = Credentials.from_authorized_user_file("token.json", SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    yt = build("youtube", "v3", credentials=creds)
    tags = [t.lstrip("#") for t in script.get("hashtags", [])]
    title = script["title"]
    if "#shorts" not in title.lower():
        title = (title[:88] + " #Shorts")
    body = {
        "snippet": {
            "title": title[:100],
            "description": script["description"] + "\n\n" + " ".join(script.get("hashtags", [])),
            "tags": tags,
            "categoryId": "24",
        },
        "status": {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": False},
    }
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(video_path, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    print("Uploaded! https://youtube.com/shorts/" + resp["id"])


# ---------- MAIN ----------
if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "auth":
        yt_auth()
        sys.exit()
    topic = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("TOPIC")
    channel = os.environ.get("CHANNEL_URL")
    top = None
    if channel and os.environ.get("YT_API_KEY"):
        try:
            top = get_top_videos(channel)
            print("Top videos:", [v["title"] for v in top])
        except Exception as e:
            print("Channel analysis fail:", e)
    script = make_script(topic, top)
    print("Title:", script["title"])
    video = build_video(script)
    yt_upload(video, script)
