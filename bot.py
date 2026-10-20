#!/usr/bin/env python3
"""
TWOM grinding bot — fast local CV loop (no VLM per step).

Mengimplementasikan FLOW user:
  screenshot
  |- tiap screenshot: cek HP (kotak biru no 9)
  |    |- HP < potion_threshold -> tap potion (no 7)
  |    `- HP < heal_threshold   -> tap skill heal (no 6)
  |- ada drop item? (template) -> jalan ke sana (dpad) -> tap pickup (no 8)
  |    `- verifikasi: kalau item masih ada -> abaikan (tak bisa diambil)
  |- ada monster? (motion/template) -> tap skill 1 (no 5) beberapa kali, jeda 2 dtk
  `- tak ada monster -> dpad wander

Reaksi ~0.3-0.5 dtk/siklus (vs VLM yang butuh hitungan detik).
Hermes/VLM tetap jadi supervisor untuk keputusan tingkat tinggi.

Usage:
  pip install -r requirements.txt
  python bot.py --calibrate   # cek bacaan HP/MP + simpan gambar anotasi
  python bot.py --dry-run     # jalan 60 detik, cetak keputusan, TANPA tap
  python bot.py               # jalan beneran (Ctrl+C untuk berhenti)
"""

import argparse
import io
import os
import subprocess
import sys
import time
from datetime import datetime

import numpy as np
from PIL import Image, ImageDraw
import yaml

try:
    import cv2
    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DRY_RUN_SECS = 60


# ---------------------------------------------------------------- config ---

def load_config(path=None):
    path = path or os.path.join(BASE_DIR, "config.yaml")
    with open(path) as f:
        cfg = yaml.safe_load(f) or {}
    cfg.setdefault("adb_serial", "")
    return cfg


# ------------------------------------------------------------------ adb ---

def adb(cfg, *args, raw=False):
    adb_bin = "/home/badru/hermes/scrcpy-linux-x86_64-v5.0/adb"
    cmd = [adb_bin]
    if cfg.get("adb_serial"):
        cmd += ["-s", cfg["adb_serial"]]
    cmd += list(args)
    p = subprocess.run(cmd, capture_output=True, timeout=30)
    if p.returncode != 0:
        raise RuntimeError(
            "adb gagal: %s\n%s" % (" ".join(cmd), p.stderr.decode(errors="replace")))
    return p.stdout if raw else p.stdout.decode(errors="replace")


def screenshot_rgb(cfg):
    data = adb(cfg, "exec-out", "screencap", "-p", raw=True)
    return np.array(Image.open(io.BytesIO(data)).convert("RGB"))


def tap(cfg, x, y, dry=False):
    if dry:
        print(f"    [dry] tap {int(x)} {int(y)}")
        return
    adb(cfg, "shell", "input", "tap", str(int(x)), str(int(y)))


def hold(cfg, x, y, ms, dry=False):
    if dry:
        print(f"    [dry] hold {int(x)} {int(y)} {int(ms)}ms")
        return
    adb(cfg, "shell", "input", "swipe",
        str(int(x)), str(int(y)), str(int(x)), str(int(y)), str(int(ms)))


# ------------------------------------------------------- visi: bar HP/MP ---

def bar_fill(img, region, colors):
    """Persen isi bar horizontal: median tepi-kanan piksel 'isi' per baris.

    Tahan terhadap teks putih di atas bar (teks tak menambah piksel merah/biru).
    """
    x0, y0, x1, y1 = (region[k] for k in ("x0", "y0", "x1", "y1"))
    mode = region.get("mode", "red")
    x0, x1 = x0 + 3, x1 - 3   # inset: hindari bingkai bar
    y0, y1 = y0 + 3, y1 - 3
    if x1 <= x0 or y1 <= y0:
        return 0.0
    crop = img[y0:y1, x0:x1].astype(int)
    R, G, B = crop[:, :, 0], crop[:, :, 1], crop[:, :, 2]
    if mode == "red":
        c = colors["red"]
        mask = (R >= c["r_min"]) & (G <= c["g_max"]) & (B <= c["b_max"])
    else:
        c = colors["blue"]
        mask = (B >= c["b_min"]) & (R <= c["r_max"]) & (G <= c["g_max"])
    rights = [xs.max() for row in mask if len(xs := np.where(row)[0])]
    if not rights:
        return 0.0
    return max(0.0, min(100.0, float(np.median(rights)) / (x1 - x0) * 100.0))


