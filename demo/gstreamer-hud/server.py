#!/usr/bin/env python3
"""Web control server for the Qwen3-VL-4B GStreamer Live HUD Dashboard Demo.

Zero browser video rendering: the web UI configures streams, language (EN/ZH), prompts,
and triggers, while the board hardware-composites the 1920x1080 25fps video + live
performance HUD directly into RTSP (rtsp://<board-ip>:<rtsp-port>/overview) for VLC/ffplay.
"""
import argparse
import json
import mimetypes
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
STATIC_DIR = HERE / "static"
SAMPLES_DIR = REPO_ROOT / "samples" / "videos"

sys.path.insert(0, str(HERE))
from hud_renderer import MODEL_TITLE, detect_hardware_profile  # noqa: E402

DEFAULT_SAMPLES = [
    ("home_security_nvr.mp4", "Home Security", "家庭安防监控"),
    ("retail_store_nvr.mp4", "Retail Checkout", "便利店选购收银"),
    ("store_aisle.mp4", "Store Aisle", "门店货架通道"),
    ("person_intermittent.mp4", "Room Presence", "室内有人无人"),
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


def detect_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


class HudSessionManager:
    def __init__(self, model_dir: str, rtsp_port: int):
        self.model_dir = str(Path(model_dir).resolve())
        self.rtsp_port = int(rtsp_port)
        self.hw = detect_hardware_profile()
        self.lock = threading.Lock()
        self.proc = None
        self.cfg_path = None
        self.state = "idle"
        self.error = None
        self.lang = "en"
        self.mode = "periodic"
        self.window_seconds = 10.0
        self.streams = []
        self.stats = {
            "cpu": 0.0, "cores": [], "memory": {"total": 1, "used": 0, "worker": 0},
            "completions": 0, "triggers_dropped": 0,
            "outputs": {"overview": {"frames": 0, "bytes": 0, "clients": 0}},
        }

    def available_samples(self) -> list:
        out = []
        for fn, en, zh in DEFAULT_SAMPLES:
            if (SAMPLES_DIR / fn).is_file():
                out.append({"file": fn, "label_en": en, "label_zh": zh, "prompts": SAMPLE_PROMPTS[fn]})
        for p in sorted(SAMPLES_DIR.glob("*.mp4")) if SAMPLES_DIR.is_dir() else []:
            if not any(x["file"] == p.name for x in out):
                out.append({"file": p.name, "label_en": p.stem[:14], "label_zh": p.stem[:14], "prompts": DEFAULT_PROMPT})
        return out

    def info(self) -> dict:
        return {
            "title": MODEL_TITLE,
            "hw": self.hw,
            "rtsp_port": self.rtsp_port,
            "rtsp_url": f"rtsp://{detect_ip()}:{self.rtsp_port}/overview",
            "default_lang": "en",
            "default_streams": 4,
            "max_streams": 8,
            "default_window": 10.0,
            "window_options": [5, 8, 10],
            "samples": self.available_samples(),
            "default_prompts": DEFAULT_PROMPT,
        }

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "state": self.state,
                "error": self.error,
                "lang": self.lang,
                "mode": self.mode,
                "window_seconds": self.window_seconds,
                "rtsp_url": f"rtsp://{detect_ip()}:{self.rtsp_port}/overview",
                "streams": [
                    {
                        "id": s["id"],
                        "name": s["name"],
                        "label_en": s["label_en"],
                        "label_zh": s["label_zh"],
                        "prompt": s["prompt"],
                        "fps": s["fps"],
                        "play_t": s["play_t"],
                        "state": s["state"],
                        "tok_s": s["tok_s"],
                        "ttft_ms": s["ttft_ms"],
                        "latest_text": s["latest_text"],
                        "latest_seg": s["latest_seg"],
                        "log": list(s["log"][:12]),
                    }
                    for s in self.streams
                ],
                **self.stats,
            }

    def stop(self) -> None:
        with self.lock:
            proc = self.proc
            self.proc = None
            self.state = "idle"
            self.error = None
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.write(json.dumps({"cmd": "stop"}) + "\n")
                    proc.stdin.flush()
            except Exception:
                pass
            try:
                proc.wait(timeout=6.0)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
        if self.cfg_path and Path(self.cfg_path).exists():
            try:
                Path(self.cfg_path).unlink()
            except OSError:
                pass
            self.cfg_path = None

    def start(self, body: dict) -> dict:
        self.stop()
        lang = str(body.get("lang", "en"))
        if lang not in ("en", "zh"):
            lang = "en"
        mode = str(body.get("mode", "periodic"))
        if mode not in ("periodic", "external"):
            mode = "periodic"
        window_s = max(5.0, min(30.0, float(body.get("window_seconds", 10.0))))
        sync_delay = bool(body.get("sync_delay", True))
        sample_fps = max(0.2, min(5.0, float(body.get("sample_fps", 0.5))))
        max_frames = max(2, min(32, int(body.get("max_frames", 6))))
        max_new_tokens = max(16, min(256, int(body.get("max_new_tokens", 96))))

        avail = self.available_samples()
        avail_map = {x["file"]: x for x in avail}
        raw_inputs = body.get("inputs")
        if not raw_inputs:
            n = max(1, min(8, int(body.get("streams", body.get("num_streams", 4)))))
            raw_inputs = [{"type": "sample", "value": avail[i % len(avail)]["file"]} for i in range(n)]

        resolved = []
        stream_objs = []
        for idx, item in enumerate(raw_inputs[:8]):
            kind = item.get("type", "sample")
            val = str(item.get("value", "")).strip()
            if kind == "sample":
                src = str((SAMPLES_DIR / Path(val).name).resolve())
                if not Path(src).is_file():
                    raise ValueError(f"Sample video not found: {val}")
                meta = avail_map.get(Path(val).name, {})
                lbl_en = meta.get("label_en", Path(val).stem[:14])
                lbl_zh = meta.get("label_zh", Path(val).stem[:14])
                def_pr = meta.get("prompts", DEFAULT_PROMPT).get(lang, DEFAULT_PROMPT[lang])
                disp_name = Path(val).name
            else:
                if not val.startswith("rtsp://") and not Path(val).is_file():
                    raise ValueError(f"Input not found or unsupported URL: {val}")
                src = val
                lbl_en = f"Camera {idx + 1}"
                lbl_zh = f"摄像头 {idx + 1}"
                def_pr = DEFAULT_PROMPT[lang]
                disp_name = val if val.startswith("rtsp://") else Path(val).name

            pr = str(item.get("prompt", "")).strip() or def_pr
            resolved.append({"source": src, "prompt": pr, "label_en": lbl_en, "label_zh": lbl_zh})
            stream_objs.append({
                "id": idx, "name": disp_name, "label_en": lbl_en, "label_zh": lbl_zh,
                "prompt": pr, "fps": 0, "play_t": 0.0, "state": "WARMUP",
                "tok_s": 0.0, "ttft_ms": 0.0, "latest_text": "", "latest_seg": "", "log": [],
            })

        cfg = {
            "model": self.model_dir,
            "mode": mode,
            "lang": lang,
            "window_seconds": window_s,
            "sync_delay": sync_delay,
            "sample_fps": sample_fps,
            "max_frames": max_frames,
            "max_new_tokens": max_new_tokens,
            "rtsp_port": self.rtsp_port,
            "streams": resolved,
        }
        fd, cfg_path = tempfile.mkstemp(prefix="pandora_hud_cfg_", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)

        with self.lock:
            self.cfg_path = cfg_path
            self.lang = lang
            self.mode = mode
            self.window_seconds = window_s
            self.streams = stream_objs
            self.state = "starting"
            self.error = None
            proc = subprocess.Popen(
                ["/usr/bin/python3", "-u", str(HERE / "worker.py"), "--config", cfg_path],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, bufsize=1, cwd=str(REPO_ROOT),
            )
            self.proc = proc
            err_lines = []
            t_err = threading.Thread(target=self._read_stderr, args=(proc, err_lines), daemon=True)
            t_err.start()
            threading.Thread(target=self._read_stdout, args=(proc, t_err, err_lines), daemon=True).start()
        return {"ok": True, "rtsp_url": f"rtsp://{detect_ip()}:{self.rtsp_port}/overview"}

    def send_cmd(self, payload: dict) -> bool:
        with self.lock:
            proc = self.proc
            if proc is None or proc.stdin is None:
                return False
            try:
                proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                return True
            except Exception:
                return False

    def set_lang(self, lang: str, sync_default_prompts: bool = True) -> bool:
        if lang not in ("en", "zh"):
            return False
        prompts_out = None
        with self.lock:
            self.lang = lang
            if sync_default_prompts:
                prompts_out = []
                for s in self.streams:
                    pr = SAMPLE_PROMPTS.get(s["name"], DEFAULT_PROMPT).get(lang, DEFAULT_PROMPT[lang])
                    s["prompt"] = pr
                    prompts_out.append(pr)
        return self.send_cmd({"cmd": "set_lang", "lang": lang, "prompts": prompts_out})

    def set_prompt(self, sid: int, prompt: str) -> bool:
        with self.lock:
            if 0 <= sid < len(self.streams):
                self.streams[sid]["prompt"] = prompt
        return self.send_cmd({"cmd": "set_prompt", "stream": sid, "prompt": prompt})

    def _read_stderr(self, proc, lines):
        for raw in proc.stderr:
            ln = raw.rstrip()
            if ln:
                lines.append(ln)
                if len(lines) > 20:
                    lines.pop(0)

    def _read_stdout(self, proc, t_err, err_lines):
        for raw in proc.stdout:
            ln = raw.strip()
            if not ln.startswith("{"):
                continue
            try:
                ev = json.loads(ln)
            except Exception:
                continue
            self._handle_event(proc, ev)
        rc = proc.wait()
        t_err.join(timeout=2.0)
        with self.lock:
            if self.proc is proc:
                if self.state not in ("idle", "error") and rc != 0:
                    self.state = "error"
                    self.error = err_lines[-1] if err_lines else f"Worker exited with code {rc}"
                elif self.state != "error":
                    self.state = "idle"
                self.proc = None

    def _handle_event(self, proc, ev: dict):
        t = ev.get("type")
        with self.lock:
            if self.proc is not proc:
                return
            if t == "ready":
                self.state = "playing"
            elif t == "error":
                self.state = "error"
                self.error = ev.get("message", "Unknown worker error")
            elif t == "stats":
                if self.state == "starting":
                    self.state = "playing"
                self.stats["cpu"] = ev.get("cpu", 0.0)
                self.stats["cores"] = ev.get("cores", [])
                self.stats["memory"] = ev.get("memory", self.stats["memory"])
                self.stats["completions"] = ev.get("completions", 0)
                self.stats["triggers_dropped"] = ev.get("triggers_dropped", 0)
                self.stats["outputs"] = ev.get("outputs", self.stats["outputs"])
                fps_l = ev.get("fps", [])
                pt_l = ev.get("play_t", [])
                st_l = ev.get("stream_states", [])
                tok_l = ev.get("ch_tok", [])
                ttft_l = ev.get("ch_ttft", [])
                for i, s in enumerate(self.streams):
                    if i < len(fps_l):
                        s["fps"] = fps_l[i]
                    if i < len(pt_l):
                        s["play_t"] = pt_l[i]
                    if i < len(st_l):
                        s["state"] = st_l[i]
                    if i < len(tok_l):
                        s["tok_s"] = tok_l[i]
                    if i < len(ttft_l):
                        s["ttft_ms"] = ttft_l[i]
            elif t == "result":
                sid = int(ev.get("stream", 0))
                if 0 <= sid < len(self.streams):
                    s = self.streams[sid]
                    s["latest_text"] = ev.get("text", "")
                    s["latest_seg"] = ev.get("seg_label", "")
                    s["log"].insert(0, {
                        "seg": ev.get("seg_label", ""),
                        "text": ev.get("text", ""),
                        "tok_s": ev.get("tok_s", 0.0),
                        "ttft_ms": ev.get("ttft_ms", 0.0),
                    })
                    if len(s["log"]) > 30:
                        s["log"].pop()


