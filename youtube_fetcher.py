import os
import yt_dlp


def search_youtube(query: str, max_results: int = 5) -> list[dict]:
    """
    YouTube üzerinde şarkı arar; orijinal stüdyo kayıtlarını öne çıkarır.
    """
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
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
            results.append({
                "id": video_id,
                "title": entry.get("title", "Bilinmeyen Şarkı"),
                "channel": entry.get("channel") or entry.get("uploader", "YouTube"),
                "url": f"https://www.youtube.com/watch?v={video_id}",
                "thumbnail": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
            })

    return results


def download_audio(url: str, output_dir: str = "downloads") -> tuple[str, str]:
    """
    En yüksek bit hızında ses kanalını kayıpsız WAV olarak indirir (Demucs kalitesini maksimuma çıkarır).
    """
    os.makedirs(output_dir, exist_ok=True)
    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": os.path.join(output_dir, "%(id)s.%(ext)s"),
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "wav",
            }
        ],
        "quiet": True,
        "no_warnings": True,
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        video_id = info.get("id")
        title = info.get("title", video_id)
        wav_path = os.path.join(output_dir, f"{video_id}.wav")

    return wav_path, title