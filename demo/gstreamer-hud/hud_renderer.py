"""Pure Pillow + NumPy Pandora Light live HUD renderer for GStreamer qtivcomposer (NV12 pads)."""
import math
import os
import platform
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

MODEL_TITLE = "Qwen3-VL-4B"

BG = (244, 244, 249)
CARD = (255, 255, 255)
LINE = (230, 230, 237)
INK = (35, 36, 59)
MUTED = (115, 116, 137)
ACCENT = (94, 80, 216)
ACCENT_SOFT = (239, 237, 249)
TEAL = (46, 158, 143)
OK = (47, 133, 90)
OK_SOFT = (232, 245, 238)
WARN = (183, 121, 31)
WARN_SOFT = (254, 243, 219)

SIDE_W, SIDE_H = 284, 926
BOT_W, BOT_H = 1920, 154

TEXTS = {
    "en": {
        "pill": "Smart NVR · {n}-Ch Staggered",
        "kv": [
            ("Window", "{win:g} s · {fps:g} fps ({mf} f)"),
            ("Scheduler", "{n}-Ch TDMA Stagger"),
            ("Completed", "{comp} segs · {drop} drop"),
            ("TTFT Basis", "{win:g}s frame -> 1st tok"),
        ],
        "ch_header": "Per-Stream Telemetry",
        "seg_lbl": "{n}×{win:g}s TDMA",
        "tok_lbl": "{v:.1f} tok/s",
        "tok_empty": "-- tok/s",
        "ttft_lbl": "TTFT {v}",
        "cpu_card": "{nc}-Core CPU Load",
        "tagline": "On-Device {n}-Ch Streaming VLM Monitor",
        "kpi_fps": ("Total Video FPS", "{fps} fps", "{n}×25 fps HW Dec/Enc"),
        "kpi_dec": ("Decode (Per-Stream)", "{avg:.1f} tok/s", "Staggered · Peak {peak:.1f} t/s"),
        "kpi_ttft": ("First Token (TTFT)", "{avg}", "Min {min_t:.0f}ms · post-{win:g}s"),
        "kpi_cpu": ("System CPU Load", "{cpu:.0f}%", "{nc}-Core avg {mean:.1f}%"),
        "kpi_mem": ("System Memory", "{used:.2f} / {tot:.1f}G", "Worker RSS {rss:.2f} GB"),
        "sp_cpu": "CPU Load",
        "sp_mem": "Memory",
        "queue_msg": "Staggered start in {p:.0f}s · Sync playback in {w:.0f}s...",
        "sync_msg": "Pre-buffering {w:.0f}s so subtitles align with playback...",
    },
    "zh": {
        "pill": "智能 NVR · {n} 路错峰并发",
        "kv": [
            ("分析窗口", "{win:g} s · {fps:g} fps ({mf}帧)"),
            ("调度模式", "{n} 路 TDMA 错峰"),
            ("累计完成", "{comp} 段 · {drop} 丢弃"),
            ("TTFT 口径", "{win:g}s 末帧 → 首字"),
        ],
        "ch_header": "{n} 路单路实时指标",
        "seg_lbl": "{n}×{win:g}s 错峰",
        "tok_lbl": "出字 {v:.1f} tok/s",
        "tok_empty": "出字 --",
        "ttft_lbl": "首字 {v}",
        "cpu_card": "{nc} 核 CPU 实时负载",
        "tagline": "端侧 {n} 路流式 VLM 实时性能监控",
        "kpi_fps": ("{n} 路总帧率", "{fps} fps", "{n}×25 fps 硬解硬编"),
        "kpi_dec": ("Decode 速度 (单路均)", "{avg:.1f} tok/s", "{n}路满速错峰 · 峰值 {peak:.1f}"),
        "kpi_ttft": ("首字响应 ({n} 路均)", "{avg}", "最快 {min_t:.0f}ms · {win:g}s末帧起"),
        "kpi_cpu": ("CPU 整机负载", "{cpu:.0f}%", "{nc} 核均值 {mean:.1f}%"),
        "kpi_mem": ("整机内存占用", "{used:.2f} / {tot:.1f}G", "Worker RSS {rss:.2f} GB"),
        "sp_cpu": "CPU 负载",
        "sp_mem": "内存占用",
        "queue_msg": "错峰排队中（{p:.0f}s 后启动分析 · {w:.0f}s 后同步播放）...",
        "sync_msg": "字幕同步预缓冲中（剩余 {w:.0f}s）...",
    },
}


