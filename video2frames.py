#!/usr/bin/env python3
"""
video2frames.py - Video -> image sequence untuk web scroll animation (canvas scrub).

Python murni (tanpa pip install) yang membungkus FFmpeg CLI.
Dependensi satu-satunya: ffmpeg + ffprobe ada di PATH.

Mode interaktif (tanpa argumen): script menanyakan video & nama folder output.
Hasil disimpan di folder tempat script ini berada (sejajar dengan file lain).
  python video2frames.py

Contoh via argumen:
  python video2frames.py intro.mp4                       # mode normal (200 frame)
  python video2frames.py intro.mp4 -m ultra -w 1280      # 1000 frame, lebar 1280
  python video2frames.py intro.mp4 -n 360 -q 75 -f jpg   # 360 frame, JPG quality 75
  python video2frames.py intro.mp4 --fps 30              # sampling tetap 30 fps
  python video2frames.py intro.mp4 -m smooth --dry-run   # cek rencana tanpa render
"""

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

PRESETS = {"normal": 200, "smooth": 500, "ultra": 1000, "max": 2000}


# --------------------------------------------------------------------------- #
# Util
# --------------------------------------------------------------------------- #
def die(msg: str, code: int = 1):
    print(f"\n[ERROR] {msg}", file=sys.stderr)
    sys.exit(code)


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024


def ensure_ffmpeg_path():
    """Otomatis deteksi instalasi FFmpeg (WinGet, Scoop, Chocolatey) di Windows jika belum ada di PATH sesi saat ini."""
    if sys.platform != "win32":
        return
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        return

    candidates = []
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    user_profile = os.environ.get("USERPROFILE", "")

    if local_app_data:
        candidates.append(Path(local_app_data) / "Microsoft" / "WinGet" / "Links")
        pkg_dir = Path(local_app_data) / "Microsoft" / "WinGet" / "Packages"
        if pkg_dir.is_dir():
            candidates.extend(pkg_dir.glob("*FFmpeg*/**/bin"))

    if user_profile:
        candidates.append(Path(user_profile) / "scoop" / "shims")

    candidates.append(Path("C:/ProgramData/chocolatey/bin"))

    found = [
        str(p) for p in candidates
        if p.is_dir() and ((p / "ffmpeg.exe").is_file() or (p / "ffmpeg").is_file())
    ]
    if found:
        os.environ["PATH"] = os.pathsep.join(found) + os.pathsep + os.environ.get("PATH", "")


def check_binaries(fmt: str):
    ensure_ffmpeg_path()
    for b in ("ffmpeg", "ffprobe"):
        if shutil.which(b) is None:
            die(
                f"'{b}' tidak ditemukan di PATH.\n"
                "  macOS : brew install ffmpeg\n"
                "  Ubuntu: sudo apt install ffmpeg\n"
                "  Windows: winget install Gyan.FFmpeg  (lalu buka terminal baru)"
            )
    if fmt == "webp":
        enc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True
        ).stdout
        if "libwebp" not in enc:
            die("Build FFmpeg kamu tidak punya encoder libwebp. Install build lengkap, atau pakai: --format jpg")


# --------------------------------------------------------------------------- #
# Mode interaktif
# --------------------------------------------------------------------------- #
def clean_path(raw: str) -> str:
    """Bersihkan hasil drag & drop / paste path (tanda kutip, spasi ter-escape)."""
    raw = raw.strip().strip('"').strip("'")
    if sys.platform != "win32":
        raw = raw.replace("\\ ", " ")
    return raw


def ask_video() -> Path:
    # 1) coba dialog pilih file (seperti 'upload'); 2) fallback: ketik / drag & drop path
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        chosen = filedialog.askopenfilename(
            title="Pilih video",
            filetypes=[("Video", "*.mp4 *.mov *.webm *.mkv *.avi *.m4v"), ("Semua file", "*.*")],
        )
        root.destroy()
        if chosen:
            return Path(chosen)
    except Exception:
        pass
    while True:
        raw = clean_path(input("Path video (tip: drag & drop file ke terminal): "))
        if raw and Path(raw).is_file():
            return Path(raw)
        print("  File tidak ditemukan, coba lagi.")


def ask_folder_name(default: str) -> str:
    raw = input(f"Nama folder output [{default}]: ").strip() or default
    return re.sub(r'[<>:"/\\|?*]', "_", raw)


