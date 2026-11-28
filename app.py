import base64
import json
import os
import streamlit as st
import streamlit.components.v1 as components

from separator import separate_audio
from transcriber import extract_word_timestamps, refine_lyrics_with_gemini
from youtube_fetcher import download_audio, search_youtube

st.set_page_config(page_title="AI Karaoke Stüdyosu", page_icon="🎤", layout="wide")


def file_to_base64(path: str) -> str:
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")


def render_karaoke_player(inst_b64: str, vocal_b64: str, lyrics: list[dict], song_title: str):
    lyrics_json = json.dumps(lyrics, ensure_ascii=False)
    html_code = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <style>
        body {{
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            background: linear-gradient(135deg, #0f172a 0%, #1e1b4b 100%);
            color: #f8fafc;
            margin: 0;
            padding: 24px;
            border-radius: 16px;
        }}
        .header {{
            text-align: center;
            margin-bottom: 20px;
        }}
        .title {{
            font-size: 22px;
            font-weight: 700;
            color: #38bdf8;
        }}
        .controls {{
            display: flex;
            flex-wrap: wrap;
            gap: 16px;
            justify-content: center;
            align-items: center;
            background: rgba(255, 255, 255, 0.06);
            padding: 16px;
            border-radius: 12px;
            margin-bottom: 20px;
        }}
        button {{
            background: #38bdf8;
            color: #0f172a;
            border: none;
            padding: 10px 22px;
            font-size: 16px;
            font-weight: 700;
            border-radius: 8px;
            cursor: pointer;
            transition: 0.2s;
        }}
        button:hover {{ background: #7dd3fc; }}
        .slider-box {{
            display: flex;
            flex-direction: column;
            align-items: center;
            font-size: 13px;
            color: #cbd5e1;
        }}
        input[type="range"] {{ width: 140px; cursor: pointer; }}
        .lyrics-stage {{
            height: 340px;
            overflow-y: auto;
            background: rgba(0, 0, 0, 0.35);
            border-radius: 14px;
            padding: 28px;
            text-align: center;
            scroll-behavior: smooth;
            border: 1px solid rgba(56, 189, 248, 0.25);
        }}
        .line {{
            font-size: 24px;
            margin: 18px 0;
            color: #64748b;
            transition: all 0.25s ease;
            line-height: 1.5;
        }}
        .line.active {{
            font-size: 30px;
            font-weight: 700;
            color: #e2e8f0;
            transform: scale(1.03);
        }}
        .word {{
            display: inline-block;
            margin: 0 4px;
            transition: color 0.1s ease, text-shadow 0.1s ease;
        }}
        .word.sung {{
            color: #facc15;
            text-shadow: 0 0 14px rgba(250, 204, 21, 0.85);
        }}
        .time-display {{
            font-variant-numeric: tabular-nums;
            font-size: 14px;
            color: #94a3b8;
        }}
    </style>
    </head>
    <body>
        <div class="header">
            <div class="title">🎤 {song_title}</div>
        </div>

        <div class="controls">
            <button id="playBtn" onclick="togglePlay()">▶ Başlat</button>
            <button onclick="restartSong()" style="background:#94a3b8;">⏮ Başa Sar</button>
            <div class="slider-box">
                <span>İlerleme (<span id="timeText">0:00</span>)</span>
                <input type="range" id="seekSlider" min="0" max="100" value="0" step="0.1" oninput="seekAudio(this.value)">
            </div>
            <div class="slider-box">
                <span>Altyapı Sesi: <span id="instVal">100%</span></span>
                <input type="range" id="instVol" min="0" max="1" step="0.05" value="1" oninput="setVolumes()">
            </div>
            <div class="slider-box">
                <span>Rehber Vokal: <span id="vocVal">15%</span></span>
                <input type="range" id="vocVol" min="0" max="1" step="0.05" value="0.15" oninput="setVolumes()">
            </div>
        </div>

        <div class="lyrics-stage" id="stage"></div>

        <audio id="instAudio" src="data:audio/wav;base64,{inst_b64}"></audio>
        <audio id="vocAudio" src="data:audio/wav;base64,{vocal_b64}"></audio>

        <script>
            const lyrics = {lyrics_json};
            const inst = document.getElementById('instAudio');
            const voc = document.getElementById('vocAudio');
            const stage = document.getElementById('stage');
            const playBtn = document.getElementById('playBtn');
            const seekSlider = document.getElementById('seekSlider');
            const timeText = document.getElementById('timeText');

            voc.volume = 0.15;

            function buildLyrics() {{
                stage.innerHTML = '';
                lyrics.forEach((line, lIdx) => {{
                    const div = document.createElement('div');
                    div.className = 'line';
                    div.id = 'line-' + lIdx;
                    if (line.words && line.words.length > 0) {{
                        line.words.forEach((w, wIdx) => {{
                            const span = document.createElement('span');
                            span.className = 'word';
                            span.id = `word-${{lIdx}}-${{wIdx}}`;
                            span.innerText = w.word;
                            div.appendChild(span);
                        }});
                    }} else {{
                        div.innerText = line.text;
                    }}
                    stage.appendChild(div);
                }});
            }}

            function togglePlay() {{
                if (inst.paused) {{
                    voc.currentTime = inst.currentTime;
                    inst.play();
                    voc.play();
                    playBtn.innerText = '⏸ Duraklat';
                }} else {{
                    inst.pause();
                    voc.pause();
                    playBtn.innerText = '▶ Devam Et';
                }}
            }}

            function restartSong() {{
                inst.currentTime = 0;
                voc.currentTime = 0;
                updateSync();
            }}

            function seekAudio(pct) {{
                if (inst.duration) {{
                    const t = (pct / 100) * inst.duration;
                    inst.currentTime = t;
                    voc.currentTime = t;
                    updateSync();
                }}
            }}

            function setVolumes() {{
                const iv = document.getElementById('instVol').value;
                const vv = document.getElementById('vocVol').value;
                inst.volume = iv;
                voc.volume = vv;
                document.getElementById('instVal').innerText = Math.round(iv * 100) + '%';
                document.getElementById('vocVal').innerText = Math.round(vv * 100) + '%';
            }}

            function formatTime(sec) {{
                const m = Math.floor(sec / 60);
                const s = Math.floor(sec % 60).toString().padStart(2, '0');
                return `${{m}}:${{s}}`;
            }}

            function updateSync() {{
                const t = inst.currentTime;
                if (inst.duration) {{
                    seekSlider.value = (t / inst.duration) * 100;
                    timeText.innerText = `${{formatTime(t)}} / ${{formatTime(inst.duration)}}`;
                }}

                lyrics.forEach((line, lIdx) => {{
                    const lineEl = document.getElementById('line-' + lIdx);
                    const isActive = t >= line.start - 0.2 && t <= line.end + 0.3;
                    if (isActive) {{
                        if (!lineEl.classList.contains('active')) {{
                            lineEl.classList.add('active');
                            lineEl.scrollIntoView({{ behavior: 'smooth', block: 'center' }});
                        }}
                    }} else {{
                        lineEl.classList.remove('active');
                    }}

                    if (line.words) {{
                        line.words.forEach((w, wIdx) => {{
                            const wEl = document.getElementById(`word-${{lIdx}}-${{wIdx}}`);
                            if (t >= w.start) {{
                                wEl.classList.add('sung');
                            }} else {{
                                wEl.classList.remove('sung');
                            }}
                        }});
                    }}
                }});
            }}

            setInterval(updateSync, 60);
            buildLyrics();
        </script>
    </body>
    </html>
    """
    components.html(html_code, height=540)


# --- SOL MENÜ (AYARLAR) ---
with st.sidebar:
    st.header("⚙️ Yapay Zeka Ayarları")
    gemini_key = st.text_input(
        "Gemini API Anahtarı (Söz Düzeltme İçin)",
        type="password",
        help="Google AI Studio'dan aldığın ücretsiz API anahtarını girersen şarkı sözlerindeki yazım hataları otomatik düzeltilir.",
    )
    whisper_size = st.selectbox(
        "Söz Algılama Modeli (Whisper)",
        ["base", "small", "medium"],
        index=0,
        help="base hızlıdır; small ve medium Türkçe şarkılarda daha yüksek doğruluk verir.",
    )
    st.markdown("---")
    st.caption("Modeller: Meta Demucs (Vokal Silme) + Faster-Whisper (Zamanlama) + Gemini 2.5 Flash (Söz Editörü)")

# --- ANA EKRAN ---
st.title("🎤 AI Karaoke Stüdyosu")
st.write("İstediğin şarkıyı YouTube'da ara veya ses dosyanı yükle; yapay zeka vokali silip sözleri senkronize etsin.")

if "search_results" not in st.session_state:
    st.session_state.search_results = []
if "karaoke_ready" not in st.session_state:
    st.session_state.karaoke_ready = None

tab1, tab2 = st.tabs(["🔍 YouTube'dan Şarkı Ara", "📁 Dosya Yükle (MP3 / WAV)"])

selected_audio_path = None
selected_title = None

with tab1:
    col1, col2 = st.columns([4, 1])
    with col1:
        query = st.text_input("Şarkı veya sanatçı adı yazın:", placeholder="Örn: Tarkan Kuzu Kuzu, Sezen Aksu...")
    with col2:
        st.write("")
        st.write("")
        search_btn = st.button("YouTube'da Ara", use_container_width=True)

    if search_btn and query:
        with st.spinner("YouTube'da aranıyor..."):
            st.session_state.search_results = search_youtube(query, max_results=5)

    for idx, item in enumerate(st.session_state.search_results):
        c1, c2, c3 = st.columns([1, 4, 1.5])
        with c1:
            st.image(item["thumbnail"], use_container_width=True)
        with c2:
            st.subheader(item["title"])
            st.caption(f"Kanal: {item['channel']}")
        with c3:
            st.write("")
            if st.button("🎤 Karaoke Yap", key=f"yt_{idx}", use_container_width=True):
                with st.status("Karaoke hazırlanıyor...", expanded=True) as status:
                    st.write("1/3 📥 Şarkı YouTube'dan indiriliyor...")
                    mp3_path, title = download_audio(item["url"])

                    st.write("2/3 🎹 Demucs yapay zekası vokali silip altyapıyı ayırıyor...")
                    vocals_path, inst_path = separate_audio(mp3_path)

                    st.write("3/3 📝 Whisper ve Gemini sözleri saniyesiyle eşleştiriyor...")
                    raw_lyrics = extract_word_timestamps(vocals_path, model_size=whisper_size)
                    final_lyrics = refine_lyrics_with_gemini(raw_lyrics, title, gemini_key)

                    st.session_state.karaoke_ready = {
                        "title": title,
                        "vocals": vocals_path,
                        "inst": inst_path,
                        "lyrics": final_lyrics,
                    }
                    status.update(label="✅ Karaoke hazır!", state="complete", expanded=False)

with tab2:
    uploaded_file = st.file_uploader("Bilgisayarınızdan bir şarkı yükleyin", type=["mp3", "wav", "m4a", "ogg"])
    if uploaded_file is not None:
        if st.button("🎤 Yüklenen Şarkıyı Karaokeye Çevir"):
            os.makedirs("uploads", exist_ok=True)
            save_path = os.path.join("uploads", uploaded_file.name)
            with open(save_path, "wb") as f:
                f.write(uploaded_file.getbuffer())

            with st.status("Karaoke hazırlanıyor...", expanded=True) as status:
                st.write("1/2 🎹 Demucs yapay zekası vokali silip altyapıyı ayırıyor...")
                vocals_path, inst_path = separate_audio(save_path)

                st.write("2/2 📝 Whisper ve Gemini sözleri saniyesiyle eşleştiriyor...")
                raw_lyrics = extract_word_timestamps(vocals_path, model_size=whisper_size)
                final_lyrics = refine_lyrics_with_gemini(raw_lyrics, uploaded_file.name, gemini_key)

                st.session_state.karaoke_ready = {
                    "title": uploaded_file.name,
                    "vocals": vocals_path,
                    "inst": inst_path,
                    "lyrics": final_lyrics,
                }
                status.update(label="✅ Karaoke hazır!", state="complete", expanded=False)

# --- KARAOKE SAHNESİ ---
if st.session_state.karaoke_ready:
    data = st.session_state.karaoke_ready
    st.markdown("---")
    inst_b64 = file_to_base64(data["inst"])
    vocal_b64 = file_to_base64(data["vocals"])
    render_karaoke_player(inst_b64, vocal_b64, data["lyrics"], data["title"])

    d1, d2 = st.columns(2)
    with d1:
        with open(data["inst"], "rb") as f:
            st.download_button(
                "⬇️ Sadece Altyapıyı İndir (Enstrümantal WAV)",
                data=f,
                file_name=f"{data['title']}_altyapi.wav",
                mime="audio/wav",
                use_container_width=True,
            )
    with d2:
        with open(data["vocals"], "rb") as f:
            st.download_button(
                "⬇️ Sadece Vokal Kanalını İndir (WAV)",
                data=f,
                file_name=f"{data['title']}_vokal.wav",
                mime="audio/wav",
                use_container_width=True,
            )