def detect_hardware_profile() -> dict:
    """Dynamically detect SoC label, core count, core clusters, little cores, and RAM size."""
    soc_id = ""
    try:
        soc_id = Path("/sys/devices/soc0/soc_id").read_text().strip()
    except OSError:
        pass
    soc_map = {
        "603": "Qualcomm QCS8550",
        "519": "Qualcomm QCS8550",
        "702": "Qualcomm QCS8625",
        "675": "Qualcomm QCS8275",
        "676": "Qualcomm QCS9075",
        "497": "Qualcomm QCS6490",
        "498": "Qualcomm QCS6490",
    }
    soc_name = soc_map.get(soc_id, "")
    if not soc_name:
        try:
            dt = Path("/proc/device-tree/model").read_text(errors="ignore").replace("\x00", "").strip()
            if dt:
                soc_name = dt[:28]
        except OSError:
            pass
    if not soc_name:
        soc_name = f"Linux {platform.machine()}"

    ncpu = os.cpu_count() or 4
    freqs = []
    for i in range(ncpu):
        p = Path(f"/sys/devices/system/cpu/cpu{i}/cpufreq/cpuinfo_max_freq")
        try:
            freqs.append(int(p.read_text().strip()))
        except OSError:
            freqs.append(0)

    uniq = sorted(set(f for f in freqs if f > 0))
    little_cores = {i for i, f in enumerate(freqs) if uniq and f == uniq[0]} or {0}

    def fmt_rng(idxs):
        if not idxs:
            return ""
        return f"C{idxs[0]}" if len(idxs) == 1 else f"C{idxs[0]}-C{idxs[-1]}"

    if len(uniq) >= 3:
        c_lit = [i for i, f in enumerate(freqs) if f == uniq[0]]
        c_pri = [i for i, f in enumerate(freqs) if f == uniq[-1]]
        c_big = [i for i, f in enumerate(freqs) if uniq[0] < f < uniq[-1]]
        note_en = f"{fmt_rng(c_lit)} Little · {fmt_rng(c_big)} Big · {fmt_rng(c_pri)} Prime"
        note_zh = f"{fmt_rng(c_lit)} 小核 · {fmt_rng(c_big)} 大核 · {fmt_rng(c_pri)} 超大核"
    elif len(uniq) == 2:
        c_lit = [i for i, f in enumerate(freqs) if f == uniq[0]]
        c_big = [i for i, f in enumerate(freqs) if f == uniq[1]]
        note_en = f"{fmt_rng(c_lit)} Little · {fmt_rng(c_big)} Big"
        note_zh = f"{fmt_rng(c_lit)} 小核 · {fmt_rng(c_big)} 大核"
    else:
        note_en = f"C0-C{ncpu - 1} · {ncpu} Logical Cores"
        note_zh = f"C0-C{ncpu - 1} · {ncpu} 逻辑核"

    mem_total_gb = 0.0
    try:
        for ln in Path("/proc/meminfo").read_text().splitlines():
            if ln.startswith("MemTotal:"):
                mem_total_gb = int(ln.split()[1]) / (1024 * 1024)
                break
    except OSError:
        pass
    ram_label = f"{int(round(mem_total_gb))}GB" if mem_total_gb > 0 else "RAM"

    return {
        "soc_name": soc_name,
        "subtitle": f"{soc_name} · {ram_label}",
        "ncpu": ncpu,
        "little_cores": sorted(little_cores),
        "core_note": {"en": note_en, "zh": note_zh},
    }


