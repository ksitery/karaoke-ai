import os
import tempfile
import yt_dlp


def _parse_cookie_pool() -> list[str]:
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
        "socket_timeout": 20,
    }
    if cookie_path and os.path.exists(cookie_path):
        opts["cookiefile"] = cookie_path
    return opts


def search_youtube(query: str, max_results: int = 5) -> list[dict]:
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
            search_query = f"ytsearch{max_results}:{query}"
            results = []

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(search_query, download=False)
                for entry in (info or {}).get("entries", []) or []:
                    if not entry:
                        continue
                    video_id = entry.get("id")
                    if not video_id:
                        continue
                    results.append({
                        "id": video_id,
                        "title": entry.get("title") or "Bilinmeyen Şarkı",
                        "channel": entry.get("channel") or entry.get("uploader") or "YouTube",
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
    os.makedirs(output_dir, exist_ok=True)
    cookie_pool = _parse_cookie_pool()
    cookie_candidates: list[str | None] = list(cookie_pool) if cookie_pool else [None]

    format_candidates: list[str | None] = [
        "bestaudio/best",
        "best",
        None,
    ]

    client_attempts: list[list[str] | None] = [
        ["web"],
        ["tv_embedded"],
        ["mweb"],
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
                    ydl_opts: dict = {
                        **_base_ydl_opts(cookie_path),
                        "outtmpl": os.path.join(output_dir, "%(id)s.%(ext)s"),
                        "postprocessors": [
                            {
                                "key": "FFmpegExtractAudio",
                                "preferredcodec": "mp3",
                                "preferredquality": "128",
                            }
                        ],
                    }
                    if fmt:
                        ydl_opts["format"] = fmt
                    if clients:
                        ydl_opts["extractor_args"] = {"youtube": {"player_client": clients}}

                    try:
                        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                            info = ydl.extract_info(url, download=True) or {}
                            video_id = info.get("id")
                            if not video_id:
                                continue
                            title = info.get("title") or video_id
                            mp3_path = os.path.join(output_dir, f"{video_id}.mp3")
                            if os.path.exists(mp3_path) and os.path.getsize(mp3_path) > 0:
                                return mp3_path, title
                    except Exception as exc:
                        last_error = exc
                        continue
        finally:
            _cleanup_cookiefile(tmp_dir)

    if last_error:
        raise last_error
    raise RuntimeError("Ses dosyası indirilemedi.")