def ask_yes_no(question: str) -> bool:
    return input(f"{question} [y/N]: ").strip().lower() in ("y", "ya", "yes")


# --------------------------------------------------------------------------- #
# Probe
# --------------------------------------------------------------------------- #
def parse_rate(s: str):
    try:
        f = Fraction(s)
        return float(f) if f > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def probe(path: Path) -> dict:
    r = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries",
            "stream=width,height,avg_frame_rate,r_frame_rate,duration:stream_side_data=rotation:format=duration",
            "-of", "json", str(path),
        ],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        die(f"ffprobe gagal membaca file:\n{r.stderr}")
    data = json.loads(r.stdout)
    if not data.get("streams"):
        die("Tidak ada video stream di file ini.")
    s = data["streams"][0]

    fps = parse_rate(s.get("avg_frame_rate", "")) or parse_rate(s.get("r_frame_rate", ""))
    if not fps:
        die("Gagal membaca frame rate asli video.")

    dur = None
    for v in (s.get("duration"), data.get("format", {}).get("duration")):
        try:
            dur = float(v)
            break
        except (TypeError, ValueError):
            continue
    if not dur:
        die("Gagal membaca durasi video.")

    w, h = s.get("width"), s.get("height")
    for sd in s.get("side_data_list", []):  # video HP yang diputar via metadata rotasi
        if "rotation" in sd and abs(int(sd["rotation"])) in (90, 270):
            w, h = h, w
    return {"fps": fps, "duration": dur, "width": w, "height": h}


# --------------------------------------------------------------------------- #
# Kalkulasi rencana (inti logika framerate)
# --------------------------------------------------------------------------- #
def make_plan(info: dict, args) -> dict:
    start = max(args.start, 0.0)
    end = min(args.end, info["duration"]) if args.end else info["duration"]
    clip = end - start
    if clip <= 0:
        die("Rentang --start/--end tidak valid (durasi klip <= 0).")

    native_fps = info["fps"]
    frame_dur = 1.0 / native_fps
    available = max(int(round(clip * native_fps)), 1)  # frame asli yang tersedia di klip
    # waktu frame terakhir (bukan 'durasi'): agar frame awal DAN akhir ikut terambil
    span = max(clip - frame_dur, frame_dur)

    notes = []
    if args.fps:
        target = max(int(round(clip * args.fps)), 1)
        fps_eff = args.fps
    else:
        target = args.frames or PRESETS[args.mode or "normal"]
        if target > available and not (args.interpolate or args.allow_duplicates):
            notes.append(
                f"Target {target} frame > frame asli video ({available} frame @ {native_fps:.2f} fps). "
                f"Target diturunkan ke {available} supaya tidak ada frame duplikat.\n"
                "  Opsi: --interpolate (frame sintetis, lambat & bisa artefak) atau --allow-duplicates."
            )
            target = available
        fps_eff = (target - 1) / span if target > 1 else 1.0

    return {
        "start": start, "clip": clip, "native_fps": native_fps,
        "available": available, "target": target, "fps": fps_eff,
        "oversampled": target > available, "notes": notes,
    }


# --------------------------------------------------------------------------- #
# Filter & encoder
# --------------------------------------------------------------------------- #
def scale_filter(w, h):
    if w and h:
        return f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos"
    if w:  # jangan upscale
        return f"scale='min({w},iw)':-2:flags=lanczos"
    if h:
        return f"scale=-2:'min({h},ih)':flags=lanczos"
    return None


def build_vf(plan: dict, args) -> str:
    # tpad: klon frame terakhir sebagai "penyangga". Tanpa ini filter fps kadang kehilangan
    # 1 frame di ujung (ia perlu 'melihat' sampai setengah interval setelah frame terakhir).
    # Kelebihan frame dipotong oleh -frames:v, jadi hasil akhir tepat sesuai target.
    pad = 1.0 / plan["fps"] + 0.1
    fps_f = f"tpad=stop_mode=clone:stop_duration={pad:.4f},fps={plan['fps']:.6f}"
    sc = scale_filter(args.width, args.height)
    chain = []
    if args.interpolate and plan["oversampled"]:
        # scale dulu (lebih cepat), interpolasi, lalu rapikan jumlah frame dengan fps
        if sc:
            chain.append(sc)
        chain.append(f"minterpolate=fps={plan['fps']:.3f}:mi_mode=mci:mc_mode=aobmc:vsbmc=1")
        chain.append(fps_f)
    else:
        # fps dulu: membuang frame sebelum di-scale = jauh lebih cepat
        chain.append(fps_f)
        if sc:
            chain.append(sc)
    return ",".join(chain)


