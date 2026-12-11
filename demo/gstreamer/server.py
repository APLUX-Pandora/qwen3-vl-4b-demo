#!/usr/bin/env python3
"""Pandora Qwen3-VL-4B GStreamer Web Demo server (stdlib HTTP + SSE, zero extra deps).

VLM-first design — both Periodic and YOLO Trigger modes support 1..4 streams with independent
native-resolution HD RTSP outputs (/stream1../stream4), real-time SSE token streaming, and
scrollable per-stream segment logs.
"""
import argparse
import atexit
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
DEMO_ROOT = ROOT.parents[1]
STATIC_DIR = ROOT / "static"
SAMPLES_DIR = DEMO_ROOT / "samples" / "videos"
WORKER_SCRIPT = ROOT / "worker.py"

MODEL_TITLE = "Qwen3-VL-4B"
SHORT_TITLE = "Qwen3-VL"
ELEMENT_NAME = "pandoraqwen3vl"
DEFAULT_WINDOW = 8.0
DEFAULT_YOLO_WINDOW = 8.0
WINDOW_OPTIONS = [5, 8, 10]
DELAY_BASE = 3.0
DELAY_PER_STREAM = 0.5
VIDEO_PREPROCESS = {
    "mode": "frames",
    "label": "Frame Sampling",
    "defaults": {
        "sample_fps": 1.5,
        "max_frames": 16,
        "max_new_tokens": 128,
    },
    "options": {
        "sample_fps": [0.5, 1.0, 1.5, 2.0, 3.0],
        "max_frames": [4, 6, 8, 12, 16, 24, 32],
        "max_new_tokens": [64, 96, 128, 192],
    },
}
DEFAULT_PROMPTS = {
    "en": "In one short sentence (under 20 words), describe only what the people are doing right now without static background details.",
    "zh": "用一句30字以内的自然中文描述画面中人物此刻正在做的具体动作，不要描述静态背景。",
}
DEFAULT_PROMPT = DEFAULT_PROMPTS["en"]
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
MAX_STREAMS = 4
MAX_UPLOAD_BYTES = 64 * 1024 * 1024
SOCS = {603: "qcs8550", 702: "qcs8625", 675: "qcs8275", 676: "qcs9075", 497: "qcs6490", 498: "qcs6490"}


def detect_soc():
    try:
        soc_id = int(Path("/sys/devices/soc0/soc_id").read_text().strip())
        return SOCS.get(soc_id, "qcs8550")
    except (OSError, ValueError):
        return "qcs8550"


def default_video_affinity(soc: str) -> str:
    """Select optimal CPU affinity for video preprocessing off the NPU model cores (pandora-runtime >= 1.1.0)."""
    # Qwen3-VL frame resize/convert
    return {"qcs8625": "2,3,4,5,6,7", "qcs8550": "0,1,2,3,4,5"}.get(soc, "default")