# ------------------------------------------------- visi: motion & template ---

def to_small_gray(img, scale=0.25):
    h, w = img.shape[:2]
    small = np.array(Image.fromarray(img).resize(
        (int(w * scale), int(h * scale)), Image.BILINEAR))
    return (0.299 * small[:, :, 0] + 0.587 * small[:, :, 1]
            + 0.114 * small[:, :, 2]).astype(np.uint8)


def motion_level(prev_g, curr_g, area):
    """Jumlah piksel bergerak di play_area. Butuh 2 frame berurutan."""
    if prev_g is None or curr_g is None:
        return 0
    x0, y0, x1, y1 = area
    diff = np.abs(prev_g.astype(np.int16) - curr_g.astype(np.int16))
    mask = np.zeros(diff.shape, dtype=bool)
    mask[y0:y1, x0:x1] = True
    return int(np.sum((diff > 30) & mask))


def load_templates(cfg):
    """Template monster/drop dari templates/*.png. Butuh opencv."""
    out = []
    if not HAS_CV2:
        return out
    tdir = os.path.join(BASE_DIR, cfg.get("templates_dir", "templates"))
    if not os.path.isdir(tdir):
        return out
    for f in sorted(os.listdir(tdir)):
        if not f.lower().endswith((".png", ".jpg", ".jpeg")):
            continue
        kind = "drop" if f.lower().startswith("drop_") else "monster"
        t = cv2.imread(os.path.join(tdir, f), cv2.IMREAD_COLOR)
        if t is not None:
            out.append({"kind": kind, "name": f, "img": t})
    return out


def match_templates(img_rgb, templates, threshold=0.72):
    """Return {'monster': [(x,y)...], 'drop': [(x,y)...]} dalam piksel layar."""
    hits = {"monster": [], "drop": []}
    if not HAS_CV2 or not templates:
        return hits
    gray = cv2.cvtColor(cv2.cvtColor(img_rgb, cv2.COLOR_RGB2BGR), cv2.COLOR_BGR2GRAY)
    for t in templates:
        tg = cv2.cvtColor(t["img"], cv2.COLOR_BGR2GRAY)
        if tg.shape[0] >= gray.shape[0] or tg.shape[1] >= gray.shape[1]:
            continue
        res = cv2.matchTemplate(gray, tg, cv2.TM_CCOEFF_NORMED)
        ys, xs = np.where(res >= threshold)
        for x, y in zip(xs, ys):
            cx = int(x + tg.shape[1] / 2)
            cy = int(y + tg.shape[0] / 2)
            # saring duplikat berdekatan
            lst = hits[t["kind"]]
            if all(abs(cx - ex) > 20 or abs(cy - ey) > 20 for ex, ey in lst):
                lst.append((cx, cy))
    return hits


# ----------------------------------------------------------------- aksi ---

def walk_toward(cfg, dry, tx, ty):
    """Jalan ke titik (tx,ty) via dpad: arah dominan, durasi proporsional jarak."""
    px, py = cfg["player_pos"]
    dx, dy = tx - px, ty - py
    if abs(dx) < 40 and abs(dy) < 40:
        return "dekat"
    if abs(dx) >= abs(dy):
        d, dist = ("right" if dx > 0 else "left"), abs(dx)
    else:
        d, dist = ("down" if dy > 0 else "up"), abs(dy)
    secs = max(0.4, min(3.0, dist / cfg["walk_px_per_sec"]))
    x, y = cfg["dpad"][d]
    hold(cfg, x, y, int(secs * 1000), dry=dry)
    return f"{d} {secs:.1f}s"