def rgb_to_nv12(rgb: np.ndarray) -> bytes:
    """Pure-NumPy BT.601 RGB (even HxWx3 uint8) -> NV12 bytes (zero OpenCV dependency)."""
    r = rgb[:, :, 0].astype(np.int32)
    g = rgb[:, :, 1].astype(np.int32)
    b = rgb[:, :, 2].astype(np.int32)
    y = ((66 * r + 129 * g + 25 * b + 128) >> 8) + 16
    r2 = rgb[0::2, 0::2, 0].astype(np.int32)
    g2 = rgb[0::2, 0::2, 1].astype(np.int32)
    b2 = rgb[0::2, 0::2, 2].astype(np.int32)
    u = ((-38 * r2 - 74 * g2 + 112 * b2 + 128) >> 8) + 128
    v = ((112 * r2 - 94 * g2 - 18 * b2 + 128) >> 8) + 128
    uv = np.empty((u.shape[0], u.shape[1] * 2), dtype=np.uint8)
    uv[:, 0::2] = np.clip(u, 16, 240).astype(np.uint8)
    uv[:, 1::2] = np.clip(v, 16, 240).astype(np.uint8)
    return np.clip(y, 16, 235).astype(np.uint8).tobytes() + uv.tobytes()


def fmt_mmss(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60:02d}:{s % 60:02d}"


def fmt_ttft(ms: float) -> str:
    if ms <= 0.0:
        return "--"
    return f"{ms / 1000.0:.2f}s" if ms >= 1000.0 else f"{ms:.0f}ms"


def _make_pandora_mark(size: int = 28) -> Image.Image:
    s = size * 4
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    sc = s / 100.0
    d.rounded_rectangle([int(18 * sc), int(53 * sc), int(90 * sc), int(97 * sc)],
                        radius=int(12 * sc), fill=(87, 65, 227, 255))
    lid = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(lid).rounded_rectangle([int(14 * sc), int(40 * sc), int(94 * sc), int(54 * sc)],
                                          radius=int(7 * sc), fill=(87, 65, 227, 255))
    lid = lid.rotate(28, center=(int(17 * sc), int(53 * sc)), resample=Image.Resampling.BICUBIC)
    img.alpha_composite(lid)
    cx, cy, r_out, r_in = 71 * sc, 37 * sc, 14 * sc, 4.2 * sc
    pts = [
        (cx + (r_out if k % 2 == 0 else r_in) * math.cos(k * math.pi / 4.0),
         cy + (r_out if k % 2 == 0 else r_in) * math.sin(k * math.pi / 4.0))
        for k in range(8)
    ]
    ImageDraw.Draw(img).polygon(pts, fill=(255, 117, 0, 255))
    return img.resize((size, size), Image.Resampling.LANCZOS)