def make_handler(mgr: HudSessionManager):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send_json(self, code: int, obj: dict):
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _read_json(self) -> dict:
            n = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(n) if n > 0 else b"{}"
            return json.loads(raw.decode("utf-8") or "{}")

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/api/info":
                return self._send_json(200, mgr.info())
            if path == "/api/stats":
                return self._send_json(200, mgr.snapshot())
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            fp = (STATIC_DIR / rel).resolve()
            if not str(fp).startswith(str(STATIC_DIR.resolve())) or not fp.is_file():
                self.send_error(404)
                return
            ctype, _ = mimetypes.guess_type(str(fp))
            data = fp.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            try:
                if path == "/api/start":
                    return self._send_json(200, mgr.start(self._read_json()))
                if path == "/api/stop":
                    mgr.stop()
                    return self._send_json(200, {"ok": True})
                if path == "/api/lang":
                    b = self._read_json()
                    ok = mgr.set_lang(str(b.get("lang", "en")), bool(b.get("sync_prompts", True)))
                    return self._send_json(200, {"ok": ok, "lang": mgr.lang})
                if path == "/api/prompt":
                    b = self._read_json()
                    ok = mgr.set_prompt(int(b.get("stream", 0)), str(b.get("prompt", "")))
                    return self._send_json(200, {"ok": ok})
                if path == "/api/trigger":
                    b = self._read_json()
                    ok = mgr.send_cmd({"cmd": "trigger", "stream": int(b.get("stream", 0)), "prompt": str(b.get("prompt", ""))})
                    return self._send_json(200, {"ok": ok})
                self.send_error(404)
            except Exception as e:
                self._send_json(400, {"ok": False, "error": str(e)})

    return Handler


def main():
    ap = argparse.ArgumentParser(description="Qwen3-VL-4B GStreamer Live HUD Web Demo")
    ap.add_argument("--model", default="models", help="Model directory")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8082)
    ap.add_argument("--rtsp-port", type=int, default=8554)
    args = ap.parse_args()

    mgr = HudSessionManager(args.model, args.rtsp_port)
    srv = ThreadingHTTPServer((args.host, args.port), make_handler(mgr))
    signal.signal(signal.SIGINT, lambda *_: threading.Thread(target=srv.shutdown, daemon=True).start())
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=srv.shutdown, daemon=True).start())
    print(f"[{MODEL_TITLE} GStreamer Live HUD Web Demo] http://{detect_ip()}:{args.port}  (RTSP :{args.rtsp_port}/overview)", flush=True)
    try:
        srv.serve_forever()
    finally:
        mgr.stop()
        srv.server_close()


if __name__ == "__main__":
    main()
