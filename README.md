# TWOM Grinding Bot

Bot CV lokal untuk The World of Magic: IMO — **tanpa VLM per langkah**.
Loop: `adb screencap` → ukur bar HP/MP (numpy) → deteksi gerakan/template →
keputusan → `adb input tap/swipe`. Reaksi **~0.3–0.5 detik per siklus**.

Mengimplementasikan FLOW user:
```
screenshot
├─ tiap screenshot: cek HP (kotak biru no 9)
│   ├─ HP < potion_threshold → tap potion (no 7)
│   └─ HP < heal_threshold   → tap skill heal (no 6)
├─ ada drop? → jalan ke sana (dpad) → tap pickup (no 8)
│   → verifikasi: item masih ada → abaikan
├─ ada monster? (motion/template) → tap skill 1 (no 5), 3x jeda 2 dtk
└─ tak ada monster → dpad wander
```

## Cara pakai (di laptop, HP terkonek adb)

```bash
cd twom-bot
pip install -r requirements.txt

# 1. Kalibrasi: cek bacaan HP/MP cocok dengan layar + lihat anotasi
python bot.py --calibrate
#    -> buka calibrate.png, pastikan kotak kuning = bar HP, cyan = bar MP,
#       lingkaran magenta = tombol-tombol, salib putih = posisi player.

# 2. Dry-run 60 detik: keputusan dicetak, TIDAK ada tap
python bot.py --dry-run

# 3. Jalan beneran (Ctrl+C berhenti)
python bot.py
```

## Tuning (config.yaml)

- **HP terbaca salah** → sesuaikan `hp_bar`/`mp_bar` region atau threshold
  warna di `colors` (pakai `--calibrate` untuk verifikasi).
- **Bot menyerang padahal tak ada monster** → naikkan `motion_threshold`.
- **Bot wander padahal monster ada** → turunkan `motion_threshold`, atau
  tambahkan template monster ke `templates/` (lihat templates/README.txt).
- **Jalan ke drop terlalu jauh/dekat** → sesuaikan `walk_px_per_sec`
  dan `player_pos`.
- **Potion tak pernah kepakai** → pastikan koordinat `potion` benar
  (default dari user: no 7).

## Risiko — baca dulu

Botting melanggar ketentuan (ToS) kebanyakan MMORPG dan bisa berujung
**banned akun**. TWOM memakai anti-cheat LIAPP yang memang dirancang
anti-automation. Gunakan akun yang siap kehilangan, jangan akun utama,
dan jangan dijalankan 24 jam nonstop (pola inhuman = mudah terdeteksi).

## Arsitektur yang disarankan

Bot ini = "tangan cepat" untuk hal repetitif (grinding). Untuk keputusan
tingkat tinggi (ganti spot, atur build, jual item), biarkan Hermes/VLM
jadi supervisor yang mengecek sesekali — jangan masukkan ke loop cepat.
