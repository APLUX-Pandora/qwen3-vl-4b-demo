#!/usr/bin/env python3
"""Independent GStreamer worker for the Qwen3-VL-4B Live HUD Dashboard Web Demo.

Composites 1-4 VLM-analyzed NV12 video streams + 2 live NV12 Pandora Light HUD pads
inside a single hardware qtivcomposer (engine=fcv) pipeline and serves a smooth 25 fps
1920x1080 RTSP stream (/overview) via GstRtspServer.
"""
import argparse
import collections
import json
import resource
import signal
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hud_renderer import (  # noqa: E402
    BOT_H,
    BOT_W,
    SIDE_H,
    SIDE_W,
    TEXTS,
    LiveHudRenderer,
    detect_hardware_profile,
    fmt_mmss,
)

import gi
gi.require_version("Gst", "1.0")
gi.require_version("GstRtspServer", "1.0")
from gi.repository import GLib, Gst, GstRtspServer  # noqa: E402

ELEMENT_NAME = "pandoraqwen3vl"


def raise_nofile_limit(target: int = 65536) -> None:
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        desired = min(target, hard) if hard != resource.RLIM_INFINITY else target
        if soft < desired:
            resource.setrlimit(resource.RLIMIT_NOFILE, (desired, hard))
    except Exception:
        pass


def emit_event(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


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


class RtspBroadcaster:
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

    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)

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
    def __init__(self, filepath: str, analyze_src, display_src, delay_s: float = 0.0,
                 phase_delay_s: float = 0.0, on_warmup_state=None, on_warmup_end=None,
                 start_frac: float = 0.0):
        self.filepath = filepath
        self.analyze_src = analyze_src
        self.display_src = display_src
        self.delay_s = max(0.0, float(delay_s))
        self.phase_delay_s = max(0.0, float(phase_delay_s))
        self.on_warmup_state = on_warmup_state
        self.on_warmup_end = on_warmup_end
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
                        if self.on_warmup_end:
                            self.on_warmup_end(disp_pts)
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


def tile_geometry(num_streams: int):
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


def make_encoder_chain(pipe, name: str, bitrate: int, broadcaster: RtspBroadcaster):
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
    sink = Gst.ElementFactory.make("appsink", f"sink_{name}")
    sink.set_property("emit-signals", True)
    sink.set_property("sync", False)
    sink.set_property("drop", True)
    sink.set_property("max-buffers", 2)
    sink.connect("new-sample", lambda s: (broadcaster.push_sample(s.emit("pull-sample")), Gst.FlowReturn.OK)[1])
    for el in (q_in, enc, parse, caps, sink):
        pipe.add(el)
    assert q_in.link(enc) and enc.link(parse) and parse.link(caps) and caps.link(sink)
    broadcaster.set_encoder(enc)
    return q_in


