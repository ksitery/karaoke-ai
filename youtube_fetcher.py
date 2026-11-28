import os
import tempfile
import yt_dlp


def _build_cookiefile_if_present() -> tuple[str | None, str | None]:
    """
    YTDLP_COOKIES ortam değişkeninde Netscape formatında YouTube çerezleri varsa
    geçici bir dosyaya yazar ve (dosya_yolu, gecici_klasor_yolu) döndürür.
    """
    raw_cookies = (os.getenv("YTDLP_COOKIES") or "").strip()
    if not raw_cookies:
        return None, None

    tmp_dir = tempfile.mkdtemp(prefix="yt_cookies_")
    cookie_path = os.path.join(tmp_dir, "cookies.txt")
    with open(cookie_path, "w", encoding="utf-8") as f:
        f.write(raw_cookies)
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
    }
    if cookie_path and os.path.exists(cookie_path):
        opts["cookiefile"] = cookie_path
    return opts


def search_youtube(query: str, max_results: int = 5) -> list[dict]:
    """
    YouTube üzerinde şarkı arar; orijinal stüdyo kayıtlarını öne çıkarır.
    """
    cookie_path, tmp_dir = _build_cookiefile_if_present()
    try:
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
    finally:
        _cleanup_cookiefile(tmp_dir)


def download_audio(url: str, output_dir: str = "downloads") -> tuple[str, str]:
    """
    En yüksek bit hızında ses kanalını kayıpsız WAV olarak indirir (Demucs kalitesini maksimuma çıkarır).
    Bulut IP'lerinde bot doğrulaması çıkarsa farklı player_client seçenekleriyle yedek deneme yapar.
    """
    os.makedirs(output_dir, exist_ok=True)
    cookie_path, tmp_dir = _build_cookiefile_if_present()

    client_attempts: list[list[str] | None] = [
        None,
        ["android", "web"],
        ["tv_embedded", "web_safari"],
        ["ios", "mweb"],
    ]

    last_error: Exception | None = None

    try:
        for clients in client_attempts:
            ydl_opts = {
                **_base_ydl_opts(cookie_path),
                "format": "bestaudio/best",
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
                continue

        if last_error:
            raise last_error
        raise RuntimeError("Ses dosyası indirilemedi.")
    finally:
        _cleanup_cookiefile(tmp_dir)