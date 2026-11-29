import os
import re
import subprocess
import sys
import torch


def separate_audio(input_path: str, output_dir: str = "separated", progress_callback=None) -> tuple[str, str]:
    """
    Demucs işlemini dengeli segment boyutu, düşük bellek kullanımı ve canlı
    ilerleme takibiyle çalıştırır.
    """
    os.makedirs(output_dir, exist_ok=True)
    track_name = os.path.splitext(os.path.basename(input_path))[0]
    model_name = "mdx"

    target_dir = os.path.join(output_dir, model_name, track_name)
    vocals_path = os.path.join(target_dir, "vocals.mp3")
    inst_path = os.path.join(target_dir, "no_vocals.mp3")

    if os.path.exists(vocals_path) and os.path.exists(inst_path):
        return vocals_path, inst_path

    device = "cuda" if torch.cuda.is_available() else "cpu"

    cmd = [
        sys.executable,
        "-u",
        "-m",
        "demucs",
        "-n",
        model_name,
        "-d",
        device,
        "--two-stems=vocals",
        "--shifts",
        "0",
        "--segment",
        "10",
        "--mp3",
        "--mp3-bitrate=128",
        "-o",
        output_dir,
        input_path,
    ]

    env = os.environ.copy()
    env.setdefault("OMP_NUM_THREADS", "1")
    env.setdefault("MKL_NUM_THREADS", "1")
    env.setdefault("OPENBLAS_NUM_THREADS", "1")
    env.setdefault("TORCH_NUM_THREADS", "1")

    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
    )

    last_lines = []
    if process.stdout:
        for line in process.stdout:
            clean = line.strip()
            if clean:
                last_lines.append(clean)
                if len(last_lines) > 15:
                    last_lines.pop(0)
                if progress_callback:
                    pct_match = re.search(r"(\d+%)", clean)
                    if "Downloading" in clean:
                        progress_callback(f"2/3 ⬇️ AI modeli ilk kez indiriliyor... {pct_match.group(1) if pct_match else ''}")
                    elif pct_match:
                        progress_callback(f"2/3 ⚡ Vokal ayrıştırılıyor ({device.upper()}): {pct_match.group(1)}")

    process.wait()
    if process.returncode != 0:
        raise RuntimeError(f"Demucs ayrıştırma hatası: {' | '.join(last_lines[-4:])}")

    if not os.path.exists(vocals_path) or not os.path.exists(inst_path):
        raise FileNotFoundError("Ayrıştırılmış ses dosyaları oluşturulamadı.")

    return vocals_path, inst_path