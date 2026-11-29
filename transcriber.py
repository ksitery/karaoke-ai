import json
import re
from google import genai
from google.genai import types
import syncedlyrics


def clean_song_title(raw_title: str) -> str:
    """
    Sarki basligindaki indirme sitesi oneklerini, tire/alt cizgileri ve
    (Official Video, Lyrics, 4K vb.) ifadelerini temizleyip duzgun arama terimi uretir.
    """
    cleaned = re.sub(r"\.[a-z0-9]{2,5}$", "", raw_title.strip(), flags=re.I)
    cleaned = re.sub(r"(?i)^mp3indirdur[-_\s]*", "", cleaned)
    cleaned = re.sub(r"\(.*?\)|\[.*?\]|【.*?】", "", cleaned)
    cleaned = re.sub(
        r"(?i)\b(official|video|audio|lyrics|lyric|mv|hd|4k|hq|remastered|clip|klip|şarkı sözleri)\b",
        "",
        cleaned,
    )
    cleaned = re.sub(r"[-_]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_|")
    return cleaned if cleaned else raw_title


def _normalize_tr(text: str) -> str:
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    return re.sub(r"[^a-z0-9\s]", " ", text.translate(tr_map).lower()).strip()


def _is_plausible_match(query: str, lyrics_text: str) -> bool:
    """
    Donen soz metninin sorgudaki ana kelimelerle en azindan bir kisim
    uyusup uyusmadigini kontrol eder; alakasiz sarki sozlerini elemeye yarar.
    """
    q_tokens = [t for t in _normalize_tr(query).split() if len(t) >= 3]
    if not q_tokens:
        return True
    sample_norm = _normalize_tr(lyrics_text[:600])
    matched = sum(1 for tok in q_tokens if tok in sample_norm)
    return matched >= 1


def parse_lrc_to_lines(lrc_text: str) -> list[dict]:
    """
    Zaman damgali LRC formatini ([mm:ss.xx] Soz) satir ve kelime bazli
    karaoke zaman cizelgesine donusturur.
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


def _plain_lyrics_to_lines(plain_text: str) -> list[dict]:
    """
    Zaman damgasi olmayan duz sarki sozlerini satir satir zaman cizelgesine cevirir.
    """
    lines: list[dict] = []
    cursor = 0.0
    for raw_line in plain_text.splitlines():
        text = raw_line.strip()
        if not text or (text.startswith("[") and text.endswith("]")):
            continue
        duration = max(2.5, min(6.0, round(len(text.split()) * 0.45, 2)))
        start = round(cursor, 2)
        end = round(start + duration, 2)
        words_list = text.split()
        step = duration / max(1, len(words_list))
        words = [
            {
                "word": w,
                "start": round(start + idx * step, 2),
                "end": round(start + (idx + 1) * step, 2),
            }
            for idx, w in enumerate(words_list)
        ]
        lines.append({
            "start": start,
            "end": end,
            "text": text,
            "words": words,
        })
        cursor = end + 0.4
    return lines


def fetch_official_synced_lyrics(title: str, vocals_path: str = "") -> list[dict] | None:
    """
    Sarki adina uygun zaman damgali sozleri arar; alakasiz eslesmeleri ayiklar.
    """
    clean_query = clean_song_title(title)
    try:
        lrc_data = syncedlyrics.search(clean_query, synced_only=True)
        if lrc_data and _is_plausible_match(clean_query, lrc_data):
            parsed = parse_lrc_to_lines(lrc_data)
            if len(parsed) >= 3:
                return parsed
    except Exception:
        pass

    try:
        plain_data = syncedlyrics.search(clean_query, synced_only=False)
        if plain_data and _is_plausible_match(clean_query, plain_data):
            parsed_plain = _plain_lyrics_to_lines(plain_data)
            if len(parsed_plain) >= 3:
                return parsed_plain
    except Exception:
        pass

    return None


def extract_word_timestamps(vocals_path: str, model_size: str = "base") -> list[dict]:
    """
    Dusuk bellekli modda agir yerel model yuklemeden bos liste dondurur.
    """
    return []


def refine_lyrics_with_gemini(lines: list[dict], song_title: str, api_key: str) -> list[dict]:
    """
    Gemini ile sadece yazim hatalarini duzeltir; zaman damgalarini korur.
    """
    if not api_key or not lines:
        return lines

    try:
        client = genai.Client(api_key=api_key)
        compact_lines = [{"id": i, "text": line["text"]} for i, line in enumerate(lines)]

        prompt = (
            f"Sen profesyonel bir muzik ve sarki sozu editorusun. Sarki adi: '{song_title}'. "
            "Asagidaki JSON dizisindeki sarki sozlerini orijinal sarki sozlerine gore duzelt. "
            "Sadece yanlis yazilan veya eksik duyulan kelimeleri duzelt; 'id' degerlerini ve satir sayisini kesinlikle degistirme.\n\n"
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