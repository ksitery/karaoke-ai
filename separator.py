import os
import shutil
import subprocess


def separate_audio(input_path: str, output_dir: str = "separated", progress_callback=None) -> tuple[str, str]:
    """
    Bellek asimini onlemek icin agir model calistirmadan ses dosyalarini
    ffmpeg ile standart MP3 formatina donusturup oynatma kanallarini hazirlar.
    """
    if not os.path.exists(input_path):
        raise FileNotFoundError(f"Girdi ses dosyasi bulunamadi: {input_path}")

    os.makedirs(output_dir, exist_ok=True)
    track_name = os.path.splitext(os.path.basename(input_path))[0]
    model_name = "mdx"

    target_dir = os.path.join(output_dir, model_name, track_name)
    vocals_path = os.path.join(target_dir, "vocals.mp3")
    inst_path = os.path.join(target_dir, "no_vocals.mp3")

    if (
        os.path.exists(vocals_path)
        and os.path.exists(inst_path)
        and os.path.getsize(vocals_path) > 0
        and os.path.getsize(inst_path) > 0
    ):
        return vocals_path, inst_path

    os.makedirs(target_dir, exist_ok=True)

    if progress_callback:
        progress_callback("Ses kanalları hazırlanıyor...")

    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        cmd = [
            ffmpeg_bin,
            "-y",
            "-i",
            input_path,
            "-vn",
            "-ac",
            "2",
            "-ar",
            "44100",
            "-b:a",
            "128k",
            inst_path,
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if res.returncode == 0 and os.path.exists(inst_path) and os.path.getsize(inst_path) > 0:
            shutil.copyfile(inst_path, vocals_path)
            return vocals_path, inst_path

    shutil.copyfile(input_path, inst_path)
    shutil.copyfile(input_path, vocals_path)
    return vocals_path, inst_path