class LiveHudRenderer:
    """Cached-base Pandora Light HUD renderer supporting live EN/ZH switching and 1..4 streams."""

    def __init__(self, lang: str, num_streams: int, channel_labels_by_lang: dict, hw: dict,
                 window_s: float, sample_fps: float, max_frames: int, logo_path: str = ""):
        self.lang = lang if lang in TEXTS else "en"
        self.txt = TEXTS[self.lang]
        self.num_streams = num_streams
        self.channel_labels_by_lang = channel_labels_by_lang
        self.hw = hw
        self.window_s = window_s
        self.sample_fps = sample_fps
        self.max_frames = max_frames
        self._fonts = {}
        self.mark = _make_pandora_mark(28)
        self.logo = None
        if logo_path and Path(logo_path).exists():
            im = Image.open(logo_path).convert("RGBA")
            lh = 24
            lw = int(im.width * (lh / im.height))
            self.logo = im.resize((lw, lh), Image.Resampling.LANCZOS)
        self.cpu_hist = []
        self.mem_hist = []
        self.start_mono = time.monotonic()
        self._build_static_bases()

    def set_lang(self, lang: str):
        if lang in TEXTS and lang != self.lang:
            self.lang = lang
            self.txt = TEXTS[lang]
            self._build_static_bases()

    def font(self, size: int, bold: bool = False):
        key = (self.lang, size, bold)
        f = self._fonts.get(key)
        if f is not None:
            return f
        zh_bold = [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
            "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
        ]
        zh_reg = [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
            "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
        ]
        en_bold = [
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ] + zh_bold
        en_reg = [
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ] + zh_reg
        cands = (en_bold if bold else en_reg) if self.lang == "en" else (zh_bold if bold else zh_reg)
        for p in cands:
            if Path(p).exists():
                try:
                    idx = 2 if ("NotoSansCJK" in p and p.endswith(".ttc")) else 0
                    f = ImageFont.truetype(p, size, index=idx)
                    self._fonts[key] = f
                    return f
                except Exception:
                    try:
                        f = ImageFont.truetype(p, size, index=0)
                        self._fonts[key] = f
                        return f
                    except Exception:
                        pass
        f = ImageFont.load_default()
        self._fonts[key] = f
        return f

    def _draw_card(self, draw, x, y, w, h, r=14):
        draw.rounded_rectangle([x, y, x + w, y + h], radius=r, fill=CARD, outline=LINE, width=1)

    def _build_static_bases(self):
        txt = self.txt
        n = self.num_streams
        nc = self.hw["ncpu"]
        ch_names = self.channel_labels_by_lang.get(self.lang) or [f"Stream {i + 1}" for i in range(n)]
        f11, f11b = self.font(11), self.font(11, True)
        f12, f12b = self.font(12), self.font(12, True)
        f13b, f14b, f17b = self.font(13, True), self.font(14, True), self.font(17, True)

        side = Image.new("RGB", (SIDE_W, SIDE_H), BG)
        sd = ImageDraw.Draw(side)
        sx, sw = 12, 256
        c1y, c1h = 14, 202
        self._draw_card(sd, sx, c1y, sw, c1h)
        pill_s = txt["pill"].format(n=n)
        pb = sd.textbbox((0, 0), pill_s, font=f11b)
        sd.rounded_rectangle([sx + 14, c1y + 12, sx + 14 + (pb[2] - pb[0]) + 20, c1y + 35], radius=99, fill=ACCENT_SOFT)
        sd.text((sx + 24, c1y + 17), pill_s, font=f11b, fill=ACCENT)
        sd.text((sx + 14, c1y + 44), MODEL_TITLE, font=f17b, fill=INK)
        sd.text((sx + 14, c1y + 68), self.hw["subtitle"], font=f11, fill=MUTED)
        sd.line([(sx + 14, c1y + 88), (sx + sw - 14, c1y + 88)], fill=LINE, width=1)
        for idx, (k, v_tmpl) in enumerate(txt["kv"]):
            ry = c1y + 98 + idx * 24
            sd.text((sx + 14, ry), k, font=f11, fill=MUTED)
            if idx != 2:
                val = v_tmpl.format(n=n, win=self.window_s, fps=self.sample_fps, mf=self.max_frames)
                vb = sd.textbbox((0, 0), val, font=f11b)
                sd.text((sx + sw - 14 - (vb[2] - vb[0]), ry), val, font=f11b, fill=INK)

        c2y, c2h = 228, 402
        self._draw_card(sd, sx, c2y, sw, c2h)
        sd.text((sx + 14, c2y + 12), txt["ch_header"].format(n=n), font=f14b, fill=INK)
        seg_s = txt["seg_lbl"].format(n=n, win=self.window_s)
        sb = sd.textbbox((0, 0), seg_s, font=f11b)
        sd.text((sx + sw - 14 - (sb[2] - sb[0]), c2y + 14), seg_s, font=f11b, fill=ACCENT)
        sd.line([(sx + 14, c2y + 36), (sx + sw - 14, c2y + 36)], fill=LINE, width=1)
        if n <= 4:
            self._ch_slot_h = 78
            self._ch_step = 87 if n == 4 else (112 if n == 3 else (150 if n == 2 else 180))
            self._ch_top = c2y + 46
            ch_font = f13b
            ch_ty = 10
        elif n <= 6:
            self._ch_slot_h = 54
            self._ch_step = 58
            self._ch_top = c2y + 43
            ch_font = self.font(11, True)
            ch_ty = 6
        else:
            self._ch_slot_h = 41
            self._ch_step = 44
            self._ch_top = c2y + 42
            ch_font = self.font(10, True)
            ch_ty = 3
        for ch in range(n):
            ry = self._ch_top + ch * self._ch_step
            sd.rounded_rectangle([sx + 12, ry, sx + sw - 12, ry + self._ch_slot_h], radius=8 if n > 4 else 10,
                                 fill=(250, 250, 253), outline=(235, 235, 243), width=1)
            sd.text((sx + 32, ry + ch_ty), f"#{ch + 1} {ch_names[ch]}", font=ch_font, fill=INK)

        c3y, c3h = 642, 280
        self._draw_card(sd, sx, c3y, sw, c3h)
        sd.text((sx + 14, c3y + 12), txt["cpu_card"].format(nc=nc), font=f14b, fill=INK)
        sd.line([(sx + 14, c3y + 36), (sx + sw - 14, c3y + 36)], fill=LINE, width=1)
        avail_w = sw - 32
        gap = 8 if nc <= 6 else 5
        bar_w = max(14, min(32, (avail_w - gap * (nc - 1)) // max(1, nc)))
        total_w = nc * bar_w + (nc - 1) * gap
        bx0 = sx + (sw - total_w) // 2
        bar_area_h, bar_bottom = 162, c3y + 224
        self._bar_geom = (bx0, bar_area_h, bar_bottom, bar_w, gap)
        for k in range(nc):
            bx = bx0 + k * (bar_w + gap)
            sd.rounded_rectangle([bx, bar_bottom - bar_area_h, bx + bar_w, bar_bottom], radius=5, fill=(241, 240, 248))
            cname = f"C{k}"
            lb = sd.textbbox((0, 0), cname, font=f11b)
            sd.text((bx + (bar_w - (lb[2] - lb[0])) // 2, bar_bottom + 5), cname, font=f11b, fill=MUTED)
        sd.text((sx + 14, c3y + 252), self.hw["core_note"][self.lang], font=f11, fill=MUTED)
        self._side_base = side

        bot = Image.new("RGB", (BOT_W, BOT_H), BG)
        bd = ImageDraw.Draw(bot)
        bx, by, bw, bh = 16, 12, 1888, 128
        self._draw_card(bd, bx, by, bw, bh)
        cur_x = bx + 20
        if self.logo is not None:
            bot.paste(self.logo, (cur_x, by + 20), self.logo)
            div_x = cur_x + self.logo.width + 12
            bd.line([(div_x, by + 20), (div_x, by + 44)], fill=LINE, width=2)
            cur_x = div_x + 10
        bot.paste(self.mark, (cur_x, by + 18), self.mark)
        bd.text((cur_x + 34, by + 22), "Pandora", font=f17b, fill=INK)
        bd.text((bx + 20, by + 58), txt["tagline"].format(n=n), font=f12, fill=MUTED)
        kx0 = bx + 286
        bd.line([(kx0, by + 16), (kx0, by + bh - 16)], fill=LINE, width=1)
        kpi_labels = [
            txt["kpi_fps"][0].format(n=n),
            txt["kpi_dec"][0],
            txt["kpi_ttft"][0].format(n=n),
            txt["kpi_cpu"][0],
            txt["kpi_mem"][0],
        ]
        col_w = 204
        for idx, label in enumerate(kpi_labels):
            cx = kx0 + 18 + idx * col_w
            if idx > 0:
                bd.line([(cx - 10, by + 24), (cx - 10, by + bh - 24)], fill=(240, 240, 246), width=1)
            bd.text((cx, by + 18), label, font=f12b, fill=MUTED)
        sx0 = kx0 + 18 + 5 * col_w + 2
        bd.line([(sx0, by + 16), (sx0, by + bh - 16)], fill=LINE, width=1)
        self._bot_base = bot
        self._sx0 = sx0

    def _draw_sparkline(self, draw, x, y, w, h, vals, vmax, color, fill_rgb, title, val_str, y_ticks):
        draw.text((x, y), title, font=self.font(12, True), fill=MUTED)
        vb = draw.textbbox((0, 0), val_str, font=self.font(14, True))
        draw.text((x + w - (vb[2] - vb[0]), y - 2), val_str, font=self.font(14, True), fill=INK)
        gx, gy, gw, gh = x, y + 22, w, h - 22
        draw.rounded_rectangle([gx, gy, gx + gw, gy + gh], radius=8, fill=(250, 250, 253), outline=(235, 235, 242), width=1)
        for frac in (0.33, 0.66):
            ly = int(gy + gh * frac)
            draw.line([(gx + 1, ly), (gx + gw - 1, ly)], fill=(236, 236, 244), width=1)
        f10 = self.font(10)
        for lbl, frac in y_ticks:
            draw.text((gx + 6, int(gy + gh * frac) - 6), lbl, font=f10, fill=(165, 166, 184))
        if len(vals) < 2:
            return
        max_pts = 100
        show = vals[-max_pts:]
        pts = []
        for i, v in enumerate(show):
            px = gx + 4 + (gw - 8) * (i / max(1, max_pts - 1))
            py = gy + gh - 4 - (gh - 8) * (min(max(v, 0.0), vmax) / max(1e-6, vmax))
            pts.append((px, py))
        poly = [(pts[0][0], gy + gh - 2)] + pts + [(pts[-1][0], gy + gh - 2)]
        draw.polygon(poly, fill=fill_rgb)
        for frac in (0.33, 0.66):
            ly = int(gy + gh * frac)
            draw.line([(gx + 1, ly), (gx + gw - 1, ly)], fill=(236, 236, 244), width=1)
        draw.line(pts, fill=color, width=3, joint="curve")
        lx, ly = pts[-1]
        draw.ellipse([lx - 4, ly - 4, lx + 4, ly + 4], fill=CARD, outline=color, width=3)

    def push_history(self, cpu: float, used_gb: float):
        self.cpu_hist.append(cpu)
        self.mem_hist.append(used_gb)
        if len(self.cpu_hist) > 120:
            self.cpu_hist.pop(0)
            self.mem_hist.pop(0)

    def render_nv12(self, st: dict) -> tuple:
        txt = self.txt
        n = self.num_streams
        nc = self.hw["ncpu"]
        cpu = float(st.get("cpu", 0.0))
        cores = st.get("cores") or [0.0] * nc
        mem = st.get("memory") or {}
        used_gb = float(mem.get("used", 0)) / 1024**3
        tot_gb = max(1.0, float(mem.get("total", 16 * 1024**3)) / 1024**3)
        rss_gb = float(mem.get("worker", 0)) / 1024**3
        fps_list = st.get("fps") or [0] * n
        states = st.get("states") or ["LIVE"] * n
        tot_fps = int(round(sum(fps_list)))
        comp = int(st.get("completions", 0))
        drop = int(st.get("triggers_dropped", 0))
        ch_tok = st.get("ch_tok") or [0.0] * n
        ch_ttft = st.get("ch_ttft") or [0.0] * n
        peak_tok = float(st.get("peak_tok", 0.0))
        min_ttft = float(st.get("min_ttft", 0.0))
        cpu_mean = sum(self.cpu_hist) / max(1, len(self.cpu_hist)) if self.cpu_hist else cpu

        valid_tok = [v for v in ch_tok if v > 0]
        valid_ttft = [v for v in ch_ttft if v > 0]
        avg_tok = sum(valid_tok) / len(valid_tok) if valid_tok else 0.0
        avg_ttft = sum(valid_ttft) / len(valid_ttft) if valid_ttft else 0.0

        f11, f11b = self.font(11), self.font(11, True)
        f12b, f15b, f22b = self.font(12, True), self.font(15, True), self.font(22, True)

        side = self._side_base.copy()
        sd = ImageDraw.Draw(side)
        sx, sw = 12, 256
        v_comp = txt["kv"][2][1].format(comp=comp, drop=drop)
        vb = sd.textbbox((0, 0), v_comp, font=f11b)
        sd.text((sx + sw - 14 - (vb[2] - vb[0]), 14 + 98 + 2 * 24), v_comp, font=f11b, fill=OK)

        f10b = self.font(10, True)
        f9b = self.font(9, True)
        for ch in range(n):
            ry = self._ch_top + ch * self._ch_step
            st_ch = states[ch] if ch < len(states) else "LIVE"
            is_warm = st_ch in ("WARMUP", "QUEUE", "SYNC")
            fv = int(round(fps_list[ch])) if ch < len(fps_list) else 0
            ftxt = ("QUEUE" if st_ch == "QUEUE" else "SYNC") if is_warm else f"{fv} fps"
            tok_v = ch_tok[ch] if ch < len(ch_tok) else 0.0
            ttft_v = ch_ttft[ch] if ch < len(ch_ttft) else 0.0
            tok_txt = txt["tok_lbl"].format(v=tok_v) if tok_v > 0 else txt["tok_empty"]
            ttft_txt = txt["ttft_lbl"].format(v=fmt_ttft(ttft_v))
            t_bg = OK_SOFT if (0 < ttft_v < 600) else (WARN_SOFT if ttft_v >= 600 else (240, 240, 246))
            t_fg = OK if (0 < ttft_v < 600) else (WARN if ttft_v >= 600 else MUTED)

            if n <= 4:
                sd.ellipse([sx + 20, ry + 13, sx + 28, ry + 21], fill=(WARN if is_warm else OK))
                fb = sd.textbbox((0, 0), ftxt, font=f11b)
                sd.rounded_rectangle([sx + sw - 20 - (fb[2] - fb[0]) - 8, ry + 9, sx + sw - 20, ry + 26],
                                     radius=5, fill=(WARN_SOFT if is_warm else OK_SOFT))
                sd.text((sx + sw - 20 - (fb[2] - fb[0]) - 4, ry + 11), ftxt, font=f11b, fill=(WARN if is_warm else OK))
                sd.rounded_rectangle([sx + 20, ry + 42, sx + 130, ry + 66], radius=6, fill=ACCENT_SOFT)
                tkb = sd.textbbox((0, 0), tok_txt, font=f11b)
                sd.text((sx + 20 + (110 - (tkb[2] - tkb[0])) // 2, ry + 48), tok_txt, font=f11b, fill=ACCENT)
                sd.rounded_rectangle([sx + 136, ry + 42, sx + sw - 20, ry + 66], radius=6, fill=t_bg)
                tb = sd.textbbox((0, 0), ttft_txt, font=f11b)
                tw = (sx + sw - 20) - (sx + 136)
                sd.text((sx + 136 + (tw - (tb[2] - tb[0])) // 2, ry + 48), ttft_txt, font=f11b, fill=t_fg)
            elif n <= 6:
                sd.ellipse([sx + 19, ry + 9, sx + 26, ry + 16], fill=(WARN if is_warm else OK))
                fb = sd.textbbox((0, 0), ftxt, font=f10b)
                sd.rounded_rectangle([sx + sw - 18 - (fb[2] - fb[0]) - 8, ry + 5, sx + sw - 18, ry + 20],
                                     radius=4, fill=(WARN_SOFT if is_warm else OK_SOFT))
                sd.text((sx + sw - 18 - (fb[2] - fb[0]) - 4, ry + 6), ftxt, font=f10b, fill=(WARN if is_warm else OK))
                sd.rounded_rectangle([sx + 18, ry + 27, sx + 128, ry + 47], radius=5, fill=ACCENT_SOFT)
                tkb = sd.textbbox((0, 0), tok_txt, font=f10b)
                sd.text((sx + 18 + (110 - (tkb[2] - tkb[0])) // 2, ry + 31), tok_txt, font=f10b, fill=ACCENT)
                sd.rounded_rectangle([sx + 134, ry + 27, sx + sw - 18, ry + 47], radius=5, fill=t_bg)
                tb = sd.textbbox((0, 0), ttft_txt, font=f10b)
                tw = (sx + sw - 18) - (sx + 134)
                sd.text((sx + 134 + (tw - (tb[2] - tb[0])) // 2, ry + 31), ttft_txt, font=f10b, fill=t_fg)
            else:
                sd.ellipse([sx + 19, ry + 6, sx + 25, ry + 12], fill=(WARN if is_warm else OK))
                fb = sd.textbbox((0, 0), ftxt, font=f9b)
                sd.rounded_rectangle([sx + sw - 16 - (fb[2] - fb[0]) - 6, ry + 3, sx + sw - 16, ry + 16],
                                     radius=4, fill=(WARN_SOFT if is_warm else OK_SOFT))
                sd.text((sx + sw - 16 - (fb[2] - fb[0]) - 3, ry + 4), ftxt, font=f9b, fill=(WARN if is_warm else OK))
                sd.rounded_rectangle([sx + 18, ry + 20, sx + 128, ry + 36], radius=4, fill=ACCENT_SOFT)
                tkb = sd.textbbox((0, 0), tok_txt, font=f9b)
                sd.text((sx + 18 + (110 - (tkb[2] - tkb[0])) // 2, ry + 23), tok_txt, font=f9b, fill=ACCENT)
                sd.rounded_rectangle([sx + 134, ry + 20, sx + sw - 16, ry + 36], radius=4, fill=t_bg)
                tb = sd.textbbox((0, 0), ttft_txt, font=f9b)
                tw = (sx + sw - 16) - (sx + 134)
                sd.text((sx + 134 + (tw - (tb[2] - tb[0])) // 2, ry + 23), ttft_txt, font=f9b, fill=t_fg)

        c3y = 642
        ct = f"{cpu:.0f}%"
        cb = sd.textbbox((0, 0), ct, font=f15b)
        sd.text((sx + sw - 14 - (cb[2] - cb[0]), c3y + 11), ct, font=f15b, fill=ACCENT)
        bx0, bar_area_h, bar_bottom, bar_w, gap = self._bar_geom
        for k in range(min(nc, len(cores))):
            val = max(0.0, min(100.0, float(cores[k])))
            bx = bx0 + k * (bar_w + gap)
            bh = max(6, int(bar_area_h * val / 100.0))
            bcol = (120, 88, 226) if k == nc - 1 else ACCENT
            sd.rounded_rectangle([bx, bar_bottom - bh, bx + bar_w, bar_bottom], radius=5, fill=bcol)
            vt = f"{val:.0f}"
            vb = sd.textbbox((0, 0), vt, font=f11b)
            sd.text((bx + (bar_w - (vb[2] - vb[0])) // 2, bar_bottom - bh - 15), vt, font=f11b, fill=INK)

        bot = self._bot_base.copy()
        bd = ImageDraw.Draw(bot)
        bx, by, bw = 16, 12, 1888
        elapsed = time.monotonic() - self.start_mono
        t_pill = f"LIVE  {fmt_mmss(elapsed)}"
        bd.rounded_rectangle([bx + 20, by + 86, bx + 150, by + 110], radius=6, fill=ACCENT_SOFT)
        bd.text((bx + 34, by + 92), t_pill, font=f12b, fill=ACCENT)

        kx0 = bx + 286
        kpis = [
            (txt["kpi_fps"][1].format(fps=tot_fps), txt["kpi_fps"][2].format(n=n), OK),
            (txt["kpi_dec"][1].format(avg=avg_tok), txt["kpi_dec"][2].format(n=n, peak=peak_tok), ACCENT),
            (txt["kpi_ttft"][1].format(avg=fmt_ttft(avg_ttft)), txt["kpi_ttft"][2].format(min_t=min_ttft, win=self.window_s),
             OK if (0 < avg_ttft < 600) else WARN),
            (txt["kpi_cpu"][1].format(cpu=cpu), txt["kpi_cpu"][2].format(nc=nc, mean=cpu_mean), INK),
            (txt["kpi_mem"][1].format(used=used_gb, tot=tot_gb), txt["kpi_mem"][2].format(rss=rss_gb), TEAL),
        ]
        col_w = 204
        for idx, (big_val, sub, col) in enumerate(kpis):
            cx = kx0 + 18 + idx * col_w
            bd.text((cx, by + 46), big_val, font=f22b, fill=col)
            bd.text((cx, by + 88), sub, font=f11, fill=MUTED)

        sx0 = self._sx0
        sp_gap = 16
        sp_w = (bx + bw - 20 - (sx0 + 16) - sp_gap) // 2
        sp_h = 98
        self._draw_sparkline(
            bd, sx0 + 16, by + 15, sp_w, sp_h,
            self.cpu_hist, 100.0, ACCENT, (235, 232, 250),
            txt["sp_cpu"], f"{cpu:.0f}%", [("100%", 0.14), ("50%", 0.52)],
        )
        half_g = f"{int(round(tot_gb / 2.0))}G"
        self._draw_sparkline(
            bd, sx0 + 16 + sp_w + sp_gap, by + 15, sp_w, sp_h,
            self.mem_hist, tot_gb, TEAL, (226, 245, 242),
            txt["sp_mem"], f"{used_gb:.2f}G", [(f"{tot_gb:.0f}G", 0.14), (half_g, 0.52)],
        )
        return rgb_to_nv12(np.asarray(side)), rgb_to_nv12(np.asarray(bot))
