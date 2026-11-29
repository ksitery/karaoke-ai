from datetime import datetime
import json
import os
import shutil
import uuid
from fastapi import Body, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="Karaoke Sahnesi")

os.makedirs("separated", exist_ok=True)
os.makedirs("static", exist_ok=True)
app.mount("/separated", StaticFiles(directory="separated"), name="separated")

FEEDBACK_FILE = "feedback_list.json"
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "Satrysmash13,")


def verify_admin(x_admin_password: str | None):
    if not x_admin_password or x_admin_password != ADMIN_PASSWORD:
        raise HTTPException(status_code=401, detail="Hatalı yönetici şifresi.")


@app.get("/", response_class=HTMLResponse)
async def serve_home():
    index_path = os.path.join("static", "index.html")
    if not os.path.exists(index_path):
        return HTMLResponse("<h1>index.html bulunamadı.</h1>", status_code=200)
    with open(index_path, "r", encoding="utf-8") as f:
        return HTMLResponse(content=f.read(), status_code=200)


@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots_txt(request: Request):
    base_url = str(request.base_url).rstrip("/")
    return f"User-agent: *\nAllow: /\nSitemap: {base_url}/sitemap.xml\n"


@app.get("/sitemap.xml")
async def sitemap_xml(request: Request):
    base_url = str(request.base_url).rstrip("/")
    xml_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>{base_url}/</loc>
    <changefreq>daily</changefreq>
    <priority>1.0</priority>
  </url>
</urlset>"""
    return Response(content=xml_content, media_type="application/xml")


@app.get("/api/ready-songs")
async def api_ready_songs():
    base_dir = os.path.join("separated", "mdx")
    if not os.path.exists(base_dir):
        return {"songs": []}

    songs = []
    for track_id in sorted(os.listdir(base_dir)):
        track_dir = os.path.join(base_dir, track_id)
        meta_path = os.path.join(track_dir, "karaoke_meta.json")
        inst_path = os.path.join(track_dir, "no_vocals.mp3")
        vocals_path = os.path.join(track_dir, "vocals.mp3")
        if os.path.exists(inst_path) and os.path.exists(meta_path):
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
            songs.append({
                "track_id": track_id,
                "title": meta.get("title", track_id),
                "inst_url": "/" + inst_path.replace("\\", "/"),
                "vocals_url": "/" + vocals_path.replace("\\", "/") if os.path.exists(vocals_path) else "/" + inst_path.replace("\\", "/"),
                "lyrics": meta.get("lyrics", []),
            })
    return {"songs": songs}


@app.post("/api/admin/save-lyrics")
async def api_admin_save_lyrics(
    payload: dict = Body(...),
    x_admin_password: str | None = Header(default=None),
):
    verify_admin(x_admin_password)
    track_id = os.path.basename(str(payload.get("track_id", "")).strip())
    if not track_id:
        raise HTTPException(status_code=400, detail="track_id eksik.")
    track_dir = os.path.join("separated", "mdx", track_id)
    os.makedirs(track_dir, exist_ok=True)
    meta_path = os.path.join(track_dir, "karaoke_meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump({
            "title": payload.get("title", track_id),
            "lyrics": payload.get("lyrics", []),
        }, f, ensure_ascii=False, indent=2)
    return {"status": "saved"}


@app.post("/api/feedback")
async def api_submit_feedback(payload: dict = Body(...)):
    message = str(payload.get("message", "")).strip()
    if not message:
        raise HTTPException(status_code=400, detail="Mesaj boş olamaz.")

    items = []
    if os.path.exists(FEEDBACK_FILE):
        try:
            with open(FEEDBACK_FILE, "r", encoding="utf-8") as f:
                items = json.load(f)
        except Exception:
            items = []

    items.insert(0, {
        "id": str(uuid.uuid4())[:8],
        "category": str(payload.get("category", "Öneri")).strip(),
        "sender": str(payload.get("sender", "Anonim")).strip() or "Anonim",
        "message": message,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    })
    with open(FEEDBACK_FILE, "w", encoding="utf-8") as f:
        json.dump(items[:200], f, ensure_ascii=False, indent=2)
    return {"status": "ok"}


@app.get("/api/admin/dashboard")
async def api_admin_dashboard(x_admin_password: str | None = Header(default=None)):
    verify_admin(x_admin_password)
    feedbacks = []
    if os.path.exists(FEEDBACK_FILE):
        try:
            with open(FEEDBACK_FILE, "r", encoding="utf-8") as f:
                feedbacks = json.load(f)
        except Exception:
            feedbacks = []

    base_dir = os.path.join("separated", "mdx")
    songs = []
    if os.path.exists(base_dir):
        for track_id in sorted(os.listdir(base_dir)):
            meta_path = os.path.join(base_dir, track_id, "karaoke_meta.json")
            if os.path.exists(meta_path):
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                songs.append({"track_id": track_id, "title": meta.get("title", track_id)})
    return {"feedbacks": feedbacks, "songs": songs}


@app.delete("/api/admin/song/{track_id}")
async def api_admin_delete_song(track_id: str, x_admin_password: str | None = Header(default=None)):
    verify_admin(x_admin_password)
    safe_id = os.path.basename(track_id)
    track_dir = os.path.join("separated", "mdx", safe_id)
    if os.path.exists(track_dir):
        shutil.rmtree(track_dir)
    return {"status": "deleted"}