#!/usr/bin/env python3
"""GStreamer VLM RTSP worker for Qwen3-VL-4B (pandoraqwen3vl + pandoraoverlay + GstRtspServer).

Publishes two crisp HD RTSP streams (idr-interval=25, cached IDR + force_key_unit for instant VLC lock):
  - rtsp://<host>:<port>/overview  all 1..4 streams composed in hardware (8 Mbps)
  - rtsp://<host>:<port>/zoom      the dynamically selected stream normalized to 1920x1080 (6 Mbps)
    (for 1 stream, /overview, /zoom, and /live share one native-resolution 6 Mbps encoder)

Supports two modes (1..4 streams each, single OS process via pandora-runtime v1.2.0 QNN Broker):
  1. mode="periodic":
       - PTS-exact gapless windowing (00:00-00:05 -> 00:05-00:10 -> 00:10-00:15, zero skipped seconds)
       - Optional compressed H.264 sync delay D = window + 2.0 + 1.5*(K-1) (~1-2 MB/stream)
       - Streaming subtitle rendering on video overlay + real-time delta events
  2. mode="yolo_trigger":
       - Single-process pandorayolov5 (yolov5s w8a8, class-id=0) + pandoraqwen3vl
       - Per-stream independent YOLO presence state machine (empty -> IDLE 0% NPU, person -> wake VLM)
       - Draws BOTH green YOLO person boxes AND streaming VLM subtitles + dual timestamps
"""
import argparse
import collections
import json
import os
import signal
import sys
import threading
import time
import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstRtspServer", "1.0")
gi.require_version("GstVideo", "1.0")
from gi.repository import Gst, GstRtspServer, GstVideo, GLib

ELEMENT_NAME = "pandoraqwen3vl"
MODEL_TITLE = "Qwen3-VL-4B"
DEFAULT_WINDOW = 8.0
DEFAULT_YOLO_WINDOW = 8.0


