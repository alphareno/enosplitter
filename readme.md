
## Arsitektur & tech stack

Aku pilih **Python murni (tanpa `pip install`) yang membungkus FFmpeg CLI**.

- FFmpeg sudah mengurus decode, resize, dan encode WebP/JPG, jadi tidak perlu OpenCV atau Pillow (lebih berat dan lebih lambat).
- Python hanya mengurus logika di sekitarnya: probe video, hitung FPS, validasi, progress bar, dan menulis `manifest.json`.

Alurnya: `ffprobe` (durasi dan fps asli) → hitung rencana → bangun filter FFmpeg → render → verifikasi hasil → tulis manifest.

## Setup

Dependensinya hanya FFmpeg (sudah termasuk `ffprobe`) dan Python 3.8+.

```bash
# Windows (PowerShell)
winget install Gyan.FFmpeg
# macOS
brew install ffmpeg
# Ubuntu/Debian
sudo apt install ffmpeg

# cek
ffmpeg -version && python --version
```

Di Windows, buka terminal baru setelah install supaya PATH terbaca. Lalu simpan `video2frames.py` di folder mana saja.

## Cara pakai

```bash
# Mode normal (200 frame, WebP q80)
python video2frames.py intro.mp4

# Ultra-smooth + resize lebar 1280
python video2frames.py intro.mp4 -m ultra -w 1280

# Target bebas, JPG, kualitas 75
python video2frames.py intro.mp4 -n 360 -f jpg -q 75

# Cek rencana dulu tanpa render
python video2frames.py intro.mp4 -m smooth --dry-run
```

Preset: `normal`=200, `smooth`=500, `ultra`=1000, `max`=2000. Output default masuk ke `./frames/<nama-video>/` dengan nama `frame_0001.webp`, `frame_0002.webp`, dan seterusnya, ditambah `manifest.json` berisi jumlah frame, digit, dan resolusi yang bisa dibaca JS. Jumlah digit otomatis menyesuaikan, minimal 4.

Opsi lain: `--start` / `--end` untuk trim, `-H` untuk batas tinggi, `--prefix`, `--digits`, dan `--overwrite` (wajib kalau folder output sudah berisi frame lama).

## Logika kalkulasi framerate

1. `ffprobe` membaca durasi dan fps asli, misalnya 10 detik @ 30 fps = 300 frame asli.
2. Frame pertama dan terakhir harus ikut terambil, jadi rentang sampling dihitung dari waktu frame terakhir, bukan durasi mentah: `span = durasi − 1/fps_asli`.
3. FPS sampling efektif: `fps = (target − 1) / span`. Contoh: target 200 dari video 10 detik → `199 / 9.967 ≈ 19.97 fps`.
4. Filter `fps=19.97` memilih frame terdekat di titik waktu yang merata, lalu `-frames:v 200` memastikan jumlahnya tidak melebihi target.

Waktu pengujian, filter `fps` bawaan FFmpeg sering kehilangan 1 frame di ujung (target 50 jadi 49). Jadi script menambah "penyangga" `tpad` (klon frame terakhir) supaya hasilnya tepat sesuai target.

Resize memakai `scale='min(W,iw)'`, jadi video tidak pernah di-upscale. Urutan filternya `fps` dulu baru `scale`, supaya frame yang dibuang tidak ikut di-resize dan prosesnya jauh lebih cepat.

## Catatan soal 1000–2000 frame

Video 8–10 detik @ 30 fps hanya punya sekitar 240–300 frame asli, dan @ 60 fps sekitar 480–600. Meminta 1000 frame dari sumber seperti itu cuma menghasilkan frame duplikat: ukuran membengkak, kehalusan tidak bertambah. Karena itu script otomatis menurunkan target ke jumlah frame asli dan memberi peringatan. Ada dua jalan kalau tetap mau lebih:

- **`--interpolate`** membuat frame sintetis lewat `minterpolate`. Tes 700 frame dari video 60 fps berhasil, tapi prosesnya lambat dan bisa menimbulkan artefak pada gerakan cepat. Untuk hasil terbaik, ekspor ulang video sumber di 60 fps, atau pakai interpolator AI seperti RIFE.
- **`--allow-duplicates`** memenuhi target dengan frame duplikat. Biasanya tidak disarankan.

Soal berat aset: di tesku, 200 frame WebP 1080p q80 totalnya sekitar 10 MB (±52 KB/frame), dan 1000 frame di resolusi yang sama bisa 50 MB lebih. Untuk web, `-w 1280` dengan `-q 75` biasanya titik tengah yang bagus. Kehalusan scrub juga bisa dibantu di sisi JS dengan lerp/easing pada indeks frame, jadi 200–300 frame sering sudah terasa mulus.
