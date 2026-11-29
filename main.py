from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
import re
import shutil
import threading
import time
import uuid
from fastapi import Body, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from separator import separate_audio
from transcriber import (
    clean_song_title,
    fetch_official_synced_lyrics,
    generate_lyrics_with_gemini,
    refine_lyrics_with_gemini,
)

app = FastAPI(title="AI Karaoke Stüdyosu API")

os.makedirs("downloads", exist_ok=True)
os.makedirs("separated", exist_ok=True)
os.makedirs("uploads", exist_ok=True)
os.makedirs("static", exist_ok=True)

app.mount("/separated", StaticFiles(directory="separated"), name="separated")

JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
EXECUTOR = ThreadPoolExecutor(max_workers=3)

MODEL_FOLDER = "mdx"
FEEDBACK_FILE = "feedback_list.json"
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "Satrysmash13,")
DEFAULT_GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()


def resolve_gemini_api_key(user_key: str | None) -> str:
    cleaned_user_key = (user_key or "").strip()
    if cleaned_user_key:
        return cleaned_user_key
    return os.getenv("GEMINI_API_KEY", DEFAULT_GEMINI_API_KEY).strip()


def verify_admin(x_admin_password: str | None):
    if not x_admin_password or x_admin_password != ADMIN_PASSWORD:
        raise HTTPException(status_code=401, detail="Hatalı yönetici şifresi.")


def is_youtube_url(url: str) -> bool:
    return bool(re.search(r"(?:youtube\.com|youtu\.be|music\.youtube\.com)", url.strip(), re.I))


def get_cached_result(track_id: str) -> dict | None:
    track_dir = os.path.join("separated", MODEL_FOLDER, track_id)
    meta_path = os.path.join(track_dir, "karaoke_meta.json")
    vocals_path = os.path.join(track_dir, "vocals.mp3")
    inst_path = os.path.join(track_dir, "no_vocals.mp3")

    if os.path.exists(vocals_path) and os.path.exists(inst_path) and os.path.exists(meta_path):
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
        return {
            "track_id": track_id,
            "title": meta.get("title", track_id),
            "vocals_url": "/" + vocals_path.replace("\\", "/"),
            "inst_url": "/" + inst_path.replace("\\", "/"),
            "lyrics": meta.get("lyrics", []),
        }
    return None


def save_cache_meta(track_id: str, title: str, lyrics: list[dict]):
    track_dir = os.path.join("separated", MODEL_FOLDER, track_id)
    os.makedirs(track_dir, exist_ok=True)
    meta_path = os.path.join(track_dir, "karaoke_meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump({"title": title, "lyrics": lyrics}, f, ensure_ascii=False, indent=2)


def get_best_lyrics(vocals_path: str, title: str, gemini_key: str) -> list[dict]:
    official_lyrics = fetch_official_synced_lyrics(title, vocals_path)
    if official_lyrics:
        return refine_lyrics_with_gemini(official_lyrics, title, gemini_key)

    return generate_lyrics_with_gemini(title, gemini_key)


def _cleanup_file(path: str | None):
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except Exception:
            pass


def _set_job_step(job_id: str, step: str):
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id]["step"] = step


def execute_upload_job(job_id: str, save_path: str, safe_name: str, gemini_key: str):
    try:
        effective_key = resolve_gemini_api_key(gemini_key)
        track_id = os.path.splitext(safe_name)[0]
        cached = get_cached_result(track_id)
        if cached:
            with JOBS_LOCK:
                JOBS[job_id] = {"status": "completed", "step": "Önbellekten anında yüklendi!", "result": cached}
            return

        _set_job_step(job_id, "1/2 Ses kanalları hazırlanıyor...")
        vocals_path, inst_path = separate_audio(
            save_path,
            progress_callback=lambda msg: _set_job_step(job_id, msg),
        )

        _set_job_step(job_id, "2/2 Şarkı sözleri ve zamanlamalar hazırlanıyor...")
        final_lyrics = get_best_lyrics(vocals_path, safe_name, effective_key)

        save_cache_meta(track_id, safe_name, final_lyrics)

        result = {
            "track_id": track_id,
            "title": safe_name,
            "vocals_url": "/" + vocals_path.replace("\\", "/"),
            "inst_url": "/" + inst_path.replace("\\", "/"),
            "lyrics": final_lyrics,
        }
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "completed", "step": "Tamamlandı!", "result": result}
    except Exception as e:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "failed", "step": "Hata oluştu", "error": str(e)}
    finally:
        _cleanup_file(save_path)


