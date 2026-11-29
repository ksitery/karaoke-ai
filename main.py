from datetime import datetime
import json
import os
import queue
import re
import shutil
import threading
import time
import urllib.parse
import urllib.request
import uuid
from fastapi import Body, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from separator import separate_audio
from transcriber import (
    clean_song_title,
    extract_word_timestamps,
    fetch_official_synced_lyrics,
    refine_lyrics_with_gemini,
)

app = FastAPI(title="AI Karaoke Stüdyosu API")

os.makedirs("downloads", exist_ok=True)
os.makedirs("separated", exist_ok=True)
os.makedirs("uploads", exist_ok=True)
os.makedirs("static", exist_ok=True)

app.mount("/separated", StaticFiles(directory="separated"), name="separated")

JOBS: dict[str, dict] = {}
JOB_QUEUE: queue.Queue = queue.Queue()
PENDING_ORDER: list[str] = []
QUEUE_LOCK = threading.Lock()

MODEL_FOLDER = "mdx"
FEEDBACK_FILE = "feedback_list.json"
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "Satrysmash13,")
DEFAULT_GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
JAMENDO_CLIENT_ID = os.getenv("JAMENDO_CLIENT_ID", "56d30c95").strip()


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


def _query_jamendo(params_dict: dict) -> list[dict]:
    params = urllib.parse.urlencode(params_dict)
    api_url = f"https://api.jamendo.com/v3.0/tracks/?{params}"
    req = urllib.request.Request(api_url, headers={"User-Agent": "AI-Karaoke-Studio/1.0"})

    with urllib.request.urlopen(req, timeout=12) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    tracks = payload.get("results", [])
    results: list[dict] = []
    for item in tracks:
        audio_url = item.get("audio") or item.get("audiodownload") or ""
        if not audio_url:
            continue
        track_id = str(item.get("id") or uuid.uuid4().hex[:8])
        title = item.get("name") or "Bilinmeyen Şarkı"
        artist = item.get("artist_name") or "Açık Katalog"
        thumb = item.get("image") or item.get("album_image") or ""
        results.append({
            "id": track_id,
            "title": f"{artist} - {title}",
            "channel": f"Jamendo Açık Arşiv • {artist}",
            "url": audio_url,
            "thumbnail": thumb,
        })
    return results


def search_open_tracks(query: str, limit: int = 6) -> list[dict]:
    """
    Bulut IP engeline takilmadan tarayicida sarki aramak icin
    Jamendo acik muzik katalogunu sorgular.
    """
    q = query.strip()
    slug_tag = re.sub(r"[^a-zA-Z0-9]+", "", q.lower())

    queries_to_try = [
        {
            "client_id": JAMENDO_CLIENT_ID,
            "format": "json",
            "limit": limit,
            "search": q,
            "include": "musicinfo",
        },
        {
            "client_id": JAMENDO_CLIENT_ID,
            "format": "json",
            "limit": limit,
            "namesearch": q,
            "include": "musicinfo",
        },
    ]
    if slug_tag:
        queries_to_try.append({
            "client_id": JAMENDO_CLIENT_ID,
            "format": "json",
            "limit": limit,
            "tags": slug_tag,
            "include": "musicinfo",
        })

    for params_dict in queries_to_try:
        try:
            found = _query_jamendo(params_dict)
            if found:
                return found[:limit]
        except Exception:
            continue

    return []


