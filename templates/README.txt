Taruh template gambar di folder ini untuk deteksi via template matching:

- `monster_*.png` — potongan gambar monster (crop rapat dari screenshot).
  Bot akan mencarinya di layar; ketemu = dianggap ada monster.
- `drop_*.png` — potongan gambar drop item di tanah.
  Ketemu = bot jalan ke sana lalu tap pickup (no 8); kalau setelah di-tap
  item masih terdeteksi, bot mengabaikannya (berarti tak bisa diambil).

Cara membuat template:
1. Ambil screenshot saat monster/drop terlihat:  adb exec-out screencap -p > shot.png
2. Crop rapat area monster/drop (mis. 40x40 s/d 120x120 piksel).
3. Simpan sebagai monster_1.png / drop_1.png di folder ini.

Tanpa template pun bot tetap jalan: deteksi monster memakai gerakan (motion)
di area permainan. Template membuat deteksinya lebih pasti.
