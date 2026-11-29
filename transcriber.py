import gc
import json
import os
import re
from faster_whisper import WhisperModel
from google import genai
from google.genai import types
import syncedlyrics


def clean_song_title(raw_title: str) -> str:
    """
    Şarkı başlığındaki (Official Video, Lyrics, 4K vb.) parantezleri
    temizleyerek orijinal şarkı sözü veritabanında tam eşleşme sağlar.
    """
    cleaned = re.sub(r"\(.*?\)|\[.*?\]|【.*?】", "", raw_title)
    cleaned = re.sub(
        r"(?i)\b(official|video|audio|lyrics|lyric|mv|hd|4k|hq|remastered|clip|klip|şarkı sözleri)\b",
        "",
        cleaned,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_|")
    return cleaned if cleaned else raw_title


def parse_lrc_to_lines(lrc_text: str) -> list[dict]:
    """
    Zaman damgalı LRC formatını ([mm:ss.xx] Söz) satır ve kelime bazlı
    karaoke zaman çizelgesine dönüştürür.
    """
    pattern = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\](.*)")
    raw_entries = []

    for line in lrc_text.splitlines():
        match = pattern.match(line.strip())
        if match:
            minutes = int(match.group(1))
            seconds = float(match.group(2))
            text = match.group(3).strip()
            start_time = round(minutes * 60 + seconds, 2)
            if text:
                raw_entries.append({"start": start_time, "text": text})

    lines = []
    for i, entry in enumerate(raw_entries):
        start = entry["start"]
        end = (
            raw_entries[i + 1]["start"]
            if i + 1 < len(raw_entries)
            else round(start + 4.0, 2)
        )
        end = max(round(start + 0.5, 2), min(end, round(start + 8.0, 2)))

        raw_words = entry["text"].split()
        words = []
        if raw_words:
            step = (end - start) / len(raw_words)
            for idx, w in enumerate(raw_words):
                w_start = round(start + idx * step, 2)
                w_end = round(start + (idx + 1) * step, 2)
                words.append({"word": w, "start": w_start, "end": w_end})

        lines.append({
            "start": start,
            "end": end,
            "text": entry["text"],
            "words": words,
        })

    return lines


def fetch_official_synced_lyrics(title: str, vocals_path: str = "") -> list[dict] | None:
    """
    LRCLIB ve Musixmatch veritabanlarından resmi zaman damgalı şarkı sözlerini çeker.
    Ek Whisper başlangıç taramasını atlayarak hız ve bellek tasarrufu sağlar.
    """
    clean_query = clean_song_title(title)
    try:
        lrc_data = syncedlyrics.search(clean_query, synced_only=True)
        if lrc_data:
            parsed = parse_lrc_to_lines(lrc_data)
            if len(parsed) >= 3:
                return parsed
    except Exception:
        pass
    return None


def extract_word_timestamps(vocals_path: str, model_size: str = "base") -> list[dict]:
    """
    Saf vokal dosyasından kelime bazlı zaman damgalarını Faster-Whisper ile çıkarır
    ve işlem sonunda modeli bellekten temizler.
    """
    normalized = (model_size or "base").strip().lower()
    if normalized not in ("tiny", "base", "small", "medium"):
        normalized = "base"

    model = None
    lines = []
    try:
        model = WhisperModel(
            normalized,
            device="cpu",
            compute_type="int8",
            cpu_threads=1,
            num_workers=1,
        )
        segments, _ = model.transcribe(
            vocals_path,
            word_timestamps=True,
            vad_filter=True,
            vad_parameters=dict(min_silence_duration_ms=400),
        )

        for seg in segments:
            words = []
            if seg.words:
                for w in seg.words:
                    words.append({
                        "word": w.word.strip(),
                        "start": round(w.start, 2),
                        "end": round(w.end, 2),
                    })
            line_text = seg.text.strip()
            if line_text:
                lines.append({
                    "start": round(seg.start, 2),
                    "end": round(seg.end, 2),
                    "text": line_text,
                    "words": words,
                })
    finally:
        if model is not None:
            del model
        gc.collect()

    return lines


def refine_lyrics_with_gemini(lines: list[dict], song_title: str, api_key: str) -> list[dict]:
    """
    Gemini ile sadece yazım hatalarını düzeltir; zaman damgalarını korur.
    """
    if not api_key or not lines:
        return lines

    try:
        client = genai.Client(api_key=api_key)
        compact_lines = [{"id": i, "text": line["text"]} for i, line in enumerate(lines)]

        prompt = (
            f"Sen profesyonel bir müzik ve şarkı sözü editörüsün. Şarkı adı: '{song_title}'. "
            "Aşağıdaki JSON dizisindeki şarkı sözlerini orijinal şarkı sözlerine göre düzelt. "
            "Sadece yanlış yazılan veya eksik duyulan kelimeleri düzelt; 'id' değerlerini ve satır sayısını kesinlikle değiştirme.\n\n"
            f"{json.dumps(compact_lines, ensure_ascii=False)}"
        )

        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
            ),
        )

        corrected_list = json.loads(response.text)
        corrected_map = {item["id"]: item["text"] for item in corrected_list}

        for i, line in enumerate(lines):
            if i in corrected_map and corrected_map[i].strip():
                new_text = corrected_map[i].strip()
                line["text"] = new_text
                new_words = new_text.split()
                old_words = line.get("words", [])

                if len(new_words) == len(old_words):
                    for w_obj, nw in zip(old_words, new_words):
                        w_obj["word"] = nw
                elif old_words:
                    start_t = line["start"]
                    end_t = line["end"]
                    step = (end_t - start_t) / max(1, len(new_words))
                    line["words"] = [
                        {
                            "word": nw,
                            "start": round(start_t + idx * step, 2),
                            "end": round(start_t + (idx + 1) * step, 2),
                        }
                        for idx, nw in enumerate(new_words)
                    ]
        return lines
    except Exception:
        return lines