def attack_burst(cfg, dry, st):
    """Tap skill 1 (no 5) beberapa kali, jeda 2 detik, cek HP tiap jeda."""
    n = cfg["attack_taps"]
    gap = cfg["attack_tap_gap"]
    sx, sy = cfg["skill_attack"]
    for i in range(n):
        tap(cfg, sx, sy, dry=dry)
        time.sleep(gap)
        img = screenshot_rgb(cfg)
        hp = bar_fill(img, cfg["hp_bar"], cfg["colors"])
        if hp < cfg["potion_threshold"] and st["now"]() - st["last_potion"] > cfg["potion_cooldown"]:
            px, py = cfg["potion"]
            tap(cfg, px, py, dry=dry)
            st["last_potion"] = st["now"]()
            return f"burst {i + 1}/{n} + POTION darurat (hp {hp:.0f}%)"
    return f"burst x{n}"


# ----------------------------------------------------------------- loop ---

def main_loop(cfg, dry=False):
    t_end = time.time() + (DRY_RUN_SECS if dry else cfg["max_runtime_min"] * 60)
    st = {"now": time.time, "last_potion": 0, "last_heal": 0}
    last_wander, last_log = 0, 0
    wander_idx, it = 0, 0
    prev_g = None
    scale = 0.25
    pa = cfg["play_area"]
    area_s = (int(pa["x0"] * scale), int(pa["y0"] * scale),
              int(pa["x1"] * scale), int(pa["y1"] * scale))
    templates = load_templates(cfg)
    if templates:
        print(f"template dimuat: {[t['name'] for t in templates]}")
    else:
        print("tidak ada template -> deteksi monster pakai motion, drop dilewati.")
    if not cfg.get("potion"):
        print("PERINGATAN: potion belum dikonfigurasi (null) -> bot tak bisa heal via potion.")
    order = cfg["wander_order"]

    def say(s):
        print(f"[{datetime.now():%H:%M:%S}] {s}", flush=True)

    try:
        while time.time() < t_end:
            t0 = time.time()
            try:
                img = screenshot_rgb(cfg)
            except Exception as e:
                say(f"screenshot gagal: {e} — coba lagi 2 dtk")
                time.sleep(2)
                continue
            hp = bar_fill(img, cfg["hp_bar"], cfg["colors"])
            mp = bar_fill(img, cfg["mp_bar"], cfg["colors"])
            now = time.time()
            action = "-"

            # 1) cek HP — setiap screenshot (kotak biru no 9)
            if hp < cfg["potion_threshold"] and now - st["last_potion"] > cfg["potion_cooldown"]:
                if cfg.get("potion"):
                    tap(cfg, *cfg["potion"], dry=dry)
                    st["last_potion"] = now
                    action = f"POTION (hp {hp:.0f}%)"
                else:
                    action = f"hp KRITIS {hp:.0f}% tapi potion belum dikonfigurasi!"
            elif hp < cfg["heal_threshold"] and now - st["last_heal"] > cfg["heal_cooldown"]:
                tap(cfg, *cfg["skill_heal"], dry=dry)
                st["last_heal"] = now
                action = f"HEAL skill (hp {hp:.0f}%)"
            else:
                # 2) drop item? (template; opsional)
                hits = match_templates(img, templates)
                if hits["drop"]:
                    dx, dy = hits["drop"][0]
                    w = walk_toward(cfg, dry, dx, dy)
                    tap(cfg, *cfg["pickup"], dry=dry)
                    img2 = screenshot_rgb(cfg)
                    again = match_templates(img2, templates)["drop"]
                    action = (f"PICKUP @({dx},{dy}) via {w} — "
                              + ("item masih ada -> abaikan" if again else "diambil?"))
                elif hits["monster"]:
                    # 3) ada monster via template matching -> dekati, tap monster, lalu serang
                    mx, my = hits["monster"][0]
                    w = walk_toward(cfg, dry, mx, my)
                    tap(cfg, mx, my, dry=dry)
                    time.sleep(0.3)
                    action = f"MONSTER @({mx},{my}) via {w} -> " + attack_burst(cfg, dry, st)
                else:
                    # 4) ada monster via motion / dpad wander
                    curr_g = to_small_gray(img)
                    m = (motion_level(prev_g, curr_g, area_s)
                         if now - last_wander > cfg["settle_time"] else 0)
                    prev_g = curr_g
                    if m > cfg["motion_threshold"]:
                        action = "MONSTER (motion)? " + attack_burst(cfg, dry, st)
                    else:
                        # 5) tak ada monster -> dpad wander
                        d = order[wander_idx % len(order)]
                        wander_idx += 1
                        x, y = cfg["dpad"][d]
                        hold(cfg, x, y, int(cfg["wander_duration"] * 1000), dry=dry)
                        last_wander = time.time()
                        action = f"WANDER {d} (motion {m})"
            it += 1
            if action != "-" or now - last_log >= cfg["log_interval"]:
                dt = (time.time() - t0) * 1000
                say(f"hp={hp:5.1f}% mp={mp:5.1f}% | {action} | {dt:.0f}ms")
                last_log = now
            time.sleep(0.15)
    except KeyboardInterrupt:
        say("Dihentikan (Ctrl+C).")
    say(f"Selesai. {it} iterasi.")


