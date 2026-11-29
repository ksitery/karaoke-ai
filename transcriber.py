import json
import os
import re
from google import genai
from google.genai import types
import syncedlyrics


def clean_song_title(raw_title: str) -> str:
    """
    Dosya veya video başlığındaki site/parantez/etiket fazlalıklarını temizleyerek
    şarkı sözü aramalarında daha iyi eşleşme sağlar.
    """
    base_name = os.path.splitext(raw_title)[0]
    cleaned = re.sub(r"\(.*?\)|\[.*?\]|【.*?】", "", base_name)
    cleaned = re.sub(
        r"(?i)\b(mp3indirdur|official|video|audio|lyrics|lyric|mv|hd|4k|hq|remastered|clip|klip|şarkı sözleri|karaoke)\b",
        "",
        cleaned,
    )
    cleaned = re.sub(r"[-_]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_|")
    return cleaned if cleaned else base_name


def _build_words_for_line(text: str, start: float, end: float) -> list[dict]:
    raw_words = text.split()
    if not raw_words:
        return []
    duration = max(0.3, end - start)
    step = duration / len(raw_words)
    return [
        {
            "word": w,
            "start": round(start + idx * step, 2),
            "end": round(start + (idx + 1) * step, 2),
        }
        for idx, w in enumerate(raw_words)
    ]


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

        lines.append({
            "start": start,
            "end": end,
            "text": entry["text"],
            "words": _build_words_for_line(entry["text"], start, end),
        })

    return lines


def _parse_plain_lyrics_to_lines(plain_text: str, line_duration: float = 3.5) -> list[dict]:
    """
    Zaman damgasız düz söz metnini varsayılan sıralı zaman aralıklarıyla satırlara böler.
    """
    raw_lines = [
        re.sub(r"^\[\d+:\d+(?:\.\d+)?\]", "", ln).strip()
        for ln in plain_text.splitlines()
    ]
    clean_lines = [ln for ln in raw_lines if ln]
    result = []
    cursor = 2.0
    for text in clean_lines:
        start = round(cursor, 2)
        end = round(start + line_duration, 2)
        result.append({
            "start": start,
            "end": end,
            "text": text,
            "words": _build_words_for_line(text, start, end),
        })
        cursor = round(end + 0.4, 2)
    return result


def fetch_official_synced_lyrics(title: str, vocals_path: str = "") -> list[dict] | None:
    """
    Senkronize veya düz şarkı sözlerini arar; bulunamazsa None döndürür.
    """
    clean_query = clean_song_title(title)
    queries = [clean_query]
    if "ask" in clean_query.lower() and "aşk" not in clean_query.lower():
        queries.append(re.sub(r"(?i)\bask\b", "Aşk", clean_query))

    for q in queries:
        try:
            lrc_data = syncedlyrics.search(q, synced_only=True)
            if lrc_data:
                parsed = parse_lrc_to_lines(lrc_data)
                if len(parsed) >= 3:
                    return parsed
        except Exception:
            pass

        try:
            plain_data = syncedlyrics.search(q, synced_only=False)
            if plain_data:
                if "[" in plain_data and "]" in plain_data:
                    parsed_lrc = parse_lrc_to_lines(plain_data)
                    if len(parsed_lrc) >= 3:
                        return parsed_lrc
                parsed_plain = _parse_plain_lyrics_to_lines(plain_data)
                if len(parsed_plain) >= 3:
                    return parsed_plain
        except Exception:
            pass

    return None


def _resolve_gemini_key(api_key: str = "") -> str:
    if api_key and api_key.strip():
        return api_key.strip()
    return (os.getenv("GEMINI_API_KEY") or "").strip()


def generate_lyrics_with_gemini(song_title: str, api_key: str = "") -> list[dict]:
    """
    Dış kaynakta söz bulunamadığında şarkı adına göre Gemini üzerinden
    satır ve tahmini zamanlamalar üretir.
    """
    resolved_key = _resolve_gemini_key(api_key)
    if not resolved_key:
        return []

    clean_title = clean_song_title(song_title)
    try:
        client = genai.Client(api_key=resolved_key)
        prompt = (
            f"Şarkı başlığı: '{clean_title}'. "
            "Bu şarkının bilinen sözlerini satır satır JSON formatında döndür. "
            "Her eleman 'start' (saniye, float), 'end' (saniye, float) ve 'text' (satır metni) içersin. "
            "Sadece geçerli bir JSON dizisi döndür, açıklama ekleme."
        )
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.2,
            ),
        )
        raw_text = (response.text or "").strip()
        if raw_text.startswith("```"):
            raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.DOTALL).strip()

        parsed = json.loads(raw_text)
        if isinstance(parsed, dict):
            parsed = parsed.get("lyrics") or parsed.get("lines") or []
        if not isinstance(parsed, list):
            return []

        lines = []
        fallback_t = 2.0
        for item in parsed:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text", "")).strip()
            if not text:
                continue
            start = float(item.get("start", fallback_t))
            end = float(item.get("end", start + 3.5))
            start = max(0.0, round(start, 2))
            end = max(round(start + 0.5, 2), round(end, 2))
            lines.append({
                "start": start,
                "end": end,
                "text": text,
                "words": _build_words_for_line(text, start, end),
            })
            fallback_t = end + 0.4

        return lines
    except Exception:
        return []


def extract_word_timestamps(vocals_path: str, model_size: str = "base", title: str = "", api_key: str = "") -> list[dict]:
    """
    Ağır yerel model yüklemeden Gemini üzerinden şarkı sözü ve zamanlama üretir.
    """
    return generate_lyrics_with_gemini(title or os.path.basename(vocals_path), api_key=api_key)


def refine_lyrics_with_gemini(lines: list[dict], song_title: str, api_key: str) -> list[dict]:
    """
    Gemini ile sadece yazım hatalarını düzeltir; zaman damgalarını korur.
    """
    resolved_key = _resolve_gemini_key(api_key)
    if not resolved_key or not lines:
        return lines

    try:
        client = genai.Client(api_key=resolved_key)
        compact_lines = [{"id": i, "text": line["text"]} for i, line in enumerate(lines)]

        prompt = (
            f"Sen profesyonel bir müzik ve şarkı sözü editörüsün. Şarkı adı: '{clean_song_title(song_title)}'. "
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

        raw_text = (response.text or "").strip()
        if raw_text.startswith("```"):
            raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.DOTALL).strip()

        corrected_list = json.loads(raw_text)
        if isinstance(corrected_list, dict):
            corrected_list = corrected_list.get("lines") or corrected_list.get("lyrics") or []
        if not isinstance(corrected_list, list):
            return lines

        corrected_map = {
            item["id"]: str(item.get("text", "")).strip()
            for item in corrected_list
            if isinstance(item, dict) and "id" in item
        }

        for i, line in enumerate(lines):
            new_text = corrected_map.get(i, "")
            if new_text:
                line["text"] = new_text
                line["words"] = _build_words_for_line(new_text, line["start"], line["end"])
        return lines
    except Exception:
        return lines