def emit_event(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def fmt_mmss(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60:02d}:{s % 60:02d}"


def _is_h264_idr(data: bytes) -> bool:
    i = 0
    n = len(data)
    while i < n - 4:
        pos = data.find(bytes([0, 0, 1]), i)
        if pos < 0 or pos + 3 >= n:
            break
        if (data[pos + 3] & 0x1F) == 5:
            return True
        i = pos + 3
    return False


class SystemMonitor:
    """CPU load per core since the previous call, and system + worker RSS memory, from /proc."""

    def __init__(self):
        self.last = self._read_cpu()

    @staticmethod
    def _read_cpu():
        cores = []
        try:
            with open("/proc/stat") as f:
                for line in f:
                    if line.startswith("cpu"):
                        v = [int(x) for x in line.split()[1:8]]
                        cores.append((sum(v), v[3] + v[4]))
        except OSError:
            pass
        return cores

    def sample(self):
        now = self._read_cpu()
        if len(now) == len(self.last) and now:
            loads = [
                round(100 * ((t1 - t0) - (i1 - i0)) / (t1 - t0)) if t1 > t0 else 0
                for (t0, i0), (t1, i1) in zip(self.last, now)
            ]
        else:
            loads = [0]
        self.last = now
        mem = {}
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    key, value = line.split(":", 1)
                    mem[key] = int(value.split()[0]) * 1024
        except OSError:
            pass
        rss = 0
        try:
            with open("/proc/self/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        rss = int(line.split()[1]) * 1024
                        break
        except OSError:
            pass
        total = mem.get("MemTotal", 1)
        avail = mem.get("MemAvailable", 0)
        return {
            "cpu": loads[0] if loads else 0,
            "cores": loads[1:] if len(loads) > 1 else [],
            "memory": {"total": total, "used": max(0, total - avail), "worker": rss},
        }


class RtspBroadcaster(GstRtspServer.RTSPMediaFactory):
    """Pushes encoded H.264 AUs to all connected RTSP clients with instant late-join IDR lock and smooth monotonic PTS."""

    def __init__(self, mount: str):
        super().__init__()
        self.mount = mount
        self._encoder = None
        self.set_shared(True)
        self.set_launch(
            "( appsrc name=rtsp_src is-live=true format=time do-timestamp=false "
            "caps=video/x-h264,stream-format=byte-stream,alignment=au "
            "! h264parse config-interval=-1 ! rtph264pay name=pay0 pt=96 config-interval=1 )"
        )
        self._lock = threading.Lock()
        self._clients = []  # [appsrc, got_key, base_pts_ns, last_out_pts_ns]
        self._last_idr = None
        self.frames = 0
        self.bytes = 0

    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)

    def force_keyframe(self):
        if self._encoder is not None:
            ev = GstVideo.video_event_new_upstream_force_key_unit(Gst.CLOCK_TIME_NONE, True, 0)
            self._encoder.get_static_pad("src").send_event(ev)

    def do_configure(self, rtsp_media):
        src = rtsp_media.get_element().get_child_by_name("rtsp_src")
        if src is None:
            return
        entry = [src, False, None, -1, threading.Lock()]
        with self._lock:
            cached = self._last_idr
        # Push cached IDR and initialize entry state BEFORE registering in self._clients
        # so live push_buffer() can never race ahead of the cached IDR.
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
                if entry in self._clients:
                    self._clients.remove(entry)

        rtsp_media.connect("unprepared", on_unprepared)

    def push_buffer(self, gst_buf):
        ok, mi = gst_buf.map(Gst.MapFlags.READ)
        if not ok:
            return
        try:
            payload = bytes(mi.data)
        finally:
            gst_buf.unmap(mi)
        self.frames += 1
        self.bytes += len(payload)
        in_pts = gst_buf.pts if gst_buf.pts != Gst.CLOCK_TIME_NONE else None
        frame_dur = Gst.SECOND // 25
        is_idr = (not bool(gst_buf.has_flags(Gst.BufferFlags.DELTA_UNIT))) or _is_h264_idr(payload)
        with self._lock:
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
                        # First live frame after cached IDR at pts=0: anchor base so this frame lands at +40ms
                        entry[2] = max(0, in_pts - frame_dur)
                        base_pts = entry[2]
                    if base_pts is not None and in_pts is not None and in_pts >= base_pts:
                        cand = in_pts - base_pts
                        # Enforce smooth strictly-increasing PTS (prevent duplicate 0.01ms timestamps or jitter bursts)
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
    """Loops a local H.264 MP4 cleanly into an immediate analysis appsrc AND an optional delayed display appsrc."""

    def __init__(self, filepath: str, analysis_appsrc, display_appsrc=None, delay_seconds: float = 0.0,
                 on_analysis_tick=None, on_display_tick=None, on_warmup_end=None, phase_delay_s: float = 0.0):
        self.filepath = filepath
        self.analysis_appsrc = analysis_appsrc
        self.display_appsrc = display_appsrc
        self.delay_seconds = max(0.0, float(delay_seconds))
        self.phase_delay_s = max(0.0, float(phase_delay_s))
        self.on_analysis_tick = on_analysis_tick
        self.on_display_tick = on_display_tick
        self.on_warmup_end = on_warmup_end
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
        if not all((p, fsrc, demux, parse, capsf, sink)):
            raise RuntimeError("Failed to construct GStreamer H.264 demux pipeline")

        fsrc.set_property("location", self.filepath)
        parse.set_property("config-interval", -1)
        capsf.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
        sink.set_property("sync", False)
        sink.set_property("emit-signals", False)
        for el in (fsrc, demux, parse, capsf, sink):
            p.add(el)
        if not (fsrc.link(demux) and parse.link(capsf) and capsf.link(sink)):
            p.set_state(Gst.State.NULL)
            raise RuntimeError(f"Failed to link demux pipeline for {self.filepath}")

        found_h264 = [False]
        non_h264_caps = []

        def on_pad_added(_d, pad):
            caps = pad.get_current_caps() or pad.query_caps(None)
            cstr = caps.to_string() if caps else ""
            if "video/x-h264" in cstr:
                sp = parse.get_static_pad("sink")
                if not sp.is_linked() and pad.link(sp) == Gst.PadLinkReturn.OK:
                    found_h264[0] = True
            elif cstr.startswith("video/"):
                non_h264_caps.append(cstr)

        demux.connect("pad-added", on_pad_added)
        bus = p.get_bus()
        pkts = []
        try:
            ret = p.set_state(Gst.State.PLAYING)
            if ret == Gst.StateChangeReturn.FAILURE:
                raise RuntimeError(f"Failed to open video file (not a valid H.264 MP4): {self.filepath}")
            deadline = time.monotonic() + 15.0
            empty_pulls = 0
            while True:
                msg = bus.pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS)
                if msg is not None:
                    if msg.type == Gst.MessageType.ERROR:
                        err, dbg = msg.parse_error()
                        raise RuntimeError(f"Demux error for {os.path.basename(self.filepath)} (requires H.264 MP4): {err}")
                    if msg.type == Gst.MessageType.EOS:
                        break
                if time.monotonic() > deadline:
                    raise RuntimeError(f"Timed out demuxing {os.path.basename(self.filepath)} (corrupt or non-H.264 MP4)")
                sample = sink.emit("try-pull-sample", int(0.5 * Gst.SECOND))
                if sample is None:
                    if sink.get_property("eos"):
                        break
                    empty_pulls += 1
                    if non_h264_caps and not found_h264[0]:
                        raise RuntimeError(
                            f"Unsupported video codec in {os.path.basename(self.filepath)} "
                            f"(only H.264 MP4 is supported; found {non_h264_caps[0].split(',')[0]})"
                        )
                    if empty_pulls >= 6:
                        raise RuntimeError(
                            f"No H.264 frames decoded from {os.path.basename(self.filepath)} "
                            f"(corrupt or non-H.264 MP4)"
                        )
                    continue
                empty_pulls = 0
                buf = sample.get_buffer()
                is_delta = bool(buf.has_flags(Gst.BufferFlags.DELTA_UNIT))
                dur = buf.duration if buf.duration != Gst.CLOCK_TIME_NONE and buf.duration > 0 else Gst.SECOND // 25
                pts_off = 0
                if buf.pts != Gst.CLOCK_TIME_NONE and buf.dts != Gst.CLOCK_TIME_NONE:
                    diff = int(buf.pts) - int(buf.dts)
                    if 0 <= diff < 2 * Gst.SECOND:
                        pts_off = diff
                ok, mi = buf.map(Gst.MapFlags.READ)
                if ok:
                    pkts.append((bytes(mi.data), is_delta, dur, pts_off))
                    buf.unmap(mi)
        finally:
            p.set_state(Gst.State.NULL)
        self._packets = pkts

    def start(self):
        self._demux_all()
        if not self._packets:
            raise RuntimeError(f"No H.264 packets in {self.filepath}")
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        for src in (self.analysis_appsrc, self.display_appsrc):
            if src is not None:
                try:
                    src.emit("end-of-stream")
                except Exception:
                    pass
        if self._thread:
            self._thread.join(timeout=2.0)

    def _push(self, appsrc, data, is_delta, dts_ns, dur_ns, pts_off_ns=0):
        buf = Gst.Buffer.new_allocate(None, len(data), None)
        buf.fill(0, data)
        buf.pts = dts_ns + pts_off_ns
        buf.dts = dts_ns
        buf.duration = dur_ns
        if is_delta:
            buf.set_flags(Gst.BufferFlags.DELTA_UNIT)
        return appsrc.emit("push-buffer", buf)

    def _loop(self):
        pts_ns = 0
        disp_pts_ns = 0
        wall_t0 = time.monotonic()
        idx = 0
        n = len(self._packets)
        delay_q = collections.deque()
        disp_started = False
        warmup_end_pts_ns = 0
        start_media_t = 0.0
        first_idr = next((p[0] for p in self._packets if not p[1]), self._packets[0][0])
        last_warmup_push = 0.0

        # Phase stagger: hold analysis start by phase_delay_s while keeping display warmup alive
        # so multi-stream NPU finish/decode calls never collide on the same wall-clock second.
        if self.phase_delay_s > 0.0:
            total_disp_wait = self.delay_seconds + self.phase_delay_s
            while not self._stop.is_set():
                now = time.monotonic()
                elapsed_phase = now - wall_t0
                if elapsed_phase >= self.phase_delay_s:
                    break
                if self.display_appsrc is not None and (now - last_warmup_push) >= 0.2:
                    last_warmup_push = now
                    warmup_dur = Gst.SECOND // 5
                    self._push(self.display_appsrc, first_idr, False, disp_pts_ns, warmup_dur, 0)
                    disp_pts_ns += warmup_dur
                    if self.on_display_tick:
                        rem = max(0.0, total_disp_wait - elapsed_phase)
                        phase_rem = max(0.0, self.phase_delay_s - elapsed_phase)
                        self.on_display_tick(0.0, True, rem, phase_rem)
                if self._stop.wait(0.05):
                    return

        t0 = time.monotonic()

        while not self._stop.is_set():
            data, is_delta, dur, pts_off = self._packets[idx]
            idx = (idx + 1) % n
            media_t = pts_ns / 1e9

            target_t = t0 + media_t
            now = time.monotonic()
            if target_t > now:
                if self._stop.wait(target_t - now):
                    break
                now = time.monotonic()

            if self.analysis_appsrc is not None:
                ret = self._push(self.analysis_appsrc, data, is_delta, pts_ns, dur, pts_off)
                if ret != Gst.FlowReturn.OK:
                    break
                if self.on_analysis_tick:
                    self.on_analysis_tick(media_t)

            if self.display_appsrc is not None:
                if self.delay_seconds > 0.0:
                    delay_q.append((now + self.delay_seconds, data, is_delta, dur, pts_off, media_t))
                    pushed_real = False
                    while delay_q and now >= delay_q[0][0]:
                        _, d_data, d_delta, d_dur, d_pts_off, d_media_t = delay_q.popleft()
                        if not disp_started:
                            if d_delta:
                                continue
                            disp_started = True
                            warmup_end_pts_ns = disp_pts_ns
                            start_media_t = d_media_t
                            if self.on_warmup_end:
                                self.on_warmup_end(warmup_end_pts_ns, start_media_t)
                        real_dts_ns = warmup_end_pts_ns + int(round((d_media_t - start_media_t) * 1e9))
                        self._push(self.display_appsrc, d_data, d_delta, real_dts_ns, d_dur, d_pts_off)
                        disp_pts_ns = real_dts_ns + d_dur
                        pushed_real = True
                        if self.on_display_tick:
                            self.on_display_tick(d_media_t, False, 0.0, 0.0)
                    if not disp_started and not pushed_real and (now - last_warmup_push) >= 0.2:
                        last_warmup_push = now
                        warmup_dur = Gst.SECOND // 5
                        self._push(self.display_appsrc, first_idr, False, disp_pts_ns, warmup_dur, 0)
                        disp_pts_ns += warmup_dur
                        if self.on_display_tick:
                            rem = max(0.0, self.delay_seconds - (now - t0))
                            self.on_display_tick(0.0, True, rem, 0.0)
                else:
                    if not disp_started:
                        disp_started = True
                        warmup_end_pts_ns = disp_pts_ns
                        start_media_t = media_t
                        if self.on_warmup_end:
                            self.on_warmup_end(warmup_end_pts_ns, start_media_t)
                    real_dts_ns = warmup_end_pts_ns + pts_ns
                    self._push(self.display_appsrc, data, is_delta, real_dts_ns, dur, pts_off)
                    disp_pts_ns = real_dts_ns + dur
                    if self.on_display_tick:
                        self.on_display_tick(media_t, False, 0.0, 0.0)

            pts_ns += dur


