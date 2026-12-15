#!/usr/bin/env python3
"""Example 06: Multi-stream Qwen3-VL-4B NVR Dashboard over live RTSP (default 4 streams, with real-time HUD).

Flow:
  N x (MP4 / RTSP) -> H.264 Dual-Branch (Analyze + Sync-Delay Display)
    Analyze: qtic2vdec -> pandoraqwen3vl (sink_0..N-1, TDMA staggered) -> fakesink
    Display: qtic2vdec -> pandoraoverlay (frame-exact buf.pts subtitles) -> textoverlay (#i FPS)
  HUD (2 NV12 appsrc pads, pure Pillow+numpy, small-core 2 Hz sample / 4 Hz smooth lerp):
    Right sidebar (284x926 NV12) + Bottom telemetry bar (1920x154 NV12)
  Hardware Composer:
    qtivcomposer (engine=fcv, 1920x1080 NV12, fallback compositor) -> qtic2venc (b-frames=0, 10 Mbps)
    -> GstRtspServer (rtsp://<board-ip>:8554/overview) [+ optional lossless MP4 --record]

Usage (from the repository root):
  source gstreamer/setup_env.sh
  python3 gstreamer/examples/06_multi_stream_hud_rtsp.py
  python3 gstreamer/examples/06_multi_stream_hud_rtsp.py --streams 2 --lang zh --record out.mp4
  # Open on your PC:
  #   vlc rtsp://<board-ip>:8554/overview
  #   ffplay -rtsp_transport tcp rtsp://<board-ip>:8554/overview
"""
import argparse
import collections
import glob
import json
import math
import os
import platform
import resource
import signal
import socket
import sys
import threading
import time
from pathlib import Path

# Support both an activated .venv python3 and /usr/bin/python3 (system python3-gi).
_SCRIPT_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRIPT_DIR.parent.parent
for _sp in sorted(glob.glob(str(_REPO_ROOT / ".venv" / "lib" / "python*" / "site-packages"))):
    if _sp not in sys.path:
        sys.path.append(_sp)
_SYS_DIST_PACKAGES = "/usr/lib/python3/dist-packages"
if os.path.isdir(_SYS_DIST_PACKAGES) and _SYS_DIST_PACKAGES not in sys.path:
    sys.path.append(_SYS_DIST_PACKAGES)

try:
    import gi  # noqa: E402
except ImportError:
    _SYS_PY = "/usr/bin/python3"
    if (
        os.access(_SYS_PY, os.X_OK)
        and os.path.realpath(sys.executable) != os.path.realpath(_SYS_PY)
        and os.environ.get("_PANDORA_REEXEC_SYS_PY") != "1"
    ):
        os.environ["_PANDORA_REEXEC_SYS_PY"] = "1"
        os.execv(_SYS_PY, [_SYS_PY, *sys.argv])
    raise

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402
gi.require_version("Gst", "1.0")
gi.require_version("GstRtspServer", "1.0")
from gi.repository import GLib, Gst, GstRtspServer  # noqa: E402

ELEMENT_NAME = "pandoraqwen3vl"
MODEL_TITLE = "Qwen3-VL-4B"

DEFAULT_SAMPLES = [
    "home_security_nvr.mp4",
    "retail_store_nvr.mp4",
    "store_aisle.mp4",
    "person_intermittent.mp4",
]

SAMPLE_PROMPTS = {
    "home_security_nvr.mp4": {
        "en": "You are a smart home NVR assistant. In one concise sentence under 25 words, summarize who appears in this camera view, what they do, and flag any suspicious intrusion.",
        "zh": "你是智能安防NVR助手，用一句35字以内的中文总结监控画面里出现了什么人、做了什么事，如有可疑入侵行为请直接指出。",
    },
    "retail_store_nvr.mp4": {
        "en": "You are a smart retail NVR assistant. In one concise sentence under 25 words, summarize what the customer or cashier is doing (browsing, picking items, paying, or receiving bags).",
        "zh": "你是门店智能NVR助手，用一句35字以内的中文总结监控画面中顾客或店员正在做什么（选购商品、刷卡结账、交接购物袋等）。",
    },
    "store_aisle.mp4": {
        "en": "In one short sentence (under 20 words), describe what is visible or happening along the store aisle right now.",
        "zh": "用一句30字以内的中文描述货架通道里当前能看到的情况或人物动作。",
    },
    "person_intermittent.mp4": {
        "en": "In one short sentence (under 20 words), describe who is in the room and what they are doing right now.",
        "zh": "用一句30字以内的中文描述画面中人物此刻的具体动作，无人则简短说明。",
    },
}

DEFAULT_PROMPT = {
    "en": "In one short sentence (under 20 words), describe what people are doing right now.",
    "zh": "用一句30字以内的中文描述画面中人物此刻的具体动作，无人则简短说明。",
}

CHANNEL_LABELS = {
    "home_security_nvr.mp4": {"en": "Home Security", "zh": "家庭安防监控"},
    "retail_store_nvr.mp4": {"en": "Retail Checkout", "zh": "便利店选购收银"},
    "store_aisle.mp4": {"en": "Store Aisle", "zh": "门店货架通道"},
    "person_intermittent.mp4": {"en": "Room Presence", "zh": "室内有人无人"},
}

# Palette (Pandora Light)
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


def raise_nofile_limit(target: int = 65536) -> None:
    """Raise RLIMIT_NOFILE so multi-stream HW decoders + 6-pad composer + QNN never hit 1024 FD limit."""
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        desired = min(target, hard) if hard != resource.RLIM_INFINITY else target
        if soft < desired:
            resource.setrlimit(resource.RLIMIT_NOFILE, (desired, hard))
    except Exception:
        pass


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
        "little_cores": little_cores,
        "core_note": {"en": note_en, "zh": note_zh},
    }


def detect_board_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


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