def build_and_run(cfg: dict) -> int:
    raise_nofile_limit(65536)
    Gst.init(None)

    hw = detect_hardware_profile()
    streams_cfg = cfg["streams"]
    num_streams = len(streams_cfg)
    mode = cfg.get("mode", "periodic")
    window_s = float(cfg.get("window_seconds", 10.0))
    sample_fps = float(cfg.get("sample_fps", 0.5))
    max_frames = int(cfg.get("max_frames", 6))
    max_new_tokens = int(cfg.get("max_new_tokens", 96))
    rtsp_port = int(cfg.get("rtsp_port", 8554))
    sync_delay = bool(cfg.get("sync_delay", True))
    lang_ref = [str(cfg.get("lang", "en")) if str(cfg.get("lang", "en")) in TEXTS else "en"]
    all_local = all(not s["source"].startswith("rtsp://") for s in streams_cfg)
    delay_s = (window_s + 4.5) if (sync_delay and all_local and mode == "periodic") else 0.0
    phase_slots = [round(i * window_s / num_streams, 2) for i in range(num_streams)] if (mode == "periodic" and all_local) else [0.0] * num_streams

    loop = GLib.MainLoop()
    rtsp_server = GstRtspServer.RTSPServer()
    rtsp_server.set_service(str(rtsp_port))
    rtsp_server.attach(None)
    b_ov = RtspBroadcaster(rtsp_server, "/overview")

    pipe = Gst.Pipeline.new("pandora-vlm-hud-web-demo")
    vlm = Gst.ElementFactory.make(ELEMENT_NAME, "vlm")
    if vlm is None:
        emit_event({"type": "error", "message": f"GStreamer element '{ELEMENT_NAME}' not found"})
        return 1
    vlm.set_property("model", cfg["model"])
    if cfg.get("device_id", 0):
        vlm.set_property("device-id", int(cfg["device_id"]))
    vlm.set_property("trigger-mode", "external")
    vlm.set_property("window-seconds", window_s)
    vlm.set_property("pre-roll-seconds", min(60.0, window_s + 6.0))
    vlm.set_property("cooldown-seconds", 0.0)
    vlm.set_property("attach-meta", False)
    vlm.set_property("max-concurrency", max(2, num_streams))
    vlm.set_property("sample-fps", sample_fps)
    vlm.set_property("max-frames", max_frames)
    vlm.set_property("max-new-tokens", max_new_tokens)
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
    q_enc = make_encoder_chain(pipe, "ov", 10000000, b_ov)
    assert comp.link(comp_caps) and comp_caps.link(q_enc)

    state_lock = threading.Lock()
    prompts = [s["prompt"] for s in streams_cfg]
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
    hud_render_lock = threading.Lock()
    hud_stop = threading.Event()
    hud_nv12 = {"side": None, "bot": None, "dirty": True, "last_pts": -1, "p0_mono": 0.0}
    hud_srcs = [None, None]
    hud_dur = Gst.SECOND // 2

    def maybe_push_hud(idx: int, pts_ns: int):
        if pts_ns == Gst.CLOCK_TIME_NONE:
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

    def update_overlay(idx, exact_pt=None, is_warm_buf=None):
        ov = overlays[idx]
        cur_lang = lang_ref[0]
        txt_loc = TEXTS[cur_lang]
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
                body = partial or ("Analyzing..." if cur_lang == "en" else "分析中...")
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
                badge = "IDLE" if mode == "external" else "LIVE"
                body = ""
        key = f"{badge}\n{body}"
        with overlay_locks[idx]:
            if key == last_overlay_key[idx]:
                return
            last_overlay_key[idx] = key
            ov.set_property("overlay-state", badge)
            ov.set_property("overlay-text", body)

    def fire_vlm_trigger(idx, custom_prompt=None):
        with state_lock:
            if active_seg[idx] is not None:
                return False
            pr = custom_prompt if custom_prompt else prompts[idx]
            ts = pending_windows[idx][-1][1] if pending_windows[idx] else (
                completed_segments[idx][-1][1] if completed_segments[idx] else (0.0 if mode == "periodic" else analysis_t[idx])
            )
            te = ts + window_s
        ok = vlm.emit("trigger", idx, pr)
        with state_lock:
            if ok:
                pending_windows[idx].append((ts, te))
                active_seg[idx] = (ts, te, "CAPTURING", "")
            elif mode == "periodic":
                next_trigger_t[idx] = analysis_t[idx] + 0.5
        return ok

    geoms = tile_geometry(num_streams)
    dec_factory = next((f for f in ("qtic2vdec", "v4l2h264dec", "avdec_h264") if Gst.ElementFactory.find(f)), "avdec_h264")

    for i, scfg in enumerate(streams_cfg):
        src_path = scfg["source"]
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

        qc = Gst.ElementFactory.make("queue", f"qc{i}")
        qc.set_property("max-size-buffers", 12)
        qc.set_property("leaky", 2)
        pipe.add(qc)
        assert hud_fps.link(qc)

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
        assert qc.get_static_pad("src").link(cpad) == Gst.PadLinkReturn.OK

        def make_ana_probe(idx):
            def cb(_pad, info):
                buf = info.get_buffer()
                if buf and buf.pts != Gst.CLOCK_TIME_NONE:
                    t_s = buf.pts / Gst.SECOND
                    should_fire = False
                    with state_lock:
                        analysis_t[idx] = t_s
                        if mode == "periodic" and active_seg[idx] is None and t_s >= next_trigger_t[idx]:
                            should_fire = True
                            next_trigger_t[idx] = float("inf")
                    if should_fire:
                        GLib.idle_add(lambda s=idx: (fire_vlm_trigger(s), False)[1])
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
                            w_end = warmup_end_pts[idx]
                        if w_end is None or buf.pts < w_end:
                            update_overlay(idx, exact_pt=0.0, is_warm_buf=True)
                        else:
                            pt = max(0.0, (buf.pts - w_end) / Gst.SECOND)
                            update_overlay(idx, exact_pt=pt, is_warm_buf=False)
                    else:
                        update_overlay(idx, exact_pt=buf.pts / Gst.SECOND, is_warm_buf=False)
                return Gst.PadProbeReturn.OK
            return cb

        ov.get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, make_disp_probe(i))
        vsink.add_probe(Gst.PadProbeType.BUFFER, make_ana_probe(i))

        if src_path.startswith("rtsp://"):
            rsrc = Gst.ElementFactory.make("rtspsrc", f"rsrc{i}")
            rsrc.set_property("location", src_path)
            rsrc.set_property("protocols", 4)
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

            def make_warm_end_cb(idx):
                def cb(end_pts_ns):
                    with state_lock:
                        warmup_end_pts[idx] = end_pts_ns
                return cb

            feeders.append(DualBranchH264Feeder(
                src_path, asrc_ana, asrc_disp,
                delay_s=delay_s, phase_delay_s=phase_slots[i],
                on_warmup_state=make_warm_cb(i),
                on_warmup_end=make_warm_end_cb(i) if asrc_disp is not None else None,
                start_frac=0.45 if i >= 4 else 0.0,
            ))

    # Wire live HUD NV12 pads (sink_N: sidebar, sink_N+1: bottom bar)
    ch_labels = {
        "en": [s.get("label_en") or Path(s["source"]).stem[:14] for s in streams_cfg],
        "zh": [s.get("label_zh") or Path(s["source"]).stem[:14] for s in streams_cfg],
    }
    logo_path = Path(__file__).resolve().parent / "static" / "logo.png"
    hud_renderer = LiveHudRenderer(
        lang_ref[0], num_streams, ch_labels, hw, window_s, sample_fps, max_frames,
        logo_path=str(logo_path) if logo_path.is_file() else "",
    )
    hud_state = {
        "cpu": 0.0, "cores": [0.0] * hw["ncpu"],
        "memory": {"total": 16 * 1024**3, "used": 0, "worker": 0},
        "fps": [0] * num_streams, "states": ["WARMUP"] * num_streams,
        "completions": 0, "triggers_dropped": 0,
        "ch_tok": [0.0] * num_streams, "ch_ttft": [0.0] * num_streams,
        "peak_tok": 0.0, "min_ttft": 0.0,
    }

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
            emit_event({"type": "error", "message": f"{err}", "debug": str(dbg)})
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
                emit_event({"type": "delta", "stream": sid, "text": txt})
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
                    if mode == "periodic":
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
                emit_event({
                    "type": "result",
                    "stream": sid,
                    "seg_label": f"{fmt_mmss(ts)}-{fmt_mmss(te)}",
                    "text": txt,
                    "tok_s": round(tok_s, 1),
                    "ttft_ms": round(ttft, 1),
                    "ts": time.time(),
                })

    bus.connect("message", on_bus_msg)
    last_tick_mono = [time.monotonic()]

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
            pt_list = [round(x, 1) for x in display_t]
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
            ch_tok = list(hud_state["ch_tok"])
            ch_ttft = list(hud_state["ch_ttft"])
        with hud_render_lock:
            hud_renderer.push_history(sys_data["cpu"], sys_data["memory"]["used"] / 1024**3)
        emit_event({
            "type": "stats",
            "lang": lang_ref[0],
            "fps": fps,
            "play_t": pt_list,
            "stream_states": states,
            "ch_tok": [round(x, 1) for x in ch_tok],
            "ch_ttft": [round(x, 1) for x in ch_ttft],
            "completions": comp_n,
            "triggers_dropped": drop_n,
            "outputs": {"overview": {"frames": b_ov.frames, "bytes": b_ov.bytes, "clients": b_ov.client_count()}},
            **sys_data,
        })
        return True

    GLib.timeout_add(500, on_tick)

    def stdin_loop():
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                cmd = json.loads(line)
            except Exception:
                continue
            act = cmd.get("cmd")
            if act == "stop":
                GLib.idle_add(loop.quit)
                break
            elif act == "set_lang":
                nl = str(cmd.get("lang", "en"))
                if nl in TEXTS:
                    lang_ref[0] = nl
                    with hud_render_lock:
                        hud_renderer.set_lang(nl)
                    if isinstance(cmd.get("prompts"), list):
                        with state_lock:
                            for idx, ptxt in enumerate(cmd["prompts"][:num_streams]):
                                if ptxt:
                                    prompts[idx] = str(ptxt)
            elif act == "set_prompt":
                sid = int(cmd.get("stream", 0))
                pr = str(cmd.get("prompt", "")).strip()
                if 0 <= sid < num_streams and pr:
                    with state_lock:
                        prompts[sid] = pr
                    GLib.idle_add(lambda s=sid, p=pr: (vlm.emit("set-stream-prompt", s, p), False)[1])
            elif act == "trigger":
                sid = int(cmd.get("stream", 0))
                pr = str(cmd.get("prompt", "")).strip() or None
                if 0 <= sid < num_streams:
                    GLib.idle_add(lambda s=sid, p=pr: (fire_vlm_trigger(s, p), False)[1])

    with hud_render_lock:
        s0, b0 = hud_renderer.render_nv12(dict(hud_state))
    with hud_lock:
        hud_nv12["side"], hud_nv12["bot"] = s0, b0

    if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
        emit_event({"type": "error", "message": "Pipeline failed to enter PLAYING state"})
        return 1

    for f in feeders:
        f.start()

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
                with hud_render_lock:
                    sb, bb = hud_renderer.render_nv12(snap)
                with hud_lock:
                    hud_nv12["side"], hud_nv12["bot"] = sb, bb
                    hud_nv12["dirty"] = True
            except Exception:
                pass

    threading.Thread(target=hud_render_loop, daemon=True).start()
    threading.Thread(target=stdin_loop, daemon=True).start()

    signal.signal(signal.SIGTERM, lambda *_: GLib.idle_add(loop.quit))
    signal.signal(signal.SIGINT, lambda *_: GLib.idle_add(loop.quit))
    emit_event({"type": "ready", "rtsp_port": rtsp_port, "mount": "/overview", "hw": hw})
    try:
        loop.run()
    finally:
        hud_stop.set()
        for f in feeders:
            f.stop()
        pipe.set_state(Gst.State.NULL)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    args = ap.parse_args()
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    sys.exit(build_and_run(cfg))


if __name__ == "__main__":
    main()