class RtspH264Feeder:
    """Pulls live H.264 AUs from an rtsp:// URL into immediate analysis appsrc + optional delayed display appsrc."""

    def __init__(self, url: str, analysis_appsrc, display_appsrc=None, delay_seconds: float = 0.0,
                 on_analysis_tick=None, on_display_tick=None, on_warmup_end=None):
        self.url = url
        self.analysis_appsrc = analysis_appsrc
        self.display_appsrc = display_appsrc
        self.delay_seconds = max(0.0, float(delay_seconds))
        self.on_analysis_tick = on_analysis_tick
        self.on_display_tick = on_display_tick
        self.on_warmup_end = on_warmup_end
        self._stop = threading.Event()
        self._thread = None
        self._in_pipe = None

    def start(self):
        self._in_pipe = Gst.parse_launch(
            f'rtspsrc location="{self.url}" protocols=tcp latency=200 ! rtph264depay '
            f'! h264parse config-interval=-1 ! video/x-h264,stream-format=byte-stream,alignment=au '
            f'! appsink name=s sync=false emit-signals=false max-buffers=4 drop=true'
        )
        self._in_pipe.set_state(Gst.State.PLAYING)
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._in_pipe is not None:
            try:
                self._in_pipe.set_state(Gst.State.NULL)
            except Exception:
                pass
        for src in (self.analysis_appsrc, self.display_appsrc):
            if src is not None:
                try:
                    src.emit("end-of-stream")
                except Exception:
                    pass
        if self._thread:
            self._thread.join(timeout=2.0)

    def _push(self, appsrc, data, is_delta, pts_ns, dur_ns):
        buf = Gst.Buffer.new_allocate(None, len(data), None)
        buf.fill(0, data)
        buf.pts = pts_ns
        buf.dts = pts_ns
        buf.duration = dur_ns
        if is_delta:
            buf.set_flags(Gst.BufferFlags.DELTA_UNIT)
        return appsrc.emit("push-buffer", buf)

    def _loop(self):
        sink = self._in_pipe.get_by_name("s")
        t0 = None
        disp_pts_ns = 0
        delay_q = collections.deque()
        disp_started = False
        warmup_end_pts_ns = 0
        start_media_t = 0.0
        first_idr = None
        last_warmup_push = 0.0
        while not self._stop.is_set():
            sample = sink.emit("try-pull-sample", Gst.SECOND // 2)
            if sample is None:
                continue
            buf = sample.get_buffer()
            is_delta = bool(buf.has_flags(Gst.BufferFlags.DELTA_UNIT))
            dur = buf.duration if buf.duration != Gst.CLOCK_TIME_NONE and buf.duration > 0 else Gst.SECOND // 25
            ok, mi = buf.map(Gst.MapFlags.READ)
            if not ok:
                continue
            data = bytes(mi.data)
            buf.unmap(mi)
            now = time.monotonic()
            if t0 is None:
                t0 = now
            media_t = now - t0
            pts_ns = int(media_t * 1e9)
            if first_idr is None and not is_delta:
                first_idr = data
            if self.analysis_appsrc is not None:
                if self._push(self.analysis_appsrc, data, is_delta, pts_ns, dur) != Gst.FlowReturn.OK:
                    break
                if self.on_analysis_tick:
                    self.on_analysis_tick(media_t)
            if self.display_appsrc is not None:
                if self.delay_seconds > 0.0:
                    delay_q.append((now + self.delay_seconds, data, is_delta, dur, media_t))
                    pushed = False
                    while delay_q and now >= delay_q[0][0]:
                        _, d_data, d_delta, d_dur, d_media_t = delay_q.popleft()
                        if not disp_started:
                            if d_delta:
                                continue
                            disp_started = True
                            warmup_end_pts_ns = disp_pts_ns
                            start_media_t = d_media_t
                            if self.on_warmup_end:
                                self.on_warmup_end(warmup_end_pts_ns, start_media_t)
                        real_pts_ns = warmup_end_pts_ns + int(round((d_media_t - start_media_t) * 1e9))
                        self._push(self.display_appsrc, d_data, d_delta, real_pts_ns, d_dur)
                        disp_pts_ns = real_pts_ns + d_dur
                        pushed = True
                        if self.on_display_tick:
                            self.on_display_tick(d_media_t, False)
                    if not disp_started and not pushed and first_idr is not None and (now - last_warmup_push) >= 0.2:
                        last_warmup_push = now
                        warmup_dur = Gst.SECOND // 5
                        self._push(self.display_appsrc, first_idr, False, disp_pts_ns, warmup_dur)
                        disp_pts_ns += warmup_dur
                        if self.on_display_tick:
                            self.on_display_tick(0.0, True, max(0.0, self.delay_seconds - media_t))
                else:
                    self._push(self.display_appsrc, data, is_delta, pts_ns, dur)
                    if self.on_display_tick:
                        self.on_display_tick(media_t, False)


def make_feeder(source: str, analysis_appsrc, display_appsrc=None, delay_seconds: float = 0.0,
                on_analysis_tick=None, on_display_tick=None, on_warmup_end=None, phase_delay_s: float = 0.0):
    if source.startswith("rtsp://"):
        return RtspH264Feeder(source, analysis_appsrc, display_appsrc, delay_seconds, on_analysis_tick, on_display_tick, on_warmup_end)
    return DualBranchH264Feeder(source, analysis_appsrc, display_appsrc, delay_seconds, on_analysis_tick, on_display_tick, on_warmup_end, phase_delay_s=phase_delay_s)


def _pick_h264_dec() -> str:
    return next((f for f in ("qtic2vdec", "v4l2h264dec", "avdec_h264") if Gst.ElementFactory.find(f)), "avdec_h264")


def _pick_h264_enc() -> str:
    return next((f for f in ("qtic2venc", "v4l2h264enc", "x264enc") if Gst.ElementFactory.find(f)), "x264enc")


def _link_h264_dec(pipe, dec, dst, tag: str):
    if dec.get_factory().get_name() == "v4l2h264dec":
        # Pin linear NV12 so v4l2h264dec never falls back to compressed NV12_Q08C
        # when downstream colorimetry differs across streams (e.g. bt601 vs bt709).
        cf = Gst.ElementFactory.make("capsfilter", f"dec_nv12_{tag}")
        cf.set_property("caps", Gst.Caps.from_string("video/x-raw,format=NV12"))
        pipe.add(cf)
        assert dec.link(cf) and cf.link(dst)
    else:
        assert dec.link(dst)


def make_encoder_chain(pipe, suffix, bitrate, broadcaster):
    q = Gst.ElementFactory.make("queue", f"q_enc_{suffix}")
    q.set_property("max-size-buffers", 8)
    enc = Gst.ElementFactory.make("qtic2venc", f"enc_{suffix}")
    if enc is not None:
        enc.set_property("control-rate", 2)
        enc.set_property("target-bitrate", bitrate)
        enc.set_property("idr-interval", 25)      # 1 IDR/sec for razor-sharp HD; late-join locks via cached IDR + force_key_unit
        try:
            enc.set_property("b-frames", 0)       # Zero encoder B-frames for smooth low-latency RTSP playback
        except Exception:
            pass
    elif Gst.ElementFactory.find("v4l2h264enc"):
        enc = Gst.ElementFactory.make("v4l2h264enc", f"enc_{suffix}")
        try:
            enc.set_property("extra-controls", Gst.Structure.new_from_string(f"controls,video_bitrate={bitrate}"))
        except Exception:
            pass
        # Keep v4l2h264enc's V4L2 sink pool private so upstream compositor/videoscale
        # cannot hold outstanding V4L2 buffers across the queue during pool activation.
        def _block_alloc_query(_pad, info):
            qry = info.get_query()
            if qry is not None and qry.type == Gst.QueryType.ALLOCATION:
                return Gst.PadProbeReturn.HANDLED
            return Gst.PadProbeReturn.OK
        q.get_static_pad("sink").add_probe(Gst.PadProbeType.QUERY_DOWNSTREAM, _block_alloc_query)
    else:
        enc = Gst.ElementFactory.make("x264enc", f"enc_{suffix}")
        enc.set_property("tune", "zerolatency")
        enc.set_property("bitrate", bitrate // 1000)
        enc.set_property("key-int-max", 25)
        enc.set_property("bframes", 0)
    p = Gst.ElementFactory.make("h264parse", f"p_enc_{suffix}")
    p.set_property("config-interval", -1)
    c = Gst.ElementFactory.make("capsfilter", f"c_enc_{suffix}")
    c.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
    s = Gst.ElementFactory.make("appsink", f"s_enc_{suffix}")
    s.set_property("emit-signals", True)
    s.set_property("sync", False)
    s.set_property("max-buffers", 6)
    s.set_property("drop", True)
    broadcaster._encoder = enc
    s.connect("new-sample", lambda sink: (broadcaster.push_buffer(sink.emit("pull-sample").get_buffer()), Gst.FlowReturn.OK)[1])
    for e in (q, enc, p, c, s):
        pipe.add(e)
    assert q.link(enc) and enc.link(p) and p.link(c) and c.link(s)
    return q


def build_and_run(cfg):
    Gst.init(None)
    sysmon = SystemMonitor()

    mode = cfg.get("mode", "periodic")
    streams = cfg["streams"]
    num_streams = len(streams)
    assert 1 <= num_streams <= 4, "Supports 1 to 4 streams"
    rtsp_port = int(cfg.get("rtsp_port", 8554))
    window_s = float(cfg.get("window_seconds", DEFAULT_YOLO_WINDOW if mode == "yolo_trigger" else DEFAULT_WINDOW))
    max_tokens = max(16, min(512, int(cfg.get("max_new_tokens", 128))))
    sync_delay_on = bool(cfg.get("sync_delay", True)) and (mode == "periodic")
    phase_slots = [
        round(i * (window_s / num_streams), 2)
        if (mode == "periodic" and num_streams > 1 and not sc["source"].startswith("rtsp://"))
        else 0.0
        for i, sc in enumerate(streams)
    ]
    has_live_rtsp = any(sc["source"].startswith("rtsp://") for sc in streams)
    if sync_delay_on:
        delay_base = 3.0
        delay_per = 2.0 if has_live_rtsp else 0.5
        delay_s = round(window_s + delay_base + delay_per * (num_streams - 1), 1)
    else:
        delay_s = 0.0

    rtsp_server = GstRtspServer.RTSPServer.new()
    rtsp_server.set_address("0.0.0.0")
    rtsp_server.set_service(str(rtsp_port))
    mounts = rtsp_server.get_mount_points()

    b_ov = RtspBroadcaster("overview")
    b_zm = RtspBroadcaster("zoom") if num_streams > 1 else b_ov
    mounts.add_factory("/overview", b_ov)
    mounts.add_factory("/zoom", b_zm)
    if num_streams == 1:
        mounts.add_factory("/live", b_ov)
    rtsp_server.attach(None)

    pipe = Gst.Pipeline.new("pandora-vlm-gst-demo")
    vlm = Gst.ElementFactory.make(ELEMENT_NAME, "vlm")
    assert vlm is not None, f"Element {ELEMENT_NAME} not found"
    vlm.set_property("model", cfg["model"])
    vlm.set_property("max-concurrency", max(1, num_streams))
    vlm.set_property("trigger-mode", "external")
    # Generous CPU pre-roll (clamped to 60s plugin cap) absorbs multi-stream NPU queues with ZERO skipped seconds.
    pre_roll_s = min(60.0, max(0.0, float(cfg.get(
        "pre_roll_seconds",
        max(window_s * 1.6, 8.0) if mode == "periodic" else 0.5,
    ))))
    vlm.set_property("window-seconds", window_s)
    vlm.set_property("pre-roll-seconds", pre_roll_s)
    vlm.set_property("max-new-tokens", max_tokens)
    vlm.set_property("do-sample", True)
    vlm.set_property("temperature", 0.7)
    vlm.set_property("top-p", 0.8)
    vlm.set_property("top-k", 20)
    vlm.set_property("repetition-penalty", 1.0)
    vlm.set_property("presence-penalty", 1.5)
    vlm.set_property("cooldown-seconds", 0.0)
    vlm.set_property("attach-meta", False)
    vlm.set_property("post-messages", True)
    vaff = cfg.get("video_affinity") or "default"
    if vaff:
        vlm.set_property("video-affinity", vaff)
    sfps = max(0.2, min(10.0, float(cfg.get("sample_fps", 1.5))))
    mframes = max(2, min(64, int(cfg.get("max_frames", 16))))
    vlm.set_property("sample-fps", sfps)
    vlm.set_property("max-frames", mframes)
    vlm_param_desc = f"fps={sfps:g}, max_frames={mframes}, tok={max_tokens}, cpu={vaff}"
    pipe.add(vlm)

    state_lock = threading.Lock()
    prompts = [sc.get("prompt", "") for sc in streams]
    analysis_t = [0.0] * num_streams
    display_t = [0.0] * num_streams
    warmup_state = [
        (sync_delay_on or phase_slots[i] > 0.0,
         (delay_s + phase_slots[i]) if sync_delay_on else phase_slots[i],
         phase_slots[i])
        for i in range(num_streams)
    ]
    warmup_end_pts = [None] * num_streams
    warmup_start_media = [0.0] * num_streams
    next_trigger_t = [0.2] * num_streams
    grid_seg_start = [0.0] * num_streams
    grid_started = [False] * num_streams
    pending_windows = [collections.deque() for _ in range(num_streams)]
    completed_segments = [collections.deque(maxlen=64) for _ in range(num_streams)]
    active_seg = [None] * num_streams
    last_done_mono = [0.0] * num_streams
    frame_counts = [0] * num_streams
    last_frame_counts = [0] * num_streams
    last_overlay_key = [""] * num_streams
    overlay_locks = [threading.Lock() for _ in range(num_streams)]
    overlays = []
    huds = []
    feeders = []

    # Per-stream YOLO presence state machines
    yolo_present = [False] * num_streams
    yolo_streak = [0] * num_streams
    yolo_empty_since = [None] * num_streams
    yolo_objects = [0] * num_streams

    dec_name = _pick_h264_dec()
    enc_name = _pick_h264_enc()
    use_qti_comp = Gst.ElementFactory.find("qtivcomposer") is not None
    use_v4l2_enc = enc_name == "v4l2h264enc"

    # Output layout: sharp 8 Mbps /overview (compositor) + dynamic 6 Mbps /zoom (input-selector + 1080p normalizer)
    if num_streams == 1:
        ov_w, ov_h, tile_w, tile_h, cols = 1920, 1080, 1920, 1080, 1
    elif num_streams == 2:
        # Align 2-stream height to 16-pixel macroblocks (544) for v4l2h264enc
        ov_h_2 = 540 if (use_qti_comp and not use_v4l2_enc) else 544
        ov_w, ov_h, tile_w, tile_h, cols = 1920, ov_h_2, 960, ov_h_2, 2
    else:
        ov_w, ov_h, tile_w, tile_h, cols = 1920, 1080, 960, 540, 2

    comp = None
    zoom_sel = None
    zoom_pads = []
    zoom_idx = 0
    if num_streams > 1:
        comp = Gst.ElementFactory.make("qtivcomposer", "comp")
        if comp is not None:
            try:
                comp.set_property("engine", "fcv")
            except Exception:
                pass
        else:
            comp = Gst.ElementFactory.make("compositor", "comp")
        comp_caps = Gst.ElementFactory.make("capsfilter", "comp_caps")
        if comp.get_factory().get_name() == "qtivcomposer":
            comp_caps_str = f"video/x-raw(memory:GBM),format=NV12,width={ov_w},height={ov_h}"
        elif use_v4l2_enc:
            comp_caps_str = (
                f"video/x-raw,format=NV12,width={ov_w},height={ov_h},"
                "framerate=25/1,pixel-aspect-ratio=1/1,interlace-mode=progressive,colorimetry=bt709"
            )
        else:
            comp_caps_str = f"video/x-raw,format=NV12,width={ov_w},height={ov_h}"
        comp_caps.set_property("caps", Gst.Caps.from_string(comp_caps_str))
        pipe.add(comp); pipe.add(comp_caps)
        q_ov_enc = make_encoder_chain(pipe, "ov", 8000000, b_ov)
        assert comp.link(comp_caps) and comp_caps.link(q_ov_enc)

        # Dynamic Zoom: input-selector -> normalizer -> 6 Mbps H.264 encoder
        zoom_sel = Gst.ElementFactory.make("input-selector", "zoom_sel")
        zoom_sel.set_property("sync-streams", False)
        zoom_norm = Gst.ElementFactory.make("videoscale", "zoom_norm")
        zoom_norm.set_property("method", 0)
        zoom_caps = Gst.ElementFactory.make("capsfilter", "zoom_caps")
        if use_v4l2_enc:
            # Fix full static caps across stream switches so v4l2h264enc never renegotiates mid-stream
            zoom_rate = Gst.ElementFactory.make("videorate", "zoom_rate")
            zoom_rate.set_property("skip-to-first", True)
            zoom_rate.set_property("max-duplication-time", 100_000_000)
            zoom_conv = Gst.ElementFactory.make("videoconvert", "zoom_conv")
            zoom_caps.set_property(
                "caps",
                Gst.Caps.from_string(
                    "video/x-raw,format=NV12,width=1920,height=1080,"
                    "framerate=25/1,pixel-aspect-ratio=1/1,interlace-mode=progressive,colorimetry=bt709"
                ),
            )
            for e in (zoom_sel, zoom_rate, zoom_conv, zoom_norm, zoom_caps):
                pipe.add(e)
            q_zm_enc = make_encoder_chain(pipe, "zm", 6000000, b_zm)
            assert (
                zoom_sel.link(zoom_rate)
                and zoom_rate.link(zoom_conv)
                and zoom_conv.link(zoom_norm)
                and zoom_norm.link(zoom_caps)
                and zoom_caps.link(q_zm_enc)
            )
        else:
            zoom_caps.set_property("caps", Gst.Caps.from_string("video/x-raw,format=NV12,width=1920,height=1080"))
            pipe.add(zoom_sel); pipe.add(zoom_norm); pipe.add(zoom_caps)
            q_zm_enc = make_encoder_chain(pipe, "zm", 6000000, b_zm)
            assert zoom_sel.link(zoom_norm) and zoom_norm.link(zoom_caps) and zoom_caps.link(q_zm_enc)

    def link_to_outputs(ov_el, i):
        # Top-right FPS HUD per stream (matches yolov5-demo style)
        hud = Gst.ElementFactory.make("textoverlay", f"hud{i}")
        if hud is not None:
            hud.set_property("text", f"#{i + 1} · -- fps")
            hud.set_property("halignment", "right")
            hud.set_property("valignment", "top")
            hud.set_property("shaded-background", True)
            hud.set_property("font-desc", "Sans, Bold 22")
            hud.set_property("xpad", 14)
            hud.set_property("ypad", 10)
            pipe.add(hud)
            assert ov_el.link(hud)
            out_el = hud
            huds.append(hud)
        else:
            out_el = ov_el
            huds.append(None)

        if num_streams == 1:
            q_enc = make_encoder_chain(pipe, "live0", 6000000, b_ov)
            assert out_el.link(q_enc)
        else:
            tee = Gst.ElementFactory.make("tee", f"tee{i}")
            qc = Gst.ElementFactory.make("queue", f"qc{i}"); qc.set_property("max-size-buffers", 12); qc.set_property("leaky", 2)
            qz = Gst.ElementFactory.make("queue", f"qz{i}"); qz.set_property("max-size-buffers", 12); qz.set_property("leaky", 2)
            pipe.add(tee); pipe.add(qc); pipe.add(qz)
            if use_v4l2_enc:
                vc = Gst.ElementFactory.make("videoconvert", f"vc{i}")
                # Do not advertise downstream bt709 preference back to v4l2h264dec,
                # otherwise bt601 streams fail negotiation and fall back to NV12_Q08C.
                _nv12_any = Gst.Caps.from_string("video/x-raw,format=NV12")
                def _vc_sink_query(pad, parent, query, _caps=_nv12_any):
                    if query.type == Gst.QueryType.CAPS:
                        flt = query.parse_caps()
                        query.set_caps_result(_caps.intersect(flt) if flt else _caps.copy())
                        return True
                    return pad.query_default(parent, query)
                vc.get_static_pad("sink").set_query_function_full(_vc_sink_query)
                vc_caps = Gst.ElementFactory.make("capsfilter", f"vc_caps{i}")
                vc_caps.set_property("caps", Gst.Caps.from_string("video/x-raw,format=NV12,colorimetry=bt709"))
                pipe.add(vc)
                pipe.add(vc_caps)
                assert out_el.link(vc) and vc.link(vc_caps) and vc_caps.link(tee)
            else:
                assert out_el.link(tee)
            assert tee.link(qc) and tee.link(qz)
            cpad = comp.request_pad_simple(f"sink_{i}")
            col, row = i % cols, i // cols
            if comp.get_factory().get_name() == "qtivcomposer":
                Gst.util_set_object_arg(cpad, "position", f"<{col * tile_w}, {row * tile_h}>")
                Gst.util_set_object_arg(cpad, "dimensions", f"<{tile_w}, {tile_h}>")
            else:
                cpad.set_property("xpos", col * tile_w)
                cpad.set_property("ypos", row * tile_h)
                cpad.set_property("width", tile_w)
                cpad.set_property("height", tile_h)
            assert qc.get_static_pad("src").link(cpad) == Gst.PadLinkReturn.OK
            zpad = zoom_sel.request_pad_simple(f"sink_{i}")
            assert qz.get_static_pad("src").link(zpad) == Gst.PadLinkReturn.OK
            zoom_pads.append(zpad)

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
                if delay_s > 0.0:
                    body = f"Staggered start in {phase_rem:.0f}s · Sync playback in {warm_rem:.0f}s..."
                else:
                    body = f"Staggered start in {phase_rem:.0f}s (slot #{idx + 1}/{num_streams}, avoiding NPU contention)..."
            else:
                badge = f"SYNC {fmt_mmss(pt)} | DELAY {delay_s:.1f}s"
                body = f"Pre-buffering {warm_rem:.0f}s so subtitles align with playback..."
        elif delay_s > 0.0:
            # Strict frame-exact match: ONLY display the segment [ts, te) that actually covers this frame's PTS!
            matched = None
            for ts, te, txt in reversed(segs):
                if ts <= pt < te:
                    matched = (ts, te, txt)
                    break
            if matched:
                ts, te, txt = matched
                badge = f"PLAY {fmt_mmss(pt)} | SEG {fmt_mmss(ts)}-{fmt_mmss(te)}"
                elapsed = max(0.0, pt - ts)
                if elapsed < 1.2 and len(txt) > 8:
                    chars = max(4, int(elapsed * 55))
                    body = txt[:chars]
                else:
                    body = txt
            elif act is not None and act[0] <= pt < act[1]:
                ts, te, _, partial = act
                badge = f"PLAY {fmt_mmss(pt)} | SEG {fmt_mmss(ts)}-{fmt_mmss(te)}"
                body = partial if partial else "Analyzing segment..."
            else:
                w_s = int(pt // window_s) * window_s
                w_e = w_s + window_s
                badge = f"PLAY {fmt_mmss(pt)} | SEG {fmt_mmss(w_s)}-{fmt_mmss(w_e)}"
                body = "Analyzing segment..."
        else:
            if act is not None:
                ts, te, st_lbl, partial = act
                badge = f"{st_lbl} {fmt_mmss(pt)} | SEG {fmt_mmss(ts)}-{fmt_mmss(te)}"
                if partial:
                    body = partial
                elif segs:
                    body = segs[-1][2]
                else:
                    body = "Analyzing..."
            elif segs:
                ts, te, txt = segs[-1]
                if mode == "yolo_trigger" and (pt - te) > 12.0:
                    badge = f"IDLE {fmt_mmss(pt)}"
                    body = "No person detected · VLM sleeping (0% NPU)"
                else:
                    badge = f"LIVE {fmt_mmss(pt)} | SEG {fmt_mmss(ts)}-{fmt_mmss(te)}"
                    body = txt
            else:
                badge = f"IDLE {fmt_mmss(pt)}"
                body = "No person detected · VLM sleeping (0% NPU)" if mode == "yolo_trigger" else "Waiting for first segment..."

        key = badge + "\x00" + body
        with overlay_locks[idx]:
            if key != last_overlay_key[idx]:
                last_overlay_key[idx] = key
                ov.set_property("overlay-state", badge)
                ov.set_property("overlay-text", body)

    def fire_vlm_trigger(idx, t_now, custom_prompt=""):
        with state_lock:
            pr = custom_prompt if custom_prompt else prompts[idx]
            if mode == "periodic":
                if not grid_started[idx]:
                    t_start = 0.0
                    t_end = window_s
                elif (t_now - grid_seg_start[idx]) <= pre_roll_s:
                    # PTS-exact gapless continuation matching vlm_core.cpp!
                    t_start = grid_seg_start[idx]
                    t_end = t_start + window_s
                else:
                    t_start = t_now
                    t_end = t_start + window_s
            else:
                t_start = t_now
                t_end = t_start + window_s
        ok = vlm.emit("trigger", idx, pr)
        if ok:
            with state_lock:
                if mode == "periodic":
                    grid_started[idx] = True
                    grid_seg_start[idx] = t_end
                pending_windows[idx].append((t_start, t_end))
                active_seg[idx] = (t_start, t_end, "CAPTURING", "")
        return ok

    pipeline_lines = []
    if mode == "yolo_trigger":
        yolo_el = Gst.ElementFactory.make("pandorayolov5", "yolo")
        assert yolo_el is not None, "pandorayolov5 not found; include yolov5-demo plugins in GST_PLUGIN_PATH"
        yolo_el.set_property("model", cfg["yolo_model"])
        yolo_el.set_property("precision", cfg.get("yolo_precision", "w8a8"))
        yolo_el.set_property("class-id", 0)
        yolo_el.set_property("score-threshold", float(cfg.get("yolo_score", 0.45)))
        yolo_el.set_property("analysis-fps", 5.0)
        yolo_el.set_property("attach-meta", True)
        yolo_el.set_property("post-messages", True)
        pipe.add(yolo_el)

        for i, scfg in enumerate(streams):
            asrc = Gst.ElementFactory.make("appsrc", f"asrc{i}")
            asrc.set_property("is-live", True)
            asrc.set_property("format", Gst.Format.TIME)
            asrc.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
            parse = Gst.ElementFactory.make("h264parse", f"parse{i}")
            parse.set_property("config-interval", -1)
            caps_h = Gst.ElementFactory.make("capsfilter", f"capsh{i}")
            caps_h.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
            dec = Gst.ElementFactory.make(_pick_h264_dec(), f"dec{i}")
            q1 = Gst.ElementFactory.make("queue", f"q1_{i}"); q1.set_property("max-size-buffers", 2)
            q2 = Gst.ElementFactory.make("queue", f"q2_{i}"); q2.set_property("max-size-buffers", 2)
            q3 = Gst.ElementFactory.make("queue", f"q3_{i}"); q3.set_property("max-size-buffers", 2)

            ov = Gst.ElementFactory.make("pandoraoverlay", f"ov{i}")
            ov.set_property("draw-boxes", True)
            ov.set_property("draw-text", True)
            ov.set_property("font-size", 26)
            ov.set_property("max-text-lines", 3)
            overlays.append(ov)

            for e in (asrc, parse, caps_h, dec, q1, q2, q3, ov):
                pipe.add(e)
            assert asrc.link(parse) and parse.link(caps_h)
            vsink = vlm.request_pad_simple(f"sink_{i}")
            vsrc = vlm.get_static_pad(f"src_{i}")
            ysink = yolo_el.request_pad_simple(f"sink_{i}")
            ysrc = yolo_el.get_static_pad(f"src_{i}")
            assert caps_h.link(dec)
            _link_h264_dec(pipe, dec, q1, f"yolo{i}")
            assert q1.get_static_pad("src").link(ysink) == Gst.PadLinkReturn.OK
            assert ysrc.link(q2.get_static_pad("sink")) == Gst.PadLinkReturn.OK
            assert q2.get_static_pad("src").link(vsink) == Gst.PadLinkReturn.OK
            assert vsrc.link(q3.get_static_pad("sink")) == Gst.PadLinkReturn.OK
            assert q3.link(ov)

            link_to_outputs(ov, i)
            pipeline_lines.append(
                f"[Stream {i+1}: {os.path.basename(scfg['source'])}] h264 -> {dec_name} -> "
                f"pandorayolov5.sink_{i} (yolov5s w8a8) -> {ELEMENT_NAME}.sink_{i} ({window_s:g}s, {vlm_param_desc}) -> pandoraoverlay (boxes+text)"
            )

            def make_yprobe(idx):
                def _p(_pad, info):
                    frame_counts[idx] += 1
                    buf = info.get_buffer()
                    exact_pt = (buf.pts / 1e9) if (buf is not None and buf.pts != Gst.CLOCK_TIME_NONE) else None
                    update_overlay(idx, exact_pt=exact_pt)
                    return Gst.PadProbeReturn.OK
                return _p
            ov.get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, make_yprobe(i))

            def make_ytick(idx):
                def _cb(t_s):
                    with state_lock:
                        analysis_t[idx] = t_s
                return _cb
            feeders.append(make_feeder(scfg["source"], asrc, display_appsrc=None, delay_seconds=0.0, on_analysis_tick=make_ytick(i)))
    else:
        for i, scfg in enumerate(streams):
            asrc_ana = Gst.ElementFactory.make("appsrc", f"ana_src{i}")
            asrc_ana.set_property("is-live", True)
            asrc_ana.set_property("format", Gst.Format.TIME)
            asrc_ana.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
            p_ana = Gst.ElementFactory.make("h264parse", f"ana_p{i}")
            p_ana.set_property("config-interval", -1)
            c_ana = Gst.ElementFactory.make("capsfilter", f"ana_c{i}")
            c_ana.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
            q_ana = Gst.ElementFactory.make("queue", f"ana_q{i}"); q_ana.set_property("max-size-buffers", 2)
            pipe.add(asrc_ana); pipe.add(p_ana); pipe.add(c_ana); pipe.add(q_ana)
            assert asrc_ana.link(p_ana) and p_ana.link(c_ana)

            ov = Gst.ElementFactory.make("pandoraoverlay", f"ov{i}")
            ov.set_property("draw-text", True)
            ov.set_property("font-size", 26)
            ov.set_property("max-text-lines", 3)
            pipe.add(ov)
            overlays.append(ov)

            vsink = vlm.request_pad_simple(f"sink_{i}")
            vsrc = vlm.get_static_pad(f"src_{i}")

            phase_s = phase_slots[i]
            use_dual_branch = (delay_s > 0.0) or (phase_s > 0.0)
            if use_dual_branch:
                f_ana = Gst.ElementFactory.make("fakesink", f"ana_fake{i}")
                f_ana.set_property("sync", False)
                pipe.add(f_ana)
                dec_ana = Gst.ElementFactory.make(_pick_h264_dec(), f"ana_dec{i}")
                pipe.add(dec_ana)
                assert c_ana.link(dec_ana)
                _link_h264_dec(pipe, dec_ana, q_ana, f"ana{i}")
                assert q_ana.get_static_pad("src").link(vsink) == Gst.PadLinkReturn.OK
                assert vsrc.link(f_ana.get_static_pad("sink")) == Gst.PadLinkReturn.OK

                asrc_disp = Gst.ElementFactory.make("appsrc", f"disp_src{i}")
                asrc_disp.set_property("is-live", True)
                asrc_disp.set_property("format", Gst.Format.TIME)
                asrc_disp.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
                p_disp = Gst.ElementFactory.make("h264parse", f"disp_p{i}")
                p_disp.set_property("config-interval", -1)
                c_disp = Gst.ElementFactory.make("capsfilter", f"disp_c{i}")
                c_disp.set_property("caps", Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
                dec_disp = Gst.ElementFactory.make(_pick_h264_dec(), f"disp_dec{i}")
                q_disp = Gst.ElementFactory.make("queue", f"disp_q{i}"); q_disp.set_property("max-size-buffers", 2)
                for e in (asrc_disp, p_disp, c_disp, dec_disp, q_disp):
                    pipe.add(e)
                assert asrc_disp.link(p_disp) and p_disp.link(c_disp) and c_disp.link(dec_disp)
                _link_h264_dec(pipe, dec_disp, q_disp, f"disp{i}")
                assert q_disp.link(ov)
                phase_tag = f"+{phase_s:g}s" if phase_s > 0.0 else "0s"
                pipeline_lines.append(
                    f"[Stream {i+1}: {os.path.basename(scfg['source'])}] "
                    f"Analyze({phase_tag}, win={window_s:g}s, preroll={pre_roll_s:g}s, {vlm_param_desc}): h264 -> {dec_name} -> {ELEMENT_NAME}.sink_{i} | "
                    f"Display(H.264 delay {delay_s:.1f}s, exact ov.sink PTS): h264 -> {dec_name} -> pandoraoverlay"
                )
            else:
                asrc_disp = None
                dec = Gst.ElementFactory.make(_pick_h264_dec(), f"dec{i}")
                q_ov = Gst.ElementFactory.make("queue", f"q_ov{i}"); q_ov.set_property("max-size-buffers", 2)
                pipe.add(dec); pipe.add(q_ov)
                assert c_ana.link(dec)
                _link_h264_dec(pipe, dec, q_ana, f"live{i}")
                assert q_ana.get_static_pad("src").link(vsink) == Gst.PadLinkReturn.OK
                assert vsrc.link(q_ov.get_static_pad("sink")) == Gst.PadLinkReturn.OK
                assert q_ov.link(ov)
                pipeline_lines.append(
                    f"[Stream {i+1}: {os.path.basename(scfg['source'])}] "
                    f"Live(0s, win={window_s:g}s, {vlm_param_desc}): h264 -> {ELEMENT_NAME}.sink_{i} -> pandoraoverlay"
                )

            def make_probe(idx, dual):
                def _p(_pad, info):
                    frame_counts[idx] += 1
                    buf = info.get_buffer()
                    exact_pt = None
                    is_warm_buf = None
                    if buf is not None and buf.pts != Gst.CLOCK_TIME_NONE:
                        if dual:
                            with state_lock:
                                we = warmup_end_pts[idx]
                                sm = warmup_start_media[idx]
                            if we is None or buf.pts < we:
                                is_warm_buf = True
                                exact_pt = 0.0
                            else:
                                is_warm_buf = False
                                exact_pt = sm + (buf.pts - we) / 1e9
                        else:
                            exact_pt = buf.pts / 1e9
                    update_overlay(idx, exact_pt=exact_pt, is_warm_buf=is_warm_buf)
                    return Gst.PadProbeReturn.OK
                return _p
            ov.get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, make_probe(i, use_dual_branch))
            link_to_outputs(ov, i)

            def make_ana_cb(idx):
                def _cb(t_s):
                    should_fire = False
                    with state_lock:
                        analysis_t[idx] = t_s
                        if active_seg[idx] is None and t_s >= next_trigger_t[idx]:
                            next_trigger_t[idx] = t_s + 0.15
                            should_fire = True
                    if should_fire:
                        GLib.idle_add(lambda s=idx, ts=t_s: (fire_vlm_trigger(s, ts), False)[1])
                return _cb

            def make_disp_cb(idx):
                def _cb(_t_s, is_warm=False, rem=0.0, phase_rem=0.0):
                    with state_lock:
                        warmup_state[idx] = (is_warm, rem, phase_rem)
                return _cb

            def make_warm_end_cb(idx):
                def _cb(we_ns, sm_s):
                    with state_lock:
                        warmup_end_pts[idx] = we_ns
                        warmup_start_media[idx] = sm_s
                return _cb

            feeders.append(make_feeder(
                scfg["source"], asrc_ana, display_appsrc=asrc_disp, delay_seconds=delay_s,
                on_analysis_tick=make_ana_cb(i),
                on_display_tick=make_disp_cb(i) if asrc_disp else None,
                on_warmup_end=make_warm_end_cb(i) if asrc_disp else None,
                phase_delay_s=phase_s,
            ))

    if num_streams > 1:
        comp_name = comp.get_factory().get_name()
        pipeline_lines.append(
            f"Outputs: {comp_name} ({ov_w}x{ov_h}) -> {enc_name} (8Mbps) -> RTSP /overview  |  "
            f"input-selector -> zoom_norm (1920x1080) -> {enc_name} (6Mbps) -> RTSP /zoom"
        )
    else:
        pipeline_lines.append(f"Output: {enc_name} (6Mbps) -> RTSP /overview (/zoom, /live)")

    pipeline_text = "\n".join(pipeline_lines)

    if zoom_sel and zoom_pads:
        zoom_sel.set_property("active-pad", zoom_pads[0])

    loop = GLib.MainLoop()
    bus = pipe.get_bus()
    bus.add_signal_watch()

    def on_bus_msg(_bus, msg):
        if msg.type == Gst.MessageType.ERROR:
            err, dbg = msg.parse_error()
            emit_event({"type": "error", "message": str(err), "debug": dbg})
            loop.quit()
        elif msg.type == Gst.MessageType.ELEMENT:
            st = msg.get_structure()
            if not st:
                return
            name = st.get_name()
            if name == "pandora-detections" and mode == "yolo_trigger":
                sid = int(st.get_value("stream") or 0)
                if not 0 <= sid < num_streams:
                    return
                cnt = int(st.get_value("count") or 0)
                yolo_objects[sid] = cnt
                now = time.monotonic()
                if cnt > 0:
                    yolo_streak[sid] += 1
                    yolo_empty_since[sid] = None
                    if not yolo_present[sid] and yolo_streak[sid] >= 2:
                        yolo_present[sid] = True
                        with state_lock:
                            ts = analysis_t[sid]
                            is_busy = active_seg[sid] is not None
                        ok = False if is_busy else fire_vlm_trigger(sid, ts)
                        emit_event({"type": "yolo", "stream": sid, "state": "present", "count": cnt, "t": round(ts, 1), "t_label": fmt_mmss(ts), "triggered": ok})
                    elif yolo_present[sid]:
                        with state_lock:
                            ts = analysis_t[sid]
                            is_busy = active_seg[sid] is not None
                            since_done = now - last_done_mono[sid]
                        if not is_busy and since_done >= 1.0:
                            ok = fire_vlm_trigger(sid, ts)
                            if ok:
                                emit_event({"type": "yolo", "stream": sid, "state": "retrigger", "count": cnt, "t": round(ts, 1), "t_label": fmt_mmss(ts), "triggered": True})
                else:
                    yolo_streak[sid] = 0
                    if yolo_present[sid]:
                        if yolo_empty_since[sid] is None:
                            yolo_empty_since[sid] = now
                        elif (now - yolo_empty_since[sid]) >= 2.0:
                            yolo_present[sid] = False
                            yolo_empty_since[sid] = None
                            with state_lock:
                                ts = analysis_t[sid]
                            emit_event({"type": "yolo", "stream": sid, "state": "absent", "count": 0, "t": round(ts, 1), "t_label": fmt_mmss(ts)})
            elif name == "pandora-vlm-delta":
                sid = int(st.get_value("stream"))
                txt = st.get_value("text") or ""
                seg_lbl = ""
                with state_lock:
                    if active_seg[sid] is not None:
                        ts, te, _, _ = active_seg[sid]
                        active_seg[sid] = (ts, te, "GENERATING", txt)
                        seg_lbl = f"{fmt_mmss(ts)}-{fmt_mmss(te)}"
                if delay_s <= 0.0:
                    update_overlay(sid)
                emit_event({"type": "delta", "stream": sid, "seq": st.get_value("seq"), "seg_label": seg_lbl, "text": txt})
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
                    last_done_mono[sid] = time.monotonic()
                    next_trigger_t[sid] = analysis_t[sid] + 0.1
                if delay_s <= 0.0:
                    update_overlay(sid)
                emit_event({
                    "type": "result",
                    "stream": sid,
                    "seq": st.get_value("seq"),
                    "seg_start": round(ts, 1),
                    "seg_end": round(te, 1),
                    "seg_label": f"{fmt_mmss(ts)}-{fmt_mmss(te)}",
                    "prompt": st.get_value("prompt"),
                    "text": txt,
                    "statistics": inner,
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
            if idx < len(huds) and huds[idx] is not None:
                huds[idx].set_property("text", f"#{idx + 1} · {rate:.1f} fps")
        with state_lock:
            pt_list = [round(x, 1) for x in display_t]
            at_list = [round(x, 1) for x in analysis_t]
            states = [
                active_seg[i][2] if active_seg[i] is not None else (
                    "WARMUP" if (delay_s > 0.0 and warmup_state[i][0]) else (
                        "IDLE" if (mode == "yolo_trigger" and not yolo_present[i]) else "LIVE"
                    )
                )
                for i in range(num_streams)
            ]
        sys_data = sysmon.sample()
        emit_event({
            "type": "stats",
            "fps": fps,
            "frames": list(frame_counts),
            "play_t": pt_list,
            "analysis_t": at_list,
            "stream_states": states,
            "delay_s": delay_s,
            "overview_size": [ov_w, ov_h],
            "zoom": zoom_idx,
            "outputs": {
                "overview": {"frames": b_ov.frames, "bytes": b_ov.bytes, "clients": b_ov.client_count()},
                "zoom": {"frames": b_zm.frames, "bytes": b_zm.bytes, "clients": b_zm.client_count()},
            },
            "clients": b_ov.client_count() + (b_zm.client_count() if b_zm is not b_ov else 0),
            "triggers_accepted": vlm.get_property("triggers-accepted"),
            "triggers_dropped": vlm.get_property("triggers-dropped"),
            "completions": vlm.get_property("completions"),
            "yolo_present_list": list(yolo_present) if mode == "yolo_trigger" else None,
            "yolo_objects_list": list(yolo_objects) if mode == "yolo_trigger" else None,
            "yolo_present": any(yolo_present) if mode == "yolo_trigger" else None,
            "yolo_objects": sum(yolo_objects) if mode == "yolo_trigger" else 0,
            "pipeline": pipeline_text,
            **sys_data,
        })
        return True

    GLib.timeout_add_seconds(1, on_tick)

    def stdin_loop():
        nonlocal zoom_idx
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
            elif act == "trigger":
                sid = int(cmd.get("stream", 0))
                pr = str(cmd.get("prompt", ""))
                if 0 <= sid < num_streams:
                    with state_lock:
                        ts = analysis_t[sid]
                    GLib.idle_add(lambda s=sid, t=ts, p=pr: (fire_vlm_trigger(s, t, p), False)[1])
            elif act == "set_prompt":
                sid = int(cmd.get("stream", 0))
                pr = str(cmd.get("prompt", ""))
                with state_lock:
                    if 0 <= sid < len(prompts):
                        prompts[sid] = pr
                GLib.idle_add(lambda s=sid, p=pr: (vlm.emit("set-stream-prompt", s, p), False)[1])
            elif act == "set_zoom" and zoom_sel and zoom_pads:
                sid = max(0, min(len(zoom_pads) - 1, int(cmd.get("stream", 0))))
                zoom_idx = sid

                def _switch(s=sid):
                    zoom_sel.set_property("active-pad", zoom_pads[s])
                    b_zm.force_keyframe()
                    return False

                GLib.idle_add(_switch)

    ret = pipe.set_state(Gst.State.PLAYING)
    if ret == Gst.StateChangeReturn.FAILURE:
        emit_event({"type": "error", "message": "Pipeline failed to enter PLAYING state"})
        return 1

    started_feeders = []
    try:
        for f in feeders:
            f.start()
            started_feeders.append(f)
    except Exception as exc:
        for f in started_feeders:
            f.stop()
        pipe.set_state(Gst.State.NULL)
        emit_event({"type": "error", "message": str(exc)})
        return 1

    threading.Thread(target=stdin_loop, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: GLib.idle_add(loop.quit))
    signal.signal(signal.SIGINT, lambda *_: GLib.idle_add(loop.quit))

    emit_event({
        "type": "ready",
        "mode": mode,
        "rtsp_port": rtsp_port,
        "num_streams": num_streams,
        "overview_size": [ov_w, ov_h],
        "window_seconds": window_s,
        "delay_s": delay_s,
        "pipeline": pipeline_text,
    })

    try:
        loop.run()
    finally:
        for f in feeders:
            f.stop()
        pipe.set_state(Gst.State.NULL)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    args = ap.parse_args()
    with open(args.config) as f:
        cfg = json.load(f)
    sys.exit(build_and_run(cfg))


if __name__ == "__main__":
    main()