def download_direct_audio(url: str, output_dir: str = "downloads") -> tuple[str, str]:
    """
    Dogrudan ses dosyasina giden HTTP/HTTPS baglantisini indirir.
    """
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Geçersiz ses bağlantısı.")
    if is_youtube_url(url):
        raise RuntimeError(
            "YouTube bağlantıları sunucu IP engeli nedeniyle indirilemiyor. "
            "Lütfen 'Dosya Yükle (MP3 / WAV)' sekmesini veya 'Hazır Karaoke Şarkıları' listesini kullanın."
        )

    os.makedirs(output_dir, exist_ok=True)
    ext = os.path.splitext(parsed.path)[1].lower()
    if ext not in (".mp3", ".wav", ".m4a", ".ogg"):
        ext = ".mp3"

    file_id = uuid.uuid4().hex[:10]
    out_path = os.path.join(output_dir, f"{file_id}{ext}")

    req = urllib.request.Request(url.strip(), headers={"User-Agent": "AI-Karaoke-Studio/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp, open(out_path, "wb") as f:
        shutil.copyfileobj(resp, f)

    clean_name = urllib.parse.unquote(os.path.basename(parsed.path)) or f"parca_{file_id}{ext}"
    title = os.path.splitext(clean_name)[0]
    return out_path, title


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


def find_cached_by_title(title: str) -> dict | None:
    base_dir = os.path.join("separated", MODEL_FOLDER)
    if not os.path.exists(base_dir):
        return None
    target_norm = clean_song_title(title).lower()
    if len(target_norm) < 4:
        return None

    for track_id in os.listdir(base_dir):
        cached = get_cached_result(track_id)
        if cached:
            cached_norm = clean_song_title(cached["title"]).lower()
            if cached_norm == target_norm:
                return cached
    return None


def save_cache_meta(track_id: str, title: str, lyrics: list[dict]):
    track_dir = os.path.join("separated", MODEL_FOLDER, track_id)
    os.makedirs(track_dir, exist_ok=True)
    meta_path = os.path.join(track_dir, "karaoke_meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump({"title": title, "lyrics": lyrics}, f, ensure_ascii=False, indent=2)


def get_best_lyrics(vocals_path: str, title: str, gemini_key: str, whisper_size: str) -> list[dict]:
    official_lyrics = fetch_official_synced_lyrics(title, vocals_path)
    if official_lyrics:
        return official_lyrics

    raw_lyrics = extract_word_timestamps(vocals_path, model_size=whisper_size)
    effective_key = resolve_gemini_api_key(gemini_key)
    return refine_lyrics_with_gemini(raw_lyrics, title, effective_key)


def _cleanup_file(path: str | None):
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except Exception:
            pass


def execute_url_job(job_id: str, url: str, title_hint: str, gemini_key: str, whisper_size: str):
    audio_path = None
    try:
        effective_key = resolve_gemini_api_key(gemini_key)

        JOBS[job_id]["step"] = "1/3 Secilen parca aliniyor..."
        audio_path, fetched_title = download_direct_audio(url)
        final_title = (title_hint or "").strip() or fetched_title
        track_id = os.path.splitext(os.path.basename(audio_path))[0]

        cached = get_cached_result(track_id) or find_cached_by_title(final_title)
        if cached:
            JOBS[job_id] = {"status": "completed", "step": "Hazir arsivden aninda yuklendi!", "result": cached}
            return

        def update_step(msg: str):
            JOBS[job_id]["step"] = msg

        JOBS[job_id]["step"] = "2/3 Ses kanallari hazirlaniyor..."
        vocals_path, inst_path = separate_audio(audio_path, progress_callback=update_step)

        JOBS[job_id]["step"] = "3/3 Sarkı sozleri eslestiriliyor..."
        final_lyrics = get_best_lyrics(vocals_path, final_title, effective_key, whisper_size)

        save_cache_meta(track_id, final_title, final_lyrics)

        result = {
            "track_id": track_id,
            "title": final_title,
            "vocals_url": "/" + vocals_path.replace("\\", "/"),
            "inst_url": "/" + inst_path.replace("\\", "/"),
            "lyrics": final_lyrics,
        }
        JOBS[job_id] = {"status": "completed", "step": "Tamamlandı!", "result": result}
    except Exception as e:
        JOBS[job_id] = {"status": "failed", "step": "Hata oluştu", "error": str(e)}
    finally:
        _cleanup_file(audio_path)


def execute_upload_job(job_id: str, save_path: str, safe_name: str, gemini_key: str, whisper_size: str):
    try:
        effective_key = resolve_gemini_api_key(gemini_key)
        track_id = os.path.splitext(safe_name)[0]
        cached = get_cached_result(track_id)
        if cached:
            JOBS[job_id] = {"status": "completed", "step": "Onbellekten aninda yuklendi!", "result": cached}
            return

        def update_step(msg: str):
            JOBS[job_id]["step"] = msg

        JOBS[job_id]["step"] = "1/2 Ses kanallari hazirlaniyor..."
        vocals_path, inst_path = separate_audio(save_path, progress_callback=update_step)

        JOBS[job_id]["step"] = "2/2 Sarkı sozleri eslestiriliyor..."
        final_lyrics = get_best_lyrics(vocals_path, safe_name, effective_key, whisper_size)

        save_cache_meta(track_id, safe_name, final_lyrics)

        result = {
            "track_id": track_id,
            "title": safe_name,
            "vocals_url": "/" + vocals_path.replace("\\", "/"),
            "inst_url": "/" + inst_path.replace("\\", "/"),
            "lyrics": final_lyrics,
        }
        JOBS[job_id] = {"status": "completed", "step": "Tamamlandı!", "result": result}
    except Exception as e:
        JOBS[job_id] = {"status": "failed", "step": "Hata oluştu", "error": str(e)}
    finally:
        _cleanup_file(save_path)


def queue_worker_loop():
    while True:
        task = JOB_QUEUE.get()
        job_id = task["job_id"]
        try:
            if task["type"] == "url":
                execute_url_job(
                    job_id,
                    task["url"],
                    task.get("title", ""),
                    task["gemini_key"],
                    task["whisper_size"],
                )
            elif task["type"] == "upload":
                execute_upload_job(job_id, task["save_path"], task["safe_name"], task["gemini_key"], task["whisper_size"])
        finally:
            with QUEUE_LOCK:
                if job_id in PENDING_ORDER:
                    PENDING_ORDER.remove(job_id)
            JOB_QUEUE.task_done()


threading.Thread(target=queue_worker_loop, daemon=True).start()


def enqueue_job(job_id: str, payload: dict):
    with QUEUE_LOCK:
        PENDING_ORDER.append(job_id)
        pos = len(PENDING_ORDER)
    step_msg = "İşlem başlatılıyor..." if pos == 1 else f"⏳ Sırada {pos}. kişisiniz (Önünüzde {pos - 1} işlem var)..."
    JOBS[job_id] = {
        "status": "processing",
        "step": step_msg,
        "started_at": time.monotonic(),
    }
    JOB_QUEUE.put(payload)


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


@app.get("/api/search")
async def api_search(q: str):
    if not q or not q.strip():
        raise HTTPException(status_code=400, detail="Arama sorgusu boş olamaz.")
    try:
        results = search_open_tracks(q.strip(), limit=6)
        return {"results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Katalog arama hatası: {str(e)}")


@app.post("/api/process-youtube")
async def api_process_youtube(
    url: str = Form(...),
    title: str = Form(""),
    gemini_key: str = Form(""),
    whisper_size: str = Form("base"),
):
    if is_youtube_url(url):
        raise HTTPException(
            status_code=400,
            detail="YouTube sunucu IP engeli nedeniyle desteklenmiyor. 'Dosya Yükle (MP3 / WAV)' sekmesini kullanın veya 'Hazır Karaoke Şarkıları' listesinden seçin.",
        )

    effective_key = resolve_gemini_api_key(gemini_key)
    job_id = str(uuid.uuid4())
    enqueue_job(job_id, {
        "job_id": job_id,
        "type": "url",
        "url": url,
        "title": title,
        "gemini_key": effective_key,
        "whisper_size": whisper_size,
    })
    return {"job_id": job_id}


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
    save_path = os.path.join("uploads", safe_name)
    with open(save_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    job_id = str(uuid.uuid4())
    enqueue_job(job_id, {
        "job_id": job_id,
        "type": "upload",
        "save_path": save_path,
        "safe_name": safe_name,
        "gemini_key": effective_key,
        "whisper_size": whisper_size,
    })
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
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Görev bulunamadı.")

    response_job = dict(job)
    started_at = response_job.pop("started_at", None)

    if response_job.get("status") == "processing":
        elapsed = int(time.monotonic() - started_at) if started_at else 0
        with QUEUE_LOCK:
            if job_id in PENDING_ORDER:
                idx = PENDING_ORDER.index(job_id)
                if idx > 0:
                    response_job["step"] = f"⏳ Sırada {idx + 1}. kişisiniz (Önünüzde {idx} işlem var) • {elapsed} sn"
                    return response_job
        base_step = response_job.get("step", "İşleniyor...")
        response_job["step"] = f"{base_step} ({elapsed} sn)"

    return response_job