def find_yolo_setup(explicit_path):
    soc = detect_soc()
    candidates = []
    if explicit_path:
        p = Path(explicit_path)
        candidates.extend([p, p / "yolov5s"])
    if os.environ.get("PANDORA_YOLO_MODEL"):
        p = Path(os.environ["PANDORA_YOLO_MODEL"])
        candidates.extend([p, p / "yolov5s"])
    for base in (DEMO_ROOT / "models", DEMO_ROOT.parent / "yolov5" / "models"):
        candidates.append(base / "yolov5s")

    model_dir = None
    for c in candidates:
        if (c / "model.json").is_file() and (c / soc / "w8a8" / "yolov5s.bin.aidem").is_file():
            model_dir = str(c.resolve())
            break

    has_plugin = False
    try:
        res = subprocess.run(
            ["gst-inspect-1.0", "pandorayolov5"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
        )
        has_plugin = res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        has_plugin = False

    if model_dir and has_plugin:
        return {"available": True, "model": model_dir, "precision": "w8a8", "soc": soc, "reason": None}
    reasons = []
    if not has_plugin:
        reasons.append("pandorayolov5 plugin not in GST_PLUGIN_PATH")
    if not model_dir:
        reasons.append(f"yolov5s w8a8 model not found for {soc}")
    return {
        "available": False,
        "model": model_dir or "",
        "precision": "w8a8",
        "soc": soc,
        "reason": "; ".join(reasons) + ". Install APLUX-Pandora/YOLOv5 (yolov5s w8a8) and set YOLO_ROOT.",
    }


def list_samples():
    if not SAMPLES_DIR.is_dir():
        return []
    return sorted(p.name for p in SAMPLES_DIR.glob("*.mp4") if not p.name.startswith("."))


class WorkerManager:
    def __init__(self, model_path, rtsp_port, video_affinity, yolo_info):
        self.model_path = str(Path(model_path).resolve())
        self.rtsp_port = int(rtsp_port)
        self.video_affinity = video_affinity
        self.yolo_info = yolo_info
        self.work_dir = Path(tempfile.mkdtemp(prefix="pandora-vlm-gst-"))
        self.uploads = {}
        self.lock = threading.Lock()
        self.sse_lock = threading.Lock()
        self.sse_clients = []  # list of queue.Queue
        self.proc = None
        self.cfg_path = None
        self.reset_state()
        atexit.register(self.close)

    def subscribe_sse(self):
        q = queue.Queue(maxsize=256)
        with self.sse_lock:
            self.sse_clients.append(q)
        return q

    def unsubscribe_sse(self, q):
        with self.sse_lock:
            if q in self.sse_clients:
                self.sse_clients.remove(q)

    def broadcast_sse(self, payload_dict):
        msg = "data: " + json.dumps(payload_dict, ensure_ascii=False) + "\n\n"
        with self.sse_lock:
            clients = list(self.sse_clients)
        for q in clients:
            try:
                q.put_nowait(msg)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(msg)
                except Exception:
                    pass

    def reset_state(self):
        self.state = "idle"
        self.error = None
        self.mode = "periodic"
        self.window_seconds = DEFAULT_WINDOW
        self.delay_s = 0.0
        self.sync_delay = True
        self.zoom = 0
        self.overview_size = [1920, 540]
        self.outputs = {
            "overview": {"frames": 0, "bytes": 0, "clients": 0},
            "zoom": {"frames": 0, "bytes": 0, "clients": 0},
        }
        self.pipeline = ""
        self.streams = []
        self.clients = 0
        self.triggers_accepted = 0
        self.triggers_dropped = 0
        self.completions = 0
        self.yolo_present = False
        self.yolo_objects = 0
        self.cpu = 0
        self.cores = []
        self.memory = {"total": 1, "used": 0, "worker": 0}
        self.ttft_samples = []
        self.tok_s_samples = []

    def save_upload(self, filename, raw_bytes):
        if not raw_bytes:
            raise ValueError("Empty file")
        if len(raw_bytes) > MAX_UPLOAD_BYTES:
            raise ValueError("File exceeds 64 MB limit")
        safe_name = Path(filename or "upload.mp4").name
        if not safe_name.lower().endswith(".mp4"):
            raise ValueError("Please upload an H.264 .mp4 file")
        uid = uuid.uuid4().hex[:12]
        out = self.work_dir / f"upload-{uid}.mp4"
        out.write_bytes(raw_bytes)
        entry = {"id": uid, "name": safe_name, "path": str(out), "bytes": len(raw_bytes)}
        with self.lock:
            self.uploads[uid] = entry
        return entry

    def _resolve_source(self, item):
        kind = item.get("type", "sample")
        val = str(item.get("value", "")).strip()
        if kind == "sample":
            if val not in list_samples():
                raise ValueError(f"Unknown sample video: {val}")
            return str((SAMPLES_DIR / val).resolve()), val
        if kind == "upload":
            entry = self.uploads.get(val)
            if not entry:
                raise ValueError("Uploaded video expired; upload it again")
            return entry["path"], entry["name"]
        if kind == "url":
            if not re.fullmatch(r"rtsp://[^\s\"'\\!]+", val):
                raise ValueError("Use a valid rtsp://host/path address")
            return val, val
        raise ValueError(f"Unsupported input type: {kind}")

    def start(self, spec):
        mode = spec.get("mode", "periodic")
        if mode not in ("periodic", "yolo_trigger"):
            raise ValueError("Invalid mode")
        if mode == "yolo_trigger" and not self.yolo_info["available"]:
            raise ValueError(self.yolo_info["reason"] or "YOLOv5s w8a8 is not available")

        raw_inputs = spec.get("inputs") or []
        if not raw_inputs:
            samples = list_samples()
            default_vid = (
                "person_intermittent.mp4" if (mode == "yolo_trigger" and "person_intermittent.mp4" in samples)
                else ("home_security_nvr.mp4" if "home_security_nvr.mp4" in samples else (samples[0] if samples else ""))
            )
            if not default_vid:
                raise ValueError("Select 1 to 4 inputs")
            raw_inputs = [{"type": "sample", "value": default_vid}]
        if not 1 <= len(raw_inputs) <= MAX_STREAMS:
            raise ValueError(f"Select 1 to {MAX_STREAMS} inputs")

        prompt = str(spec.get("prompt") or DEFAULT_PROMPT).strip() or DEFAULT_PROMPT
        window_s = float(spec.get("window_seconds", DEFAULT_YOLO_WINDOW if mode == "yolo_trigger" else DEFAULT_WINDOW))
        window_s = max(2.0, min(60.0, window_s))
        sync_delay = bool(spec.get("sync_delay", True)) and (mode == "periodic")
        yolo_score = float(spec.get("yolo_score", 0.45))
        vp = spec.get("video_params") or {}
        vp_def = VIDEO_PREPROCESS["defaults"]
        max_new_tokens = max(16, min(512, int(vp.get("max_new_tokens", spec.get("max_new_tokens", vp_def["max_new_tokens"])))))

        resolved_streams = []
        for item in raw_inputs:
            src_path, label = self._resolve_source(item)
            resolved_streams.append({
                "name": label,
                "source": src_path,
                "prompt": str(item.get("prompt") or prompt).strip() or prompt,
            })

        cfg = {
            "mode": mode,
            "model": self.model_path,
            "rtsp_port": self.rtsp_port,
            "window_seconds": window_s,
            "max_new_tokens": max_new_tokens,
            "sync_delay": sync_delay,
            "video_affinity": self.video_affinity,
            "streams": resolved_streams,
        }
        cfg["sample_fps"] = max(0.2, min(10.0, float(vp.get("sample_fps", vp_def["sample_fps"]))))
        cfg["max_frames"] = max(2, min(64, int(vp.get("max_frames", vp_def["max_frames"]))))
        if mode == "yolo_trigger":
            cfg["yolo_model"] = self.yolo_info["model"]
            cfg["yolo_precision"] = "w8a8"
            cfg["yolo_score"] = yolo_score

        with self.lock:
            self._stop_locked()
            self.reset_state()
            self.state = "starting"
            self.mode = mode
            self.window_seconds = window_s
            self.sync_delay = sync_delay
            k_n = len(resolved_streams)
            has_live_rtsp = any(s["source"].startswith("rtsp://") for s in resolved_streams)
            d_per = 2.0 if has_live_rtsp else DELAY_PER_STREAM
            self.delay_s = round(window_s + DELAY_BASE + d_per * (k_n - 1), 1) if sync_delay else 0.0
            self.streams = [
                {
                    "id": i,
                    "name": s["name"],
                    "mount": "live" if (mode == "yolo_trigger" and len(resolved_streams) == 1) else f"stream{i + 1}",
                    "prompt": s["prompt"],
                    "fps": 0,
                    "frames": 0,
                    "out_frames": 0,
                    "out_bytes": 0,
                    "clients": 0,
                    "play_t": 0.0,
                    "analysis_t": 0.0,
                    "state": "STARTING",
                    "yolo_present": False,
                    "yolo_objects": 0,
                    "delta": "",
                    "delta_seg": "",
                    "latest_text": "",
                    "latest_seg": "",
                    "log": [],  # unified chronological list (newest first): {"kind": "summary"|"yolo", "seg", "text", "meta"}
                }
                for i, s in enumerate(resolved_streams)
            ]
            cfg_file = self.work_dir / f"cfg-{uuid.uuid4().hex[:8]}.json"
            cfg_file.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
            self.cfg_path = cfg_file
            proc = subprocess.Popen(
                [sys.executable, str(WORKER_SCRIPT), "--config", str(cfg_file)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                cwd=str(DEMO_ROOT),
            )
            self.proc = proc
            stderr_lines = []
            stderr_thread = threading.Thread(
                target=self._read_stderr, args=(proc, stderr_lines), daemon=True
            )
            stderr_thread.start()
            threading.Thread(
                target=self._read_stdout, args=(proc, stderr_thread, stderr_lines), daemon=True
            ).start()

    def _read_stdout(self, proc, stderr_thread, stderr_lines):
        for raw in proc.stdout:
            line = raw.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            self._handle_event(proc, ev)
        rc = proc.wait()
        stderr_thread.join(timeout=2.0)
        with self.lock:
            if self.proc is proc:
                if self.state not in ("idle", "error") and rc != 0:
                    self.state = "error"
                    detail = stderr_lines[-1] if stderr_lines else ""
                    self.error = (
                        f"Worker exited with code {rc}: {detail}"
                        if detail
                        else f"Worker exited with code {rc}"
                    )
                elif self.state != "error":
                    self.state = "idle"
                self.proc = None

    def _read_stderr(self, proc, lines):
        for raw in proc.stderr:
            line = raw.rstrip()
            if line:
                lines.append(line)
                if len(lines) > 20:
                    lines.pop(0)

    def _handle_event(self, proc, ev):
        t = ev.get("type")
        sse_push = None
        with self.lock:
            if self.proc is not proc:
                return
            if t == "ready":
                self.state = "playing"
                self.delay_s = float(ev.get("delay_s", self.delay_s))
                self.overview_size = ev.get("overview_size", self.overview_size)
                self.pipeline = ev.get("pipeline", "")
                sse_push = {"type": "ready"}
            elif t == "error":
                self.state = "error"
                self.error = ev.get("message") or "Pipeline error"
                sse_push = {"type": "error", "message": self.error}
            elif t == "stats":
                fps_list = ev.get("fps", [])
                frames_list = ev.get("frames", [])
                play_list = ev.get("play_t", [])
                ana_list = ev.get("analysis_t", [])
                st_list = ev.get("stream_states", [])
                yp_list = ev.get("yolo_present_list") or []
                yo_list = ev.get("yolo_objects_list") or []
                for i, s in enumerate(self.streams):
                    if i < len(fps_list):
                        s["fps"] = fps_list[i]
                    if i < len(frames_list):
                        s["frames"] = frames_list[i]
                    if i < len(play_list):
                        s["play_t"] = play_list[i]
                    if i < len(ana_list):
                        s["analysis_t"] = ana_list[i]
                    if i < len(st_list):
                        s["state"] = st_list[i]
                    if i < len(yp_list):
                        s["yolo_present"] = bool(yp_list[i])
                    if i < len(yo_list):
                        s["yolo_objects"] = int(yo_list[i])
                self.delay_s = float(ev.get("delay_s", self.delay_s))
                self.overview_size = ev.get("overview_size", self.overview_size)
                self.zoom = int(ev.get("zoom", self.zoom))
                if ev.get("outputs"):
                    self.outputs = ev["outputs"]
                self.clients = int(ev.get("clients", 0))
                self.triggers_accepted = int(ev.get("triggers_accepted", 0))
                self.triggers_dropped = int(ev.get("triggers_dropped", 0))
                self.completions = int(ev.get("completions", 0))
                if ev.get("yolo_present") is not None:
                    self.yolo_present = bool(ev["yolo_present"])
                self.yolo_objects = int(ev.get("yolo_objects", 0))
                if ev.get("pipeline"):
                    self.pipeline = ev["pipeline"]
                self.cpu = ev.get("cpu", 0)
                self.cores = ev.get("cores", [])
                self.memory = ev.get("memory", self.memory)
            elif t == "delta":
                sid = int(ev.get("stream", 0))
                if 0 <= sid < len(self.streams):
                    txt = ev.get("text", "")
                    seg = ev.get("seg_label", "")
                    self.streams[sid]["delta"] = txt
                    self.streams[sid]["delta_seg"] = seg
                    sse_push = {"type": "delta", "stream": sid, "seg": seg, "text": txt}
            elif t == "result":
                sid = int(ev.get("stream", 0))
                if 0 <= sid < len(self.streams):
                    s = self.streams[sid]
                    txt = ev.get("text", "")
                    seg = ev.get("seg_label", "")
                    st_inner = ev.get("statistics") or {}
                    raw_ttft = (
                        st_inner.get("finish_ttft_ms")
                        or st_inner.get("lm_ttft_ms")
                        or (float(st_inner.get("time_to_first_token", 0)) / 1000.0)
                    )
                    raw_tok = st_inner.get("decode_tokens_per_second") or st_inner.get("token_generation_rate") or 0.0
                    ttft_ms = round(float(raw_ttft), 1) if raw_ttft else 0.0
                    tok_s = round(float(raw_tok), 1) if raw_tok else 0.0
                    if ttft_ms > 0:
                        self.ttft_samples.append(ttft_ms)
                        self.ttft_samples = self.ttft_samples[-30:]
                    if tok_s > 0:
                        self.tok_s_samples.append(tok_s)
                        self.tok_s_samples = self.tok_s_samples[-30:]
                    s["delta"] = ""
                    s["delta_seg"] = ""
                    s["latest_text"] = txt
                    s["latest_seg"] = seg
                    entry = {
                        "kind": "summary",
                        "seq": ev.get("seq", 0),
                        "seg": seg,
                        "text": txt,
                        "ttft_ms": ttft_ms,
                        "tok_s": tok_s,
                    }
                    s["log"].insert(0, entry)
                    s["log"] = s["log"][:50]
                    sse_push = {"type": "result", "stream": sid, "entry": entry}
            elif t == "yolo":
                sid = int(ev.get("stream", 0))
                st_kind = ev.get("state")
                cnt = int(ev.get("count", 0))
                t_lbl = ev.get("t_label") or f"{int(ev.get('t', 0)):02d}s"
                if st_kind == "present":
                    msg = f"Person detected ({cnt}) -> woke VLM ({self.window_seconds:g}s)"
                elif st_kind == "retrigger":
                    msg = f"Person still present ({cnt}) -> next {self.window_seconds:g}s window"
                else:
                    msg = "Scene empty -> VLM sleeping (0% NPU)"
                if 0 <= sid < len(self.streams):
                    s = self.streams[sid]
                    s["yolo_present"] = st_kind in ("present", "retrigger")
                    s["yolo_objects"] = cnt
                    entry = {"kind": st_kind, "seg": t_lbl, "text": msg, "ttft_ms": 0, "tok_s": 0}
                    s["log"].insert(0, entry)
                    s["log"] = s["log"][:50]
                    sse_push = {"type": "yolo", "stream": sid, "entry": entry}
                self.yolo_present = any(s["yolo_present"] for s in self.streams)
                self.yolo_objects = sum(s["yolo_objects"] for s in self.streams)
        if sse_push is not None:
            self.broadcast_sse(sse_push)

    def send_cmd(self, obj):
        with self.lock:
            if not self.proc or not self.proc.stdin:
                return False
            try:
                self.proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
                self.proc.stdin.flush()
                return True
            except OSError:
                return False

    def set_prompt(self, stream_idx, prompt):
        prompt = str(prompt or "").strip()
        if not prompt:
            return False
        with self.lock:
            targets = range(len(self.streams)) if stream_idx < 0 else ([stream_idx] if 0 <= stream_idx < len(self.streams) else [])
            for i in targets:
                self.streams[i]["prompt"] = prompt
        ok = True
        for i in targets:
            ok = self.send_cmd({"cmd": "set_prompt", "stream": i, "prompt": prompt}) and ok
        return ok

    def set_zoom(self, index):
        with self.lock:
            if not 0 <= index < len(self.streams):
                return False
            self.zoom = index
        return self.send_cmd({"cmd": "set_zoom", "stream": index})

    def trigger(self, stream_idx=0, prompt=""):
        return self.send_cmd({"cmd": "trigger", "stream": int(stream_idx), "prompt": str(prompt or "")})

    def _stop_locked(self):
        proc = self.proc
        self.proc = None
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.write('{"cmd":"stop"}\n')
                    proc.stdin.flush()
            except OSError:
                pass
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        self.state = "idle"

    def stop(self):
        with self.lock:
            self._stop_locked()

    def close(self):
        self.stop()
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def snapshot(self):
        with self.lock:
            avg_ttft = round(sum(self.ttft_samples) / len(self.ttft_samples), 1) if self.ttft_samples else 0.0
            avg_tok = round(sum(self.tok_s_samples) / len(self.tok_s_samples), 1) if self.tok_s_samples else 0.0
            return {
                "state": self.state,
                "error": self.error,
                "mode": self.mode,
                "window_seconds": self.window_seconds,
                "delay_s": self.delay_s,
                "sync_delay": self.sync_delay,
                "zoom": self.zoom,
                "overview_size": self.overview_size,
                "outputs": self.outputs,
                "pipeline": self.pipeline,
                "streams": self.streams,
                "clients": self.clients,
                "triggers_accepted": self.triggers_accepted,
                "triggers_dropped": self.triggers_dropped,
                "completions": self.completions,
                "yolo_present": self.yolo_present,
                "yolo_objects": self.yolo_objects,
                "avg_ttft_ms": avg_ttft,
                "avg_tok_s": avg_tok,
                "cpu": self.cpu,
                "cores": self.cores,
                "memory": self.memory,
            }


def serve(mgr, host, port):
    mime_map = {
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".json": "application/json; charset=utf-8",
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send_json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, path: Path):
            if not path.is_file():
                self._send_json({"error": "not found"}, 404)
                return
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mime_map.get(path.suffix, "application/octet-stream"))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _read_json(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode("utf-8"))
            except ValueError:
                return {}

        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/" or u.path == "/index.html":
                return self._send_file(STATIC_DIR / "index.html")
            if u.path.startswith("/static/"):
                rel = u.path[len("/static/"):]
                if ".." in rel or "/" in rel:
                    return self._send_json({"error": "invalid path"}, 400)
                return self._send_file(STATIC_DIR / rel)
            if u.path == "/api/info":
                return self._send_json({
                    "available": True,
                    "title": MODEL_TITLE,
                    "short_title": SHORT_TITLE,
                    "element": ELEMENT_NAME,
                    "default_window": DEFAULT_WINDOW,
                    "yolo_window": DEFAULT_YOLO_WINDOW,
                    "window_options": WINDOW_OPTIONS,
                    "delay_formula": {"base": DELAY_BASE, "per_stream": DELAY_PER_STREAM},
                    "video_preprocess": VIDEO_PREPROCESS,
                    "default_prompt": DEFAULT_PROMPT,
                    "default_prompts": DEFAULT_PROMPTS,
                    "sample_prompts": SAMPLE_PROMPTS,
                    "max_streams": MAX_STREAMS,
                    "rtsp_port": mgr.rtsp_port,
                    "samples": list_samples(),
                    "yolo": mgr.yolo_info,
                    "running": mgr.state in ("starting", "playing"),
                    "mode": mgr.mode,
                })
            if u.path == "/api/stats":
                return self._send_json(mgr.snapshot())
            if u.path == "/api/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                q = mgr.subscribe_sse()
                try:
                    self.wfile.write(b": connected\n\n")
                    self.wfile.flush()
                    while True:
                        try:
                            msg = q.get(timeout=15)
                            self.wfile.write(msg.encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    mgr.unsubscribe_sse(q)
                return
            return self._send_json({"error": "not found"}, 404)

        def do_POST(self):
            u = urlparse(self.path)
            if u.path == "/api/upload":
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > MAX_UPLOAD_BYTES:
                    return self._send_json({"error": "Upload must be 1 byte to 64 MB"}, 400)
                qs = parse_qs(u.query)
                name = qs.get("name", ["upload.mp4"])[0]
                try:
                    entry = mgr.save_upload(name, self.rfile.read(n))
                    return self._send_json({"id": entry["id"], "name": entry["name"], "bytes": entry["bytes"]})
                except ValueError as e:
                    return self._send_json({"error": str(e)}, 400)
            if u.path == "/api/start":
                try:
                    mgr.start(self._read_json())
                    return self._send_json({"ok": True})
                except ValueError as e:
                    return self._send_json({"error": str(e)}, 400)
                except Exception as e:
                    return self._send_json({"error": str(e)}, 500)
            if u.path == "/api/stop":
                mgr.stop()
                return self._send_json({"ok": True})
            if u.path == "/api/zoom":
                body = self._read_json()
                ok = mgr.set_zoom(int(body.get("index", 0)))
                return self._send_json({"ok": ok}, 200 if ok else 409)
            if u.path == "/api/prompt":
                body = self._read_json()
                ok = mgr.set_prompt(int(body.get("stream", -1)), body.get("prompt", ""))
                return self._send_json({"ok": ok}, 200 if ok else 409)
            if u.path == "/api/trigger":
                body = self._read_json()
                ok = mgr.trigger(int(body.get("stream", 0)), body.get("prompt", ""))
                return self._send_json({"ok": ok}, 200 if ok else 409)
            return self._send_json({"error": "not found"}, 404)

    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    print(f"[{MODEL_TITLE} GStreamer Web Demo] http://{host}:{port}  (RTSP :{mgr.rtsp_port})", flush=True)
    httpd.serve_forever()


def main():
    ap = argparse.ArgumentParser(description=f"{MODEL_TITLE} GStreamer Web Demo")
    ap.add_argument("--model", "--models", dest="model", required=True, help="Path to VLM model directory")
    ap.add_argument("--yolo-models", default="", help="Path to YOLOv5 models directory (for YOLO Trigger mode)")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--rtsp-port", type=int, default=8554)
    ap.add_argument("--video-affinity", default="", help="Optional NPU video-affinity override")
    args = ap.parse_args()

    yolo_info = find_yolo_setup(args.yolo_models)
    vaff = args.video_affinity or default_video_affinity(yolo_info["soc"])
    mgr = WorkerManager(args.model, args.rtsp_port, vaff, yolo_info)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    signal.signal(signal.SIGINT, lambda *_: sys.exit(0))
    serve(mgr, args.host, args.port)


if __name__ == "__main__":
    main()