def encoder_args(args) -> list:
    q = min(max(args.quality, 1), 100)
    if args.format == "webp":
        return ["-c:v", "libwebp", "-lossless", "0", "-quality", str(q), "-compression_level", "6"]
    qv = min(max(int(round(31 - (q / 100) * 29)), 2), 31)  # 100 -> 2 (terbaik), 1 -> 31
    return ["-c:v", "mjpeg", "-q:v", str(qv), "-pix_fmt", "yuvj420p"]


# --------------------------------------------------------------------------- #
# Eksekusi
# --------------------------------------------------------------------------- #
def run_ffmpeg(cmd: list, total: int):
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1
    )
    errors = []
    for line in proc.stdout:
        line = line.strip()
        if line.startswith("frame="):
            try:
                n = int(line.split("=", 1)[1])
            except ValueError:
                continue
            pct = min(n / total, 1.0)
            bar = "#" * int(pct * 30)
            print(f"\r  [{bar:<30}] {n}/{total} ({pct*100:3.0f}%)", end="", flush=True)
        elif line and not re.match(r"^[a-z_0-9]+=", line):
            errors.append(line)
    proc.wait()
    print()
    if proc.returncode != 0:
        die("FFmpeg gagal:\n  " + "\n  ".join(errors[-10:]))