def submit_upload_job(job_id: str, save_path: str, safe_name: str, gemini_key: str):
    with JOBS_LOCK:
        JOBS[job_id] = {
            "status": "processing",
            "step": "İşlem başlatılıyor...",
            "started_at": time.monotonic(),
        }
    EXECUTOR.submit(execute_upload_job, job_id, save_path, safe_name, gemini_key)


@app.get("/", response_class=HTMLResponse)
async def serve_home():
    index_path = os.path.join("static", "index.html")
    if not os.path.exists(index_path):
        return HTMLResponse("<h1>index.html henuz olusturulmadi.</h1>", status_code=200)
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
    base_dir = os.path.join("separated", MODEL_FOLDER)
    if not os.path.exists(base_dir):
        return {"songs": []}

    songs = []
    for track_id in os.listdir(base_dir):
        cached = get_cached_result(track_id)
        if cached:
            thumbnail = (
                f"https://i.ytimg.com/vi/{track_id}/hqdefault.jpg"
                if len(track_id) == 11
                else ""
            )
            cached["thumbnail"] = thumbnail
            songs.append(cached)

    return {"songs": songs}


@app.post("/api/process-upload")
async def api_process_upload(
    file: UploadFile = File(...),
    gemini_key: str = Form(""),
    whisper_size: str = Form("base"),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="Geçerli bir ses dosyası seçilmedi.")

    effective_key = resolve_gemini_api_key(gemini_key)
    safe_name = os.path.basename(file.filename)
    unique_prefix = uuid.uuid4().hex[:8]
    save_path = os.path.join("uploads", f"{unique_prefix}_{safe_name}")
    with open(save_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    job_id = str(uuid.uuid4())
    submit_upload_job(job_id, save_path, safe_name, effective_key)
    return {"job_id": job_id}


@app.post("/api/admin/save-lyrics")
async def api_admin_save_lyrics(
    payload: dict = Body(...),
    x_admin_password: str | None = Header(default=None),
):
    verify_admin(x_admin_password)
    track_id = payload.get("track_id")
    title = payload.get("title", track_id)
    lyrics = payload.get("lyrics", [])
    if not track_id:
        raise HTTPException(status_code=400, detail="track_id eksik.")
    save_cache_meta(os.path.basename(track_id), title, lyrics)
    return {"status": "saved"}


@app.post("/api/feedback")
async def api_submit_feedback(payload: dict = Body(...)):
    category = str(payload.get("category", "Öneri")).strip()
    sender = str(payload.get("sender", "Anonim")).strip() or "Anonim"
    message = str(payload.get("message", "")).strip()

    if not message:
        raise HTTPException(status_code=400, detail="Mesaj alanı boş bırakılamaz.")

    items = []
    if os.path.exists(FEEDBACK_FILE):
        try:
            with open(FEEDBACK_FILE, "r", encoding="utf-8") as f:
                items = json.load(f)
        except Exception:
            items = []

    items.insert(0, {
        "id": str(uuid.uuid4())[:8],
        "category": category,
        "sender": sender,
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

    base_dir = os.path.join("separated", MODEL_FOLDER)
    songs = []
    if os.path.exists(base_dir):
        for track_id in os.listdir(base_dir):
            cached = get_cached_result(track_id)
            if cached:
                songs.append({"track_id": track_id, "title": cached["title"]})

    return {"feedbacks": feedbacks, "songs": songs}


@app.delete("/api/admin/feedback/{fb_id}")
async def api_admin_delete_feedback(fb_id: str, x_admin_password: str | None = Header(default=None)):
    verify_admin(x_admin_password)
    if not os.path.exists(FEEDBACK_FILE):
        return {"status": "ok"}
    with open(FEEDBACK_FILE, "r", encoding="utf-8") as f:
        items = json.load(f)
    items = [item for item in items if item.get("id") != fb_id]
    with open(FEEDBACK_FILE, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    return {"status": "deleted"}


@app.delete("/api/admin/song/{track_id}")
async def api_admin_delete_song(track_id: str, x_admin_password: str | None = Header(default=None)):
    verify_admin(x_admin_password)
    safe_id = os.path.basename(track_id)
    track_dir = os.path.join("separated", MODEL_FOLDER, safe_id)
    if os.path.exists(track_dir):
        shutil.rmtree(track_dir)
    return {"status": "deleted"}


@app.get("/api/status/{job_id}")
async def api_job_status(job_id: str):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Görev bulunamadı.")
        response_job = dict(job)

    started_at = response_job.pop("started_at", None)
    if response_job.get("status") == "processing":
        elapsed = int(time.monotonic() - started_at) if started_at else 0
        base_step = response_job.get("step", "İşleniyor...")
        response_job["step"] = f"{base_step} ({elapsed} sn)"

    return response_job