class SysMonitor:
    def __init__(self):
        self._prev_total = None
        self._prev_cores = {}

    def sample(self) -> dict:
        cpu_pct = 0.0
        cores = []
        try:
            for line in Path("/proc/stat").read_text().splitlines():
                if not line.startswith("cpu"):
                    continue
                parts = line.split()
                nums = [int(x) for x in parts[1:8]]
                idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
                total = sum(nums)
                if parts[0] == "cpu":
                    if self._prev_total is not None:
                        dt = total - self._prev_total[0]
                        di = idle - self._prev_total[1]
                        if dt > 0:
                            cpu_pct = round(100.0 * (dt - di) / dt, 1)
                    self._prev_total = (total, idle)
                else:
                    cid = parts[0]
                    pct = 0.0
                    if cid in self._prev_cores:
                        dt = total - self._prev_cores[cid][0]
                        di = idle - self._prev_cores[cid][1]
                        if dt > 0:
                            pct = round(100.0 * (dt - di) / dt, 1)
                    self._prev_cores[cid] = (total, idle)
                    cores.append(pct)
        except OSError:
            pass

        mem_total = mem_avail = rss = 0
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal:"):
                    mem_total = int(line.split()[1]) * 1024
                elif line.startswith("MemAvailable:"):
                    mem_avail = int(line.split()[1]) * 1024
        except OSError:
            pass
        try:
            for line in Path("/proc/self/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    rss = int(line.split()[1]) * 1024
                    break
        except OSError:
            pass
        return {
            "cpu": cpu_pct,
            "cores": cores,
            "memory": {"total": mem_total, "used": max(0, mem_total - mem_avail), "worker": rss},
        }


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
    """Cached-base Pandora Light HUD renderer supporting 1..4 streams and any SoC core count."""

    def __init__(self, lang: str, num_streams: int, channel_names: list, hw: dict,
                 window_s: float, sample_fps: float, max_frames: int, logo_path: str = ""):
        self.lang = lang if lang in TEXTS else "en"
        self.txt = TEXTS[self.lang]
        self.num_streams = num_streams
        self.channel_names = channel_names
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
        f11, f11b = self.font(11), self.font(11, True)
        f12, f12b = self.font(12), self.font(12, True)
        f13b, f14b, f17b = self.font(13, True), self.font(14, True), self.font(17, True)

        # ---- SIDEBAR STATIC BASE ----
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

        # Card 2: Per-stream slots (adaptive for 1..4 streams)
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
            sd.text((sx + 32, ry + ch_ty), f"#{ch + 1} {self.channel_names[ch]}", font=ch_font, fill=INK)

        # Card 3: Dynamic N-core CPU Load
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

        # ---- BOTTOM STATIC BASE ----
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

        # ---- DYNAMIC SIDEBAR ----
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

        # ---- DYNAMIC BOTTOM BAR ----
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


class RtspBroadcaster:
    """Broadcasts encoded H.264 access units to RTSP clients with instant IDR lock and monotonic PTS."""

    def __init__(self, server, mount_path: str):
        self._lock = threading.Lock()
        self._clients = []
        self._last_idr = None
        self.frames = 0
        self.bytes = 0
        self._enc = None

        factory = GstRtspServer.RTSPMediaFactory()
        factory.set_launch(
            "( appsrc name=rtsp_src is-live=true format=time do-timestamp=false "
            "caps=video/x-h264,stream-format=byte-stream,alignment=au "
            "! h264parse config-interval=-1 ! rtph264pay name=pay0 pt=96 config-interval=1 )"
        )
        factory.set_shared(False)
        factory.connect("media-configure", self._on_configure)
        server.get_mount_points().add_factory(mount_path, factory)

    def set_encoder(self, enc):
        self._enc = enc

    def force_keyframe(self):
        if self._enc is not None:
            try:
                pad = self._enc.get_static_pad("src")
                if pad is not None:
                    ev = Gst.Event.new_custom(
                        Gst.EventType.CUSTOM_UPSTREAM,
                        Gst.Structure.new_empty("GstForceKeyUnit"),
                    )
                    pad.send_event(ev)
            except Exception:
                pass

    def _on_configure(self, _factory, rtsp_media):
        src = rtsp_media.get_element().get_child_by_name("rtsp_src")
        if src is None:
            return
        entry = [src, False, None, -1, threading.Lock()]
        with self._lock:
            cached = self._last_idr
        if cached is not None:
            buf = Gst.Buffer.new_allocate(None, len(cached), None)
            buf.fill(0, cached)
            buf.pts = 0
            buf.dts = 0
            buf.duration = Gst.SECOND // 25
            with entry[4]:
                entry[1] = True
                entry[3] = 0
                src.emit("push-buffer", buf)
        with self._lock:
            self._clients.append(entry)
        self.force_keyframe()

        def on_unprepared(_media):
            with self._lock:
                self._clients = [c for c in self._clients if c[0] is not src]

        rtsp_media.connect("unprepared", on_unprepared)

    def push_sample(self, sample):
        in_buf = sample.get_buffer()
        ok, mapinfo = in_buf.map(Gst.MapFlags.READ)
        if not ok:
            return
        payload = bytes(mapinfo.data)
        in_buf.unmap(mapinfo)
        is_idr = not bool(in_buf.has_flags(Gst.BufferFlags.DELTA_UNIT))
        in_pts = in_buf.pts if in_buf.pts != Gst.CLOCK_TIME_NONE else None
        frame_dur = Gst.SECOND // 25
        with self._lock:
            self.frames += 1
            self.bytes += len(payload)
            if is_idr:
                self._last_idr = payload
            if not self._clients:
                return
            clients = list(self._clients)
        for entry in clients:
            with entry[4]:
                src, got_key, base_pts, last_out, _ = entry
                if not got_key:
                    if not is_idr:
                        continue
                    entry[1] = True
                    entry[2] = in_pts
                    out_pts = 0
                else:
                    if base_pts is None and in_pts is not None:
                        entry[2] = max(0, in_pts - frame_dur)
                        base_pts = entry[2]
                    if base_pts is not None and in_pts is not None and in_pts >= base_pts:
                        cand = in_pts - base_pts
                        out_pts = cand if cand >= last_out + (frame_dur // 2) else (last_out + frame_dur)
                    else:
                        out_pts = (last_out + frame_dur) if last_out >= 0 else 0
                entry[3] = out_pts
                buf = Gst.Buffer.new_allocate(None, len(payload), None)
                buf.fill(0, payload)
                buf.pts = out_pts
                buf.dts = out_pts
                buf.duration = frame_dur
                if not is_idr:
                    buf.set_flags(Gst.BufferFlags.DELTA_UNIT)
                src.emit("push-buffer", buf)


class DualBranchH264Feeder:
    """Demuxes a zero-B-frame H.264 MP4 into memory and feeds Analyze + Sync-Delay Display branches."""

    def __init__(self, filepath: str, analyze_src, display_src, delay_s: float = 0.0,
                 phase_delay_s: float = 0.0, on_warmup_state=None, start_frac: float = 0.0):
        self.filepath = filepath
        self.analyze_src = analyze_src
        self.display_src = display_src
        self.delay_s = max(0.0, float(delay_s))
        self.phase_delay_s = max(0.0, float(phase_delay_s))
        self.on_warmup_state = on_warmup_state
        self.start_frac = float(start_frac)
        self._stop = threading.Event()
        self._thread = None
        self._packets = []

    def _demux_all(self):
        p = Gst.Pipeline.new("demux-h264")
        fsrc = Gst.ElementFactory.make("filesrc", "fsrc")
        demux = Gst.ElementFactory.make("qtdemux", "demux")
        parse = Gst.ElementFactory.make("h264parse", "parse")
        capsf = Gst.ElementFactory.make("capsfilter", "capsf")
        sink = Gst.ElementFactory.make("appsink", "s")
        fsrc.set_property("location", self.filepath)
        parse.set_property("config-interval", -1)
        capsf.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
        sink.set_property("sync", False)
        sink.set_property("emit-signals", False)
        for el in (fsrc, demux, parse, capsf, sink):
            p.add(el)
        assert fsrc.link(demux) and parse.link(capsf) and capsf.link(sink)

        def on_pad_added(_d, pad):
            caps = pad.get_current_caps() or pad.query_caps(None)
            if caps and "video/x-h264" in caps.to_string():
                sp = parse.get_static_pad("sink")
                if not sp.is_linked():
                    pad.link(sp)

        demux.connect("pad-added", on_pad_added)
        bus = p.get_bus()
        pkts = []
        p.set_state(Gst.State.PLAYING)
        try:
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                msg = bus.pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS)
                if msg is not None:
                    if msg.type == Gst.MessageType.ERROR:
                        err, _ = msg.parse_error()
                        raise RuntimeError(f"Demux error for {self.filepath}: {err}")
                    if msg.type == Gst.MessageType.EOS:
                        break
                sample = sink.emit("try-pull-sample", int(0.5 * Gst.SECOND))
                if sample is None:
                    if sink.get_property("eos"):
                        break
                    continue
                buf = sample.get_buffer()
                is_delta = bool(buf.has_flags(Gst.BufferFlags.DELTA_UNIT))
                dur = buf.duration if (buf.duration != Gst.CLOCK_TIME_NONE and buf.duration > 0) else Gst.SECOND // 25
                ok, mi = buf.map(Gst.MapFlags.READ)
                if ok:
                    pkts.append((bytes(mi.data), is_delta, dur))
                    buf.unmap(mi)
        finally:
            p.set_state(Gst.State.NULL)
        return pkts

    def start(self):
        self._packets = self._demux_all()
        if not self._packets:
            raise RuntimeError(f"No H.264 packets demuxed from {self.filepath}")
        if self.start_frac > 0.0:
            target_i = int(len(self._packets) * self.start_frac)
            idr_i = next((k for k in range(target_i, len(self._packets)) if not self._packets[k][1]), 0)
            if idr_i > 0:
                self._packets = self._packets[idr_i:] + self._packets[:idr_i]
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _emit_pkt(self, src, payload: bytes, is_delta: bool, pts_ns: int, dur_ns: int):
        buf = Gst.Buffer.new_allocate(None, len(payload), None)
        buf.fill(0, payload)
        buf.pts = pts_ns
        buf.dts = pts_ns
        buf.duration = dur_ns
        if is_delta:
            buf.set_flags(Gst.BufferFlags.DELTA_UNIT)
        src.emit("push-buffer", buf)

    def _loop(self):
        delay_q = collections.deque()
        delay_ns = int(self.delay_s * Gst.SECOND)
        phase_ns = int(self.phase_delay_s * Gst.SECOND)
        first_idr = next((p for p in self._packets if not p[1]), self._packets[0])
        frame_dur = first_idr[2] or (Gst.SECOND // 25)

        t0 = time.monotonic()
        wall_ns = 0
        ana_pts = 0
        disp_pts = 0
        pkt_idx = 0
        warm_active = (phase_ns > 0 or delay_ns > 0)

        while not self._stop.is_set():
            target = t0 + wall_ns / Gst.SECOND
            slp = target - time.monotonic()
            if slp > 0:
                if self._stop.wait(min(slp, 0.05)):
                    break
                continue

            if wall_ns < phase_ns:
                phase_rem = (phase_ns - wall_ns) / Gst.SECOND
                warm_rem = (phase_ns + delay_ns - wall_ns) / Gst.SECOND
                if self.on_warmup_state:
                    self.on_warmup_state(True, warm_rem, phase_rem)
                if self.display_src is not None and (wall_ns % (5 * frame_dur) < frame_dur):
                    self._emit_pkt(self.display_src, first_idr[0], False, disp_pts, 5 * frame_dur)
                    disp_pts += 5 * frame_dur
                wall_ns += frame_dur
                continue

            payload, is_delta, dur = self._packets[pkt_idx]
            pkt_idx = (pkt_idx + 1) % len(self._packets)

            self._emit_pkt(self.analyze_src, payload, is_delta, ana_pts, dur)
            if self.display_src is not None:
                delay_q.append((ana_pts, payload, is_delta, dur))
                if ana_pts < delay_ns:
                    warm_rem = (delay_ns - ana_pts) / Gst.SECOND
                    if self.on_warmup_state:
                        self.on_warmup_state(True, warm_rem, 0.0)
                    if ana_pts % (5 * frame_dur) < dur:
                        self._emit_pkt(self.display_src, first_idr[0], False, disp_pts, 5 * frame_dur)
                        disp_pts += 5 * frame_dur
                else:
                    if warm_active:
                        warm_active = False
                        if self.on_warmup_state:
                            self.on_warmup_state(False, 0.0, 0.0)
                    _, dp, dd, ddur = delay_q.popleft()
                    self._emit_pkt(self.display_src, dp, dd, disp_pts, ddur)
                    disp_pts += ddur
            else:
                if warm_active:
                    warm_active = False
                    if self.on_warmup_state:
                        self.on_warmup_state(False, 0.0, 0.0)

            ana_pts += dur
            wall_ns += dur


def make_encoder_chain(pipe, name: str, bitrate: int, broadcaster: RtspBroadcaster, record_path: str = ""):
    q_in = Gst.ElementFactory.make("queue", f"q_enc_{name}")
    q_in.set_property("max-size-buffers", 4)
    q_in.set_property("leaky", 2)

    enc = Gst.ElementFactory.make("qtic2venc", f"enc_{name}")
    if enc is not None:
        enc.set_property("control-rate", 2)
        enc.set_property("target-bitrate", bitrate)
        enc.set_property("idr-interval", 25)
        try:
            enc.set_property("b-frames", 0)
        except Exception:
            pass
    elif Gst.ElementFactory.find("v4l2h264enc"):
        enc = Gst.ElementFactory.make("v4l2h264enc", f"enc_{name}")
        try:
            enc.set_property("extra-controls", Gst.Structure.new_from_string(f"controls,video_bitrate={bitrate}"))
        except Exception:
            pass
    else:
        enc = Gst.ElementFactory.make("x264enc", f"enc_{name}")
        enc.set_property("tune", "zerolatency")
        enc.set_property("bitrate", bitrate // 1000)
        enc.set_property("key-int-max", 25)
        enc.set_property("bframes", 0)

    parse = Gst.ElementFactory.make("h264parse", f"parse_{name}")
    parse.set_property("config-interval", -1)
    caps = Gst.ElementFactory.make("capsfilter", f"caps_{name}")
    caps.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
    tee = Gst.ElementFactory.make("tee", f"tee_enc_{name}")

    q_rtsp = Gst.ElementFactory.make("queue", f"q_rtsp_{name}")
    q_rtsp.set_property("max-size-buffers", 4)
    q_rtsp.set_property("leaky", 2)
    sink = Gst.ElementFactory.make("appsink", f"sink_{name}")
    sink.set_property("emit-signals", True)
    sink.set_property("sync", False)
    sink.set_property("drop", True)
    sink.set_property("max-buffers", 2)
    sink.connect("new-sample", lambda s: (broadcaster.push_sample(s.emit("pull-sample")), Gst.FlowReturn.OK)[1])

    for el in (q_in, enc, parse, caps, tee, q_rtsp, sink):
        pipe.add(el)
    assert q_in.link(enc) and enc.link(parse) and parse.link(caps) and caps.link(tee)
    assert tee.link(q_rtsp) and q_rtsp.link(sink)
    broadcaster.set_encoder(enc)

    if record_path:
        q_rec = Gst.ElementFactory.make("queue", f"q_rec_{name}")
        q_rec.set_property("max-size-buffers", 64)
        rec_parse = Gst.ElementFactory.make("h264parse", f"rec_parse_{name}")
        rec_caps = Gst.ElementFactory.make("capsfilter", f"rec_caps_{name}")
        rec_caps.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=avc,alignment=au"))
        mux = Gst.ElementFactory.make("mp4mux", f"rec_mux_{name}")
        mux.set_property("faststart", True)
        fsink = Gst.ElementFactory.make("filesink", f"rec_fsink_{name}")
        fsink.set_property("location", record_path)
        for el in (q_rec, rec_parse, rec_caps, mux, fsink):
            pipe.add(el)
        assert tee.link(q_rec) and q_rec.link(rec_parse) and rec_parse.link(rec_caps) and rec_caps.link(mux) and mux.link(fsink)

        rec_frame_dur = Gst.SECOND // 25
        rec_state = {"started": False, "last_pts": None, "last_dts": None, "dropped_no_pts": 0}

        def on_rec_buffer(_pad, info):
            buf = info.get_buffer()
            if buf is None:
                return Gst.PadProbeReturn.OK
            flags = buf.get_flags()
            is_header = bool(flags & Gst.BufferFlags.HEADER)
            is_delta = bool(flags & Gst.BufferFlags.DELTA_UNIT)
            pts = buf.pts
            has_pts = pts != Gst.CLOCK_TIME_NONE

            if is_header:
                return Gst.PadProbeReturn.DROP if not has_pts else Gst.PadProbeReturn.OK

            if not rec_state["started"]:
                if not has_pts:
                    rec_state["dropped_no_pts"] += 1
                    # Drop initial encoder buffers without PTS; if the encoder never attaches PTS,
                    # fall back to monotonic 25 fps timestamps starting from the next IDR frame.
                    if is_delta or rec_state["dropped_no_pts"] < 50:
                        return Gst.PadProbeReturn.DROP
                    pts = 0
                elif is_delta:
                    return Gst.PadProbeReturn.DROP
                rec_state["started"] = True
                rec_state["last_pts"] = pts
                rec_state["last_dts"] = pts
                buf.pts = pts
                buf.dts = pts
                if buf.duration == Gst.CLOCK_TIME_NONE or buf.duration == 0:
                    buf.duration = rec_frame_dur
                return Gst.PadProbeReturn.OK

            last_pts = rec_state["last_pts"]
            last_dts = rec_state["last_dts"]
            if not has_pts or pts <= last_pts:
                pts = last_pts + rec_frame_dur
            rec_state["last_pts"] = pts
            buf.pts = pts
            if buf.dts == Gst.CLOCK_TIME_NONE or buf.dts > pts or buf.dts <= last_dts:
                buf.dts = pts
            rec_state["last_dts"] = buf.dts
            if buf.duration == Gst.CLOCK_TIME_NONE or buf.duration == 0:
                buf.duration = rec_frame_dur
            return Gst.PadProbeReturn.OK

        rec_caps.get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, on_rec_buffer)
    return q_in


def resolve_inputs(args) -> tuple:
    samples_dir = _REPO_ROOT / "samples" / "videos"
    if args.inputs:
        sources = list(args.inputs)
    else:
        avail = [str(samples_dir / name) for name in DEFAULT_SAMPLES if (samples_dir / name).is_file()]
        if not avail:
            avail = sorted(str(p) for p in samples_dir.glob("*.mp4"))
        if not avail:
            raise SystemExit(f"No sample MP4 videos found under {samples_dir}; pass --inputs explicitly.")
        sources = [avail[i % len(avail)] for i in range(args.streams)]

    n = min(8, max(1, len(sources)))
    sources = sources[:n]
    prompts = []
    names = []
    for i, src in enumerate(sources):
        bn = Path(src).name if not src.startswith("rtsp://") else f"RTSP-{i + 1}"
        if args.prompts and i < len(args.prompts):
            prompts.append(args.prompts[i])
        else:
            prompts.append(SAMPLE_PROMPTS.get(bn, {}).get(args.lang, DEFAULT_PROMPT[args.lang]))
        lbl = CHANNEL_LABELS.get(bn, {}).get(args.lang)
        names.append(lbl or (bn.replace(".mp4", "")[:14]))
    return sources, prompts, names


def tile_geometry(num_streams: int, with_hud: bool):
    if with_hud:
        if num_streams == 1:
            return [(16, 14, 1620, 912)]
        if num_streams == 2:
            return [(16, 242, 810, 456), (826, 242, 810, 456)]
        if num_streams <= 4:
            coords = [(16, 14, 810, 456), (826, 14, 810, 456), (16, 470, 810, 456), (826, 470, 810, 456)]
            return coords[:num_streams]
        if num_streams <= 6:
            coords = [
                (16, 166, 540, 304), (556, 166, 540, 304), (1096, 166, 540, 304),
                (16, 470, 540, 304), (556, 470, 540, 304), (1096, 470, 540, 304),
            ]
            return coords[:num_streams]
        coords = [
            (16, 14, 540, 304), (556, 14, 540, 304), (1096, 14, 540, 304),
            (16, 318, 540, 304), (556, 318, 540, 304), (1096, 318, 540, 304),
            (286, 622, 540, 304), (826, 622, 540, 304),
        ]
        return coords[:num_streams]
    if num_streams == 1:
        return [(0, 0, 1920, 1080)]
    if num_streams == 2:
        return [(0, 270, 960, 540), (960, 270, 960, 540)]
    if num_streams <= 4:
        coords = [(0, 0, 960, 540), (960, 0, 960, 540), (0, 540, 960, 540), (960, 540, 960, 540)]
        return coords[:num_streams]
    coords = [(c * 640, r * 360, 640, 360) for r in range(3) for c in range(3)]
    return coords[:num_streams]


def main():
    ap = argparse.ArgumentParser(description="Multi-stream Qwen3-VL-4B NVR HUD Dashboard over RTSP")
    ap.add_argument("--streams", type=int, default=4, choices=[1, 2, 3, 4, 5, 6, 7, 8], help="Number of concurrent streams (default: 4)")
    ap.add_argument("--lang", default="en", choices=["en", "zh"], help="HUD and default prompt language (default: en)")
    ap.add_argument("--model", default="models", help="Model directory (default: models)")
    ap.add_argument("--window", type=float, default=10.0, help="Segment window in seconds (default: 10.0)")
    ap.add_argument("--sample-fps", type=float, default=0.5, help="VLM sampling fps (default: 0.5)")
    ap.add_argument("--max-frames", type=int, default=6, help="Max frames per window (default: 6)")
    ap.add_argument("--max-new-tokens", type=int, default=96, help="Max generated tokens per segment (default: 96)")
    ap.add_argument("--rtsp-port", type=int, default=8554, help="RTSP server port (default: 8554)")
    ap.add_argument("--device-id", type=int, default=0, help="Target NPU device ID (default: 0; 0 or 1 on dual-NPU QCS9075/IQ9)")
    ap.add_argument("--inputs", nargs="+", default=None, help="Optional input MP4 paths or rtsp:// URLs")
    ap.add_argument("--prompts", nargs="+", default=None, help="Optional per-stream custom prompts")
    ap.add_argument("--record", default="", help="Optional lossless MP4 recording path (e.g. out.mp4)")
    ap.add_argument("--no-hud", action="store_true", help="Disable side/bottom HUD and output bare 1920x1080 mosaic")
    ap.add_argument("--no-sync-delay", action="store_true", help="Disable Sync Delay pre-buffering")
    args = ap.parse_args()
    if args.device_id < 0:
        ap.error("--device-id must be >= 0")

    raise_nofile_limit(65536)
    Gst.init(None)
    hw = detect_hardware_profile()
    sources, prompts, ch_names = resolve_inputs(args)
    num_streams = len(sources)
    with_hud = not args.no_hud
    window_s = max(5.0, float(args.window))
    delay_s = 0.0 if (args.no_sync_delay or any(s.startswith("rtsp://") for s in sources)) else (window_s + 4.5)
    phase_slots = [
        0.0 if sources[i].startswith("rtsp://") else round(i * window_s / num_streams, 2)
        for i in range(num_streams)
    ]

    loop = GLib.MainLoop()
    rtsp_server = GstRtspServer.RTSPServer()
    rtsp_server.set_service(str(args.rtsp_port))
    rtsp_server.attach(None)
    broadcaster = RtspBroadcaster(rtsp_server, "/overview")

    pipe = Gst.Pipeline.new("pandora-vlm-hud-example")
    vlm = Gst.ElementFactory.make(ELEMENT_NAME, "vlm")
    if vlm is None:
        raise SystemExit(f"GStreamer element '{ELEMENT_NAME}' not found. Run: source gstreamer/setup_env.sh")
    vlm.set_property("model", str(Path(args.model).resolve()))
    vlm.set_property("device-id", int(args.device_id))
    vlm.set_property("trigger-mode", "external")
    vlm.set_property("window-seconds", window_s)
    vlm.set_property("pre-roll-seconds", min(60.0, window_s + 6.0))
    vlm.set_property("max-concurrency", max(2, num_streams))
    vlm.set_property("cooldown-seconds", 0.0)
    vlm.set_property("sample-fps", float(args.sample_fps))
    vlm.set_property("max-frames", int(args.max_frames))
    vlm.set_property("max-new-tokens", int(args.max_new_tokens))
    vlm.set_property("do-sample", True)
    vlm.set_property("temperature", 0.7)
    vlm.set_property("top-p", 0.8)
    vlm.set_property("top-k", 20)
    vlm.set_property("repetition-penalty", 1.0)
    vlm.set_property("presence-penalty", 1.5)
    pipe.add(vlm)

    comp = Gst.ElementFactory.make("qtivcomposer", "comp")
    use_qti = comp is not None
    if use_qti:
        try:
            comp.set_property("engine", "fcv")
            comp.set_property("background", 0xF4F4F9FF)
            comp.set_property("latency", 100 * Gst.MSECOND)
        except Exception:
            pass
        comp_caps_str = "video/x-raw(memory:GBM),format=NV12,width=1920,height=1080"
    else:
        comp = Gst.ElementFactory.make("compositor", "comp")
        try:
            comp.set_property("latency", 100 * Gst.MSECOND)
        except Exception:
            pass
        comp_caps_str = "video/x-raw,format=NV12,width=1920,height=1080"

    comp_caps = Gst.ElementFactory.make("capsfilter", "comp_caps")
    comp_caps.set_property("caps", Gst.Caps.from_string(comp_caps_str))
    pipe.add(comp)
    pipe.add(comp_caps)
    q_enc = make_encoder_chain(pipe, "ov", 10000000 if with_hud else 8000000, broadcaster, args.record)
    assert comp.link(comp_caps) and comp_caps.link(q_enc)

    # Per-stream state
    state_lock = threading.Lock()
    analysis_t = [0.0] * num_streams
    display_t = [0.0] * num_streams
    warmup_state = [(delay_s > 0.0 or phase_slots[i] > 0.0, delay_s + phase_slots[i], phase_slots[i]) for i in range(num_streams)]
    warmup_end_pts = [None] * num_streams
    next_trigger_t = [0.5] * num_streams
    pending_windows = [collections.deque() for _ in range(num_streams)]
    completed_segments = [collections.deque(maxlen=64) for _ in range(num_streams)]
    active_seg = [None] * num_streams
    frame_counts = [0] * num_streams
    last_frame_counts = [0] * num_streams
    last_overlay_key = [""] * num_streams
    overlay_locks = [threading.Lock() for _ in range(num_streams)]
    overlays = []
    fps_overlays = []
    feeders = []
    hud_lock = threading.Lock()
    hud_stop = threading.Event()
    hud_nv12 = {"side": None, "bot": None, "dirty": True, "last_pts": -1, "p0_mono": 0.0}
    hud_srcs = [None, None]
    hud_dur = Gst.SECOND // 2

    def maybe_push_hud(idx: int, pts_ns: int):
        if not with_hud or pts_ns == Gst.CLOCK_TIME_NONE:
            return
        now_m = time.monotonic()
        with hud_lock:
            if idx == 0:
                hud_nv12["p0_mono"] = now_m
            elif (now_m - hud_nv12["p0_mono"]) < 1.0:
                return
            if not hud_nv12["dirty"] or pts_ns <= hud_nv12["last_pts"]:
                return
            sb, bb = hud_nv12["side"], hud_nv12["bot"]
            if sb is None and bb is None:
                return
            hud_nv12["dirty"] = False
            hud_nv12["last_pts"] = pts_ns
        if sb is not None and hud_srcs[0] is not None:
            buf1 = Gst.Buffer.new_wrapped(sb)
            buf1.pts = pts_ns
            buf1.dts = pts_ns
            buf1.duration = hud_dur
            hud_srcs[0].emit("push-buffer", buf1)
        if bb is not None and hud_srcs[1] is not None:
            buf2 = Gst.Buffer.new_wrapped(bb)
            buf2.pts = pts_ns
            buf2.dts = pts_ns
            buf2.duration = hud_dur
            hud_srcs[1].emit("push-buffer", buf2)

    txt_loc = TEXTS[args.lang]

    def update_overlay(idx, exact_pt=None, is_warm_buf=None):
        ov = overlays[idx]
        with state_lock:
            if exact_pt is not None:
                display_t[idx] = exact_pt
            pt = display_t[idx]
            segs = list(completed_segments[idx])
            act = active_seg[idx]
            is_warm, warm_rem, phase_rem = warmup_state[idx]
            if is_warm_buf is not None:
                is_warm = is_warm_buf
        if is_warm:
            if phase_rem > 0.05:
                badge = f"QUEUE | +{phase_slots[idx]:.1f}s"
                body = txt_loc["queue_msg"].format(p=phase_rem, w=warm_rem)
            else:
                badge = f"SYNC {fmt_mmss(pt)} | DELAY {delay_s:.1f}s"
                body = txt_loc["sync_msg"].format(w=warm_rem)
        elif delay_s > 0.0:
            matched = next(((ts, te, tx) for ts, te, tx in reversed(segs) if ts <= pt < te), None)
            if matched:
                ts, te, tx = matched
                badge = f"PLAY {fmt_mmss(pt)} | SEG {fmt_mmss(ts)}-{fmt_mmss(te)}"
                elapsed = max(0.0, pt - ts)
                body = tx[:max(4, int(elapsed * 55))] if (elapsed < 1.2 and len(tx) > 8) else tx
            elif act is not None and act[0] <= pt < act[1]:
                ts, te, _, partial = act
                badge = f"PLAY {fmt_mmss(pt)} | SEG {fmt_mmss(ts)}-{fmt_mmss(te)}"
                body = partial or ("Analyzing..." if args.lang == "en" else "分析中...")
            else:
                badge = f"PLAY {fmt_mmss(pt)}"
                body = ""
        else:
            if act is not None:
                ts, te, st_n, partial = act
                badge = f"{st_n} {fmt_mmss(ts)}-{fmt_mmss(te)}"
                body = partial
            elif segs:
                ts, te, tx = segs[-1]
                badge = f"SEG {fmt_mmss(ts)}-{fmt_mmss(te)}"
                body = tx
            else:
                badge = "LIVE"
                body = ""
        key = f"{badge}\n{body}"
        with overlay_locks[idx]:
            if key == last_overlay_key[idx]:
                return
            last_overlay_key[idx] = key
            ov.set_property("overlay-state", badge)
            ov.set_property("overlay-text", body)

    def fire_vlm_trigger(idx, now_s):
        with state_lock:
            if active_seg[idx] is not None:
                return False
            ts = pending_windows[idx][-1][1] if pending_windows[idx] else (
                completed_segments[idx][-1][1] if completed_segments[idx] else 0.0
            )
            te = ts + window_s
            pr = prompts[idx]
        ok = vlm.emit("trigger", idx, pr)
        with state_lock:
            if ok:
                pending_windows[idx].append((ts, te))
                active_seg[idx] = (ts, te, "CAPTURING", "")
            else:
                next_trigger_t[idx] = analysis_t[idx] + 0.5
        return ok

    geoms = tile_geometry(num_streams, with_hud)

    for i, src_path in enumerate(sources):
        vsink = vlm.request_pad_simple(f"sink_{i}")
        vsrc = vlm.get_static_pad(f"src_{i}")
        ov = Gst.ElementFactory.make("pandoraoverlay", f"ov{i}")
        ov.set_property("draw-text", True)
        ov.set_property("font-size", 34 if num_streams > 4 else 26)
        ov.set_property("max-text-lines", 3)
        pipe.add(ov)
        overlays.append(ov)

        hud_fps = Gst.ElementFactory.make("textoverlay", f"fps_ov{i}")
        hud_fps.set_property("text", f"#{i + 1} · -- fps")
        hud_fps.set_property("halignment", "right")
        hud_fps.set_property("valignment", "top")
        hud_fps.set_property("shaded-background", True)
        hud_fps.set_property("font-desc", "Sans, Bold 28" if num_streams > 4 else "Sans, Bold 22")
        hud_fps.set_property("xpad", 14)
        hud_fps.set_property("ypad", 10)
        pipe.add(hud_fps)
        fps_overlays.append(hud_fps)
        assert ov.link(hud_fps)

        q_comp = Gst.ElementFactory.make("queue", f"qc{i}")
        q_comp.set_property("max-size-buffers", 12)
        q_comp.set_property("leaky", 2)
        pipe.add(q_comp)
        assert hud_fps.link(q_comp)

        cpad = comp.request_pad_simple(f"sink_{i}")
        gx, gy, gw, gh = geoms[i]
        if use_qti:
            Gst.util_set_object_arg(cpad, "position", f"<{gx}, {gy}>")
            Gst.util_set_object_arg(cpad, "dimensions", f"<{gw}, {gh}>")
        else:
            cpad.set_property("xpos", gx)
            cpad.set_property("ypos", gy)
            cpad.set_property("width", gw)
            cpad.set_property("height", gh)
        assert q_comp.get_static_pad("src").link(cpad) == Gst.PadLinkReturn.OK

        def make_ana_probe(idx):
            def cb(_pad, info):
                buf = info.get_buffer()
                if buf and buf.pts != Gst.CLOCK_TIME_NONE:
                    t_s = buf.pts / Gst.SECOND
                    should_fire = False
                    with state_lock:
                        analysis_t[idx] = t_s
                        if active_seg[idx] is None and t_s >= next_trigger_t[idx]:
                            should_fire = True
                            next_trigger_t[idx] = float("inf")
                    if should_fire:
                        GLib.idle_add(lambda s=idx, t=t_s: (fire_vlm_trigger(s, t), False)[1])
                return Gst.PadProbeReturn.OK
            return cb

        def make_disp_probe(idx):
            def cb(_pad, info):
                frame_counts[idx] += 1
                buf = info.get_buffer()
                if buf and buf.pts != Gst.CLOCK_TIME_NONE:
                    maybe_push_hud(idx, buf.pts)
                    if delay_s > 0.0 or phase_slots[idx] > 0.0:
                        with state_lock:
                            is_w = warmup_state[idx][0]
                            w_end = warmup_end_pts[idx]
                        if is_w:
                            update_overlay(idx, exact_pt=0.0, is_warm_buf=True)
                        else:
                            if w_end is None:
                                with state_lock:
                                    warmup_end_pts[idx] = buf.pts
                                    w_end = buf.pts
                            pt = max(0.0, (buf.pts - w_end) / Gst.SECOND)
                            update_overlay(idx, exact_pt=pt, is_warm_buf=False)
                    else:
                        update_overlay(idx, exact_pt=buf.pts / Gst.SECOND, is_warm_buf=False)
                return Gst.PadProbeReturn.OK
            return cb

        ov.get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, make_disp_probe(i))
        vsink.add_probe(Gst.PadProbeType.BUFFER, make_ana_probe(i))

        dec_factory = next((f for f in ("qtic2vdec", "v4l2h264dec", "avdec_h264") if Gst.ElementFactory.find(f)), "avdec_h264")
        if src_path.startswith("rtsp://"):
            rsrc = Gst.ElementFactory.make("rtspsrc", f"rsrc{i}")
            rsrc.set_property("location", src_path)
            rsrc.set_property("protocols", 4)  # TCP
            rsrc.set_property("latency", 200)
            depay = Gst.ElementFactory.make("rtph264depay", f"depay{i}")
            parse = Gst.ElementFactory.make("h264parse", f"parse{i}")
            parse.set_property("config-interval", -1)
            caps_h = Gst.ElementFactory.make("capsfilter", f"capsh{i}")
            caps_h.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
            dec = Gst.ElementFactory.make(dec_factory, f"dec{i}")
            q_ana = Gst.ElementFactory.make("queue", f"q_ana{i}")
            q_ana.set_property("max-size-buffers", 4)
            q_ov = Gst.ElementFactory.make("queue", f"q_ov{i}")
            q_ov.set_property("max-size-buffers", 4)
            for el in (rsrc, depay, parse, caps_h, dec, q_ana, q_ov):
                pipe.add(el)
            rsrc.connect("pad-added", lambda _r, pad, dp=depay: pad.link(dp.get_static_pad("sink")))
            assert depay.link(parse) and parse.link(caps_h) and caps_h.link(dec) and dec.link(q_ana)
            assert q_ana.get_static_pad("src").link(vsink) == Gst.PadLinkReturn.OK
            assert vsrc.link(q_ov.get_static_pad("sink")) == Gst.PadLinkReturn.OK
            assert q_ov.link(ov)
        else:
            asrc_ana = Gst.ElementFactory.make("appsrc", f"ana_src{i}")
            asrc_ana.set_property("is-live", True)
            asrc_ana.set_property("format", Gst.Format.TIME)
            asrc_ana.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
            p_ana = Gst.ElementFactory.make("h264parse", f"ana_p{i}")
            p_ana.set_property("config-interval", -1)
            c_ana = Gst.ElementFactory.make("capsfilter", f"ana_c{i}")
            c_ana.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
            dec_ana = Gst.ElementFactory.make(dec_factory, f"ana_dec{i}")
            q_ana = Gst.ElementFactory.make("queue", f"q_ana{i}")
            q_ana.set_property("max-size-buffers", 4)
            for el in (asrc_ana, p_ana, c_ana, dec_ana, q_ana):
                pipe.add(el)
            assert asrc_ana.link(p_ana) and p_ana.link(c_ana) and c_ana.link(dec_ana) and dec_ana.link(q_ana)
            assert q_ana.get_static_pad("src").link(vsink) == Gst.PadLinkReturn.OK

            if delay_s > 0.0 or phase_slots[i] > 0.0:
                f_ana = Gst.ElementFactory.make("fakesink", f"f_ana{i}")
                f_ana.set_property("sync", False)
                asrc_disp = Gst.ElementFactory.make("appsrc", f"disp_src{i}")
                asrc_disp.set_property("is-live", True)
                asrc_disp.set_property("format", Gst.Format.TIME)
                asrc_disp.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
                p_disp = Gst.ElementFactory.make("h264parse", f"disp_p{i}")
                p_disp.set_property("config-interval", -1)
                c_disp = Gst.ElementFactory.make("capsfilter", f"disp_c{i}")
                c_disp.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
                dec_disp = Gst.ElementFactory.make(dec_factory, f"disp_dec{i}")
                q_disp = Gst.ElementFactory.make("queue", f"q_disp{i}")
                q_disp.set_property("max-size-buffers", 4)
                for el in (f_ana, asrc_disp, p_disp, c_disp, dec_disp, q_disp):
                    pipe.add(el)
                assert vsrc.link(f_ana.get_static_pad("sink")) == Gst.PadLinkReturn.OK
                assert asrc_disp.link(p_disp) and p_disp.link(c_disp) and c_disp.link(dec_disp) and dec_disp.link(q_disp) and q_disp.link(ov)
            else:
                asrc_disp = None
                q_ov = Gst.ElementFactory.make("queue", f"q_ov{i}")
                q_ov.set_property("max-size-buffers", 4)
                pipe.add(q_ov)
                assert vsrc.link(q_ov.get_static_pad("sink")) == Gst.PadLinkReturn.OK
                assert q_ov.link(ov)

            def make_warm_cb(idx):
                def cb(is_w, w_rem, p_rem):
                    with state_lock:
                        warmup_state[idx] = (is_w, w_rem, p_rem)
                return cb

            feeders.append(DualBranchH264Feeder(
                src_path, asrc_ana, asrc_disp,
                delay_s=delay_s, phase_delay_s=phase_slots[i],
                on_warmup_state=make_warm_cb(i),
                start_frac=0.45 if i >= 4 else 0.0,
            ))

    # Optional HUD pads (sink_N: sidebar 284x926 NV12, sink_N+1: bottom 1920x154 NV12)
    hud_state = {
        "cpu": 0.0, "cores": [0.0] * hw["ncpu"],
        "memory": {"total": 16 * 1024**3, "used": 0, "worker": 0},
        "fps": [0] * num_streams, "states": ["WARMUP"] * num_streams,
        "completions": 0, "triggers_dropped": 0,
        "ch_tok": [0.0] * num_streams, "ch_ttft": [0.0] * num_streams,
        "peak_tok": 0.0, "min_ttft": 0.0,
    }
    hud_renderer = None
    hud_side_src = hud_bot_src = None

    if with_hud:
        logo_cand = _REPO_ROOT / "demo" / "gstreamer" / "static" / "logo.png"
        hud_renderer = LiveHudRenderer(
            args.lang, num_streams, ch_names, hw, window_s, args.sample_fps, args.max_frames,
            logo_path=str(logo_cand) if logo_cand.is_file() else "",
        )
        hud_side_src = Gst.ElementFactory.make("appsrc", "hud_side_src")
        hud_bot_src = Gst.ElementFactory.make("appsrc", "hud_bot_src")
        hud_srcs[0] = hud_side_src
        hud_srcs[1] = hud_bot_src
        hud_side_q = Gst.ElementFactory.make("queue", "hud_side_q")
        hud_bot_q = Gst.ElementFactory.make("queue", "hud_bot_q")
        for asrc, qel, w_, h_, pad_i, px, py in (
            (hud_side_src, hud_side_q, SIDE_W, SIDE_H, num_streams, 1636, 0),
            (hud_bot_src, hud_bot_q, BOT_W, BOT_H, num_streams + 1, 0, 926),
        ):
            asrc.set_property("is-live", True)
            asrc.set_property("format", Gst.Format.TIME)
            asrc.set_property("block", False)
            asrc.set_property("max-bytes", w_ * h_ * 3)
            asrc.set_property("caps", Gst.Caps.from_string(f"video/x-raw,format=NV12,width={w_},height={h_},framerate=0/1"))
            qel.set_property("max-size-buffers", 2)
            qel.set_property("leaky", 2)
            pipe.add(asrc)
            pipe.add(qel)
            assert asrc.link(qel)
            hpad = comp.request_pad_simple(f"sink_{pad_i}")
            if use_qti:
                Gst.util_set_object_arg(hpad, "position", f"<{px}, {py}>")
                Gst.util_set_object_arg(hpad, "dimensions", f"<{w_}, {h_}>")
            else:
                hpad.set_property("xpos", px)
                hpad.set_property("ypos", py)
                hpad.set_property("width", w_)
                hpad.set_property("height", h_)
            assert qel.get_static_pad("src").link(hpad) == Gst.PadLinkReturn.OK

    sysmon = SysMonitor()
    bus = pipe.get_bus()
    bus.add_signal_watch()

    def on_bus_msg(_bus, msg):
        t = msg.type
        if t == Gst.MessageType.ERROR:
            err, dbg = msg.parse_error()
            print(f"[ERROR] {err} ({dbg})", file=sys.stderr, flush=True)
            loop.quit()
        elif t == Gst.MessageType.EOS:
            loop.quit()
        elif t == Gst.MessageType.ELEMENT:
            st = msg.get_structure()
            if not st:
                return
            name = st.get_name()
            if name == "pandora-vlm-delta":
                sid = int(st.get_value("stream"))
                txt = st.get_value("text") or ""
                with state_lock:
                    if active_seg[sid] is not None:
                        ts, te, _, _ = active_seg[sid]
                        active_seg[sid] = (ts, te, "GENERATING", txt)
            elif name == "pandora-vlm-result":
                sid = int(st.get_value("stream"))
                txt = (st.get_value("text") or "").strip()
                raw_stats = json.loads(st.get_value("statistics") or "{}")
                inner = raw_stats.get("statistics", raw_stats)
                with state_lock:
                    if pending_windows[sid]:
                        ts, te = pending_windows[sid].popleft()
                    else:
                        te = analysis_t[sid]
                        ts = max(0.0, te - window_s)
                    completed_segments[sid].append((ts, te, txt))
                    active_seg[sid] = None
                    next_trigger_t[sid] = analysis_t[sid] + 0.1
                tok_s = float(inner.get("decode_tokens_per_second") or inner.get("tok_s") or 0.0)
                ttft = float(inner.get("finish_ttft_ms") or inner.get("lm_ttft_ms") or inner.get("ttft_ms") or 0.0)
                with hud_lock:
                    if tok_s > 0.0:
                        hud_state["ch_tok"][sid] = tok_s
                        if tok_s > hud_state["peak_tok"]:
                            hud_state["peak_tok"] = tok_s
                    if ttft > 0.0:
                        hud_state["ch_ttft"][sid] = ttft
                        if hud_state["min_ttft"] <= 0.0 or ttft < hud_state["min_ttft"]:
                            hud_state["min_ttft"] = ttft
                print(f"[Stream #{sid + 1} | {fmt_mmss(ts)}-{fmt_mmss(te)} | {tok_s:.1f} tok/s | TTFT {ttft:.0f}ms] {txt}", flush=True)

    bus.connect("message", on_bus_msg)

    last_tick_mono = [time.monotonic()]
    tick_count = [0]

    def on_tick():
        now_t = time.monotonic()
        dt = max(0.2, now_t - last_tick_mono[0])
        last_tick_mono[0] = now_t
        fps = []
        for idx in range(num_streams):
            df = frame_counts[idx] - last_frame_counts[idx]
            last_frame_counts[idx] = frame_counts[idx]
            rate = df / dt
            fps.append(round(rate))
            fps_overlays[idx].set_property("text", f"#{idx + 1} · {rate:.1f} fps")
        with state_lock:
            states = []
            for idx in range(num_streams):
                is_w, _, p_rem = warmup_state[idx]
                if is_w:
                    states.append("QUEUE" if p_rem > 0.05 else "SYNC")
                else:
                    states.append("LIVE")
        sys_data = sysmon.sample()
        comp_n = vlm.get_property("completions")
        drop_n = vlm.get_property("triggers-dropped")
        with hud_lock:
            hud_state["cpu"] = sys_data["cpu"]
            hud_state["cores"] = list(sys_data["cores"])
            hud_state["memory"] = dict(sys_data["memory"])
            hud_state["fps"] = list(fps)
            hud_state["states"] = states
            hud_state["completions"] = comp_n
            hud_state["triggers_dropped"] = drop_n
            if hud_renderer is not None:
                hud_renderer.push_history(sys_data["cpu"], sys_data["memory"]["used"] / 1024**3)
        tick_count[0] += 1
        if tick_count[0] % 10 == 0:
            print(f"[STATS] fps={fps} comp={comp_n} drop={drop_n} cpu={sys_data['cpu']:.0f}% ov_frames={broadcaster.frames}", flush=True)
        return True

    GLib.timeout_add(500, on_tick)

    if with_hud and hud_renderer is not None:
        with hud_lock:
            s0, b0 = hud_renderer.render_nv12(dict(hud_state))
        hud_nv12["side"], hud_nv12["bot"] = s0, b0

    if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
        raise SystemExit("Pipeline failed to enter PLAYING state.")

    for f in feeders:
        f.start()

    if with_hud and hud_renderer is not None:

        def hud_render_loop():
            disp_cpu = None
            disp_cores = None
            while not hud_stop.wait(0.5):
                try:
                    with hud_lock:
                        snap = {
                            **hud_state,
                            "cores": list(hud_state["cores"]),
                            "fps": list(hud_state["fps"]),
                            "states": list(hud_state["states"]),
                            "ch_tok": list(hud_state["ch_tok"]),
                            "ch_ttft": list(hud_state["ch_ttft"]),
                            "memory": dict(hud_state["memory"]),
                        }
                    tc = float(snap["cpu"])
                    tcs = [float(x) for x in snap["cores"]]
                    if disp_cpu is None or len(tcs) != len(disp_cores or []):
                        disp_cpu, disp_cores = tc, list(tcs)
                    else:
                        disp_cpu += (tc - disp_cpu) * 0.55
                        disp_cores = [c + (t - c) * 0.55 for c, t in zip(disp_cores, tcs)]
                    snap["cpu"], snap["cores"] = disp_cpu, disp_cores
                    sb, bb = hud_renderer.render_nv12(snap)
                    with hud_lock:
                        hud_nv12["side"], hud_nv12["bot"] = sb, bb
                        hud_nv12["dirty"] = True
                except Exception:
                    pass

        threading.Thread(target=hud_render_loop, daemon=True).start()

    ip = detect_board_ip()
    print(f"=== {MODEL_TITLE} {num_streams}-Stream HUD Dashboard ({args.lang.upper()}, {hw['subtitle']}) ===", flush=True)
    print(f"RTSP URL : rtsp://{ip}:{args.rtsp_port}/overview", flush=True)
    print(f"VLC / PC : ffplay -rtsp_transport tcp rtsp://{ip}:{args.rtsp_port}/overview", flush=True)
    if args.record:
        print(f"Recording: {args.record} (press Ctrl-C to finalize cleanly)", flush=True)

    stopping = [False]

    def request_stop(*_args):
        if stopping[0]:
            return
        stopping[0] = True
        if args.record:
            # Flush MP4 moov atom cleanly via EOS before quitting main loop
            for f in feeders:
                f.stop()
            hud_stop.set()
            pipe.send_event(Gst.Event.new_eos())
            GLib.timeout_add_seconds(3, lambda: (loop.quit(), False)[1])
        else:
            GLib.idle_add(loop.quit)

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    try:
        loop.run()
    finally:
        hud_stop.set()
        for f in feeders:
            f.stop()
        pipe.set_state(Gst.State.NULL)


if __name__ == "__main__":
    main()
