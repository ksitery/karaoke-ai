import os
import tempfile
import yt_dlp


def _parse_cookie_pool() -> list[str]:
    """
    YTDLP_COOKIES_LIST (||| ile ayrilmis birden fazla Netscape cookie blogu) veya
    YTDLP_COOKIES (tek Netscape cookie blogu) ortam degiskenlerinden
    denenecek cookie metinleri listesini olusturur.
    """
    pool: list[str] = []

    raw_list = (os.getenv("YTDLP_COOKIES_LIST") or "").strip()
    if raw_list:
        for block in raw_list.split("|||"):
            cleaned = block.strip()
            if cleaned:
                pool.append(cleaned)

    raw_single = (os.getenv("YTDLP_COOKIES") or "").strip()
    if raw_single and raw_single not in pool:
        pool.append(raw_single)

    return pool


def _write_cookie_temp(cookie_text: str) -> tuple[str, str]:
    tmp_dir = tempfile.mkdtemp(prefix="yt_cookies_")
    cookie_path = os.path.join(tmp_dir, "cookies.txt")
    with open(cookie_path, "w", encoding="utf-8") as f:
        f.write(cookie_text)
    return cookie_path, tmp_dir


def _cleanup_cookiefile(tmp_dir: str | None) -> None:
    if not tmp_dir or not os.path.exists(tmp_dir):
        return
    for root, _, files in os.walk(tmp_dir, topdown=False):
        for name in files:
            try:
                os.remove(os.path.join(root, name))
            except OSError:
                pass
    try:
        os.rmdir(tmp_dir)
    except OSError:
        pass


def _base_ydl_opts(cookie_path: str | None = None) -> dict:
    opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "nocheckcertificate": True,
        "ignore_no_formats_error": False,
    }
    if cookie_path and os.path.exists(cookie_path):
        opts["cookiefile"] = cookie_path
    return opts


def _is_bot_or_auth_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    markers = [
        "sign in to confirm you're not a bot",
        "confirm you're not a bot",
        "bot",
        "login required",
        "cookies",
        "429",
        "too many requests",
    ]
    return any(m in msg for m in markers)


def search_youtube(query: str, max_results: int = 5) -> list[dict]:
    """
    YouTube uzerinde sarki arar; cookie havuzu varsa sirayla dener.
    """
    cookie_pool = _parse_cookie_pool()
    candidates: list[str | None] = list(cookie_pool) if cookie_pool else [None]
    last_error: Exception | None = None

    for cookie_text in candidates:
        cookie_path: str | None = None
        tmp_dir: str | None = None
        try:
            if cookie_text:
                cookie_path, tmp_dir = _write_cookie_temp(cookie_text)

            ydl_opts = {
                **_base_ydl_opts(cookie_path),
                "extract_flat": True,
            }
            search_query = f"ytsearch{max_results}:{query} official audio"
            results = []

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(search_query, download=False)
                for entry in info.get("entries", []):
                    if not entry:
                        continue
                    video_id = entry.get("id")
                    if not video_id:
                        continue
                    results.append({
                        "id": video_id,
                        "title": entry.get("title", "Bilinmeyen Şarkı"),
                        "channel": entry.get("channel") or entry.get("uploader", "YouTube"),
                        "url": f"https://www.youtube.com/watch?v={video_id}",
                        "thumbnail": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                    })

            return results
        except Exception as exc:
            last_error = exc
            continue
        finally:
            _cleanup_cookiefile(tmp_dir)

    if last_error:
        raise last_error
    return []


def download_audio(url: str, output_dir: str = "downloads") -> tuple[str, str]:
    """
    Ses kanalini indirip FFmpeg ile WAV formatina cevirir.
    Birden fazla cookie kaynagi, esnek format secenegi ve player_client yedegini sirayla dener.
    """
    os.makedirs(output_dir, exist_ok=True)
    cookie_pool = _parse_cookie_pool()
    cookie_candidates: list[str | None] = list(cookie_pool) if cookie_pool else [None]

    format_candidates: list[str] = [
        "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best",
        "bv*+ba/b",
        "best*/worst",
    ]

    client_attempts: list[list[str] | None] = [
        ["web_safari", "web"],
        ["tv_embedded", "web"],
        ["android", "web"],
        None,
    ]

    last_error: Exception | None = None

    for cookie_text in cookie_candidates:
        cookie_path: str | None = None
        tmp_dir: str | None = None
        try:
            if cookie_text:
                cookie_path, tmp_dir = _write_cookie_temp(cookie_text)

            for clients in client_attempts:
                for fmt in format_candidates:
                    ydl_opts = {
                        **_base_ydl_opts(cookie_path),
                        "format": fmt,
                        "outtmpl": os.path.join(output_dir, "%(id)s.%(ext)s"),
                        "postprocessors": [
                            {
                                "key": "FFmpegExtractAudio",
                                "preferredcodec": "wav",
                            }
                        ],
                    }
                    if clients:
                        ydl_opts["extractor_args"] = {"youtube": {"player_client": clients}}

                    try:
                        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                            info = ydl.extract_info(url, download=True)
                            video_id = info.get("id")
                            title = info.get("title", video_id)
                            wav_path = os.path.join(output_dir, f"{video_id}.wav")
                            if os.path.exists(wav_path):
                                return wav_path, title
                    except Exception as exc:
                        last_error = exc
                        if _is_bot_or_auth_error(exc):
                            break
                        continue
        finally:
            _cleanup_cookiefile(tmp_dir)

    if last_error:
        raise last_error
    raise RuntimeError("Ses dosyası indirilemedi.")