# ------------------------------------------------------------- calibrate ---

def cmd_calibrate(cfg):
    img = screenshot_rgb(cfg)
    hp = bar_fill(img, cfg["hp_bar"], cfg["colors"])
    mp = bar_fill(img, cfg["mp_bar"], cfg["colors"])
    print(f"HP terukur: {hp:.1f}%   MP terukur: {mp:.1f}%")
    print("Bandingkan dengan angka di layar. Jika jauh meleset, sesuaikan")
    print("region/threshold warna di config.yaml lalu ulangi.")
    pil = Image.fromarray(img)
    d = ImageDraw.Draw(pil)
    for name, color in (("hp_bar", "yellow"), ("mp_bar", "cyan")):
        r = cfg[name]
        d.rectangle([r["x0"], r["y0"], r["x1"], r["y1"]], outline=color, width=2)
    pa = cfg["play_area"]
    d.rectangle([pa["x0"], pa["y0"], pa["x1"], pa["y1"]], outline="lime", width=2)
    for label, (x, y) in {
        "dU": cfg["dpad"]["up"], "dD": cfg["dpad"]["down"],
        "dL": cfg["dpad"]["left"], "dR": cfg["dpad"]["right"],
        "atk": cfg["skill_attack"], "heal": cfg["skill_heal"],
        "pot": cfg["potion"] or (0, 0), "pick": cfg["pickup"],
    }.items():
        d.ellipse([x - 12, y - 12, x + 12, y + 12], outline="magenta", width=2)
        d.text((x + 14, y - 8), label, fill="magenta")
    px, py = cfg["player_pos"]
    d.line([px - 15, py, px + 15, py], fill="white", width=2)
    d.line([px, py - 15, px, py + 15], fill="white", width=2)
    out = os.path.join(BASE_DIR, "calibrate.png")
    pil.save(out)
    print("anotasi tersimpan:", out)


# ----------------------------------------------------------------- main ---

def main():
    ap = argparse.ArgumentParser(description="TWOM grinding bot (CV loop)")
    ap.add_argument("--calibrate", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--config", default=None)
    args = ap.parse_args()
    cfg = load_config(args.config)
    if args.calibrate:
        return cmd_calibrate(cfg)
    if args.dry_run:
        print(f"DRY-RUN {DRY_RUN_SECS} detik: keputusan dicetak, TIDAK ada tap.")
    return main_loop(cfg, dry=args.dry_run)


if __name__ == "__main__":
    main()