def main():
    p = argparse.ArgumentParser(
        description="Video -> image sequence (WebP/JPG) untuk web scroll animation.",
    )
    p.add_argument("input", nargs="?", help="path video; kosongkan untuk mode interaktif")
    p.add_argument("-o", "--output", help="folder output (default: <folder script>/<nama-video>)")

    g = p.add_argument_group("jumlah frame (pilih salah satu)")
    gx = g.add_mutually_exclusive_group()
    gx.add_argument("-m", "--mode", choices=PRESETS.keys(),
                    help="preset: " + ", ".join(f"{k}={v}" for k, v in PRESETS.items()) + " (default: normal)")
    gx.add_argument("-n", "--frames", type=int, help="target total frame (angka bebas)")
    gx.add_argument("--fps", type=float, help="sampling fps tetap (jumlah frame mengikuti durasi)")

    o = p.add_argument_group("output")
    o.add_argument("-f", "--format", choices=["webp", "jpg"], default="webp", help="format gambar (default: webp)")
    o.add_argument("-q", "--quality", type=int, default=80, help="kualitas 1-100 (default: 80)")
    o.add_argument("-w", "--width", type=int, help="lebar maks (tinggi otomatis, tidak upscale)")
    o.add_argument("-H", "--height", type=int, help="tinggi maks (lebar otomatis, tidak upscale)")
    o.add_argument("--prefix", default="frame", help="awalan nama file (default: frame)")
    o.add_argument("--digits", type=int, help="jumlah digit leading zero (default: otomatis, min 4)")

    t = p.add_argument_group("trim & lanjutan")
    t.add_argument("--start", type=float, default=0.0, help="mulai dari detik ke-")
    t.add_argument("--end", type=float, help="berhenti di detik ke-")
    t.add_argument("--interpolate", action="store_true",
                   help="jika target > frame asli, buat frame sintetis (minterpolate)")
    t.add_argument("--allow-duplicates", action="store_true",
                   help="jika target > frame asli, tetap penuhi dengan frame duplikat")
    t.add_argument("--overwrite", action="store_true", help="hapus frame lama di folder output")
    t.add_argument("--dry-run", action="store_true", help="tampilkan rencana saja, tanpa render")
    args = p.parse_args()

    if args.frames is not None and args.frames < 1:
        die("--frames harus >= 1")

    check_binaries(args.format)  # cek dulu, sebelum user repot mengetik input
    interactive = args.input is None
    script_dir = Path(__file__).resolve().parent  # hasil disimpan sejajar dengan script ini

    if interactive:
        print("\n=== video2frames: video -> image sequence ===\n")
        src = ask_video()
        print(f"Video: {src}")
    else:
        src = Path(clean_path(args.input))
        if not src.is_file():
            die(f"File tidak ditemukan: {src}")

    if args.output:
        out_dir = Path(args.output)
    elif interactive:
        out_dir = script_dir / ask_folder_name(src.stem)
    else:
        out_dir = script_dir / src.stem

    info = probe(src)
    plan = make_plan(info, args)
    digits = args.digits or max(4, len(str(plan["target"])))
    ext = args.format

    print(f"\nSumber : {src.name}  {info['width']}x{info['height']}  "
          f"{info['duration']:.2f}s @ {info['fps']:.2f} fps")
    print(f"Klip   : {plan['start']:.2f}s -> {plan['start'] + plan['clip']:.2f}s "
          f"({plan['clip']:.2f}s, ~{plan['available']} frame asli)")
    print(f"Target : {plan['target']} frame   | fps sampling efektif: {plan['fps']:.4f}")
    print(f"Output : {out_dir}/{args.prefix}_{'0' * (digits - 1)}1.{ext}  "
          f"(q={args.quality}"
          f"{', w<=' + str(args.width) if args.width else ''}"
          f"{', h<=' + str(args.height) if args.height else ''})")
    for n in plan["notes"]:
        print(f"[PERINGATAN] {n}")
    if plan["oversampled"] and not args.interpolate:
        print("[PERINGATAN] Ada frame duplikat: ukuran total membengkak tanpa menambah kehalusan.")

    if args.dry_run:
        print("\n(dry-run) tidak ada file yang dibuat.")
        return

    # siapkan folder output
    out_dir.mkdir(parents=True, exist_ok=True)
    old = list(out_dir.glob(f"{args.prefix}_*.webp")) + list(out_dir.glob(f"{args.prefix}_*.jpg"))
    if old:
        if not args.overwrite:
            if interactive and ask_yes_no(f"Folder '{out_dir.name}' sudah berisi {len(old)} frame. Timpa?"):
                pass
            else:
                die(f"Folder {out_dir} sudah berisi {len(old)} frame. Pakai --overwrite atau ganti nama folder.")
        for f in old:
            f.unlink()

    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-y"]
    if plan["start"] > 0:
        cmd += ["-ss", f"{plan['start']:.6f}"]
    cmd += ["-t", f"{plan['clip']:.6f}", "-i", str(src), "-an", "-sn",
            "-vf", build_vf(plan, args), "-frames:v", str(plan["target"])]
    cmd += encoder_args(args)
    cmd += ["-start_number", "1", str(out_dir / f"{args.prefix}_%0{digits}d.{ext}")]

    print("\nMemproses...")
    run_ffmpeg(cmd, plan["target"])

    files = sorted(out_dir.glob(f"{args.prefix}_*.{ext}"))
    if not files:
        die("Tidak ada frame yang dihasilkan.")
    total_bytes = sum(f.stat().st_size for f in files)

    # ukuran output sebenarnya (setelah scale/rotate) dibaca dari frame pertama
    pr = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height", "-of", "csv=p=0:s=x", str(files[0])],
        capture_output=True, text=True,
    )
    try:
        ow, oh = (int(x) for x in pr.stdout.strip().split("x"))
    except ValueError:
        ow, oh = info["width"], info["height"]

    manifest = {
        "prefix": args.prefix, "extension": ext, "digits": digits, "startIndex": 1,
        "count": len(files), "width": ow, "height": oh,
        "samplingFps": round(plan["fps"], 4), "sourceDuration": round(plan["clip"], 3),
        "totalBytes": total_bytes,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))

    print(f"\nSelesai: {len(files)} frame ({ow}x{oh}) -> {out_dir}")
    if len(files) != plan["target"]:
        print(f"  [PERINGATAN] target {plan['target']}, hasil {len(files)} frame (selisih pembulatan timestamp).")
    print(f"  Total {human_size(total_bytes)} | rata-rata {human_size(total_bytes / len(files))}/frame")
    print(f"  manifest.json ditulis di folder output (untuk dibaca JS frontend)")
    if total_bytes > 25 * 1024 * 1024:
        print("  [SARAN] Total > 25 MB. Pertimbangkan --width lebih kecil, quality 70-75, atau frame lebih sedikit.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        die("Dibatalkan oleh pengguna.", 130)
