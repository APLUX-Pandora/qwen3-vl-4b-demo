#!/usr/bin/env python3
"""02_multi_stream_concurrent.py — 2-way concurrent Qwen3-VL-4B GStreamer pipeline.

Demonstrates:
  - Single pandoraqwen3vl element serving 2 video streams (sink_0/src_0 and sink_1/src_1)
  - Zero NPU load in IDLE state while both streams pass through at full FPS
  - Simultaneous 2-way trigger (GObject action signal on Stream 0 + Unix Socket on Stream 1)
  - Independent English & Chinese per-stream prompts + live token interleaving + dual subtitle overlay

Run (using system python3 with python3-gi):
  source gstreamer/setup_env.sh
  /usr/bin/python3 gstreamer/examples/02_multi_stream_concurrent.py --model models --video0 samples/videos/home_security_nvr.mp4 --video1 samples/videos/store_aisle.mp4
"""
import argparse
import json
import os
import socket
import sys
import threading
import time
import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst, GLib


def _load_profile(profile_path: str) -> dict:
    """Load H264_DEC / H264_ENC / HW_CAPS from env or basics/profile.sh."""
    defaults = {
        "H264_DEC": "qtic2vdec",
        "H264_ENC": "qtic2venc",
        "HW_CAPS": "video/x-raw(memory:GBM),format=NV12",
    }
    if os.path.isfile(profile_path):
        import subprocess
        out = subprocess.check_output(
            [
                "bash",
                "-c",
                'source "$1" && printf "%s\n%s\n%s\n" "$H264_DEC" "$H264_ENC" "$HW_CAPS"',
                "_",
                profile_path,
            ],
            text=True,
        ).splitlines()
        if len(out) >= 3:
            defaults["H264_DEC"], defaults["H264_ENC"], defaults["HW_CAPS"] = out[:3]
    return {k: os.environ.get(k, v) for k, v in defaults.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="models", help="Path to Qwen3-VL-4B model directory (default: models)")
    ap.add_argument("--video0", default="samples/videos/home_security_nvr.mp4", help="Stream 0 H.264 MP4 video")
    ap.add_argument("--video1", default="samples/videos/store_aisle.mp4", help="Stream 1 H.264 MP4 video")
    ap.add_argument("--window", type=float, default=3.5, help="Capture window in seconds")
    ap.add_argument("--max-tokens", type=int, default=48, help="Max generated tokens per trigger")
    ap.add_argument("--video-affinity", default="default", help="CPU affinity list e.g. '0,1,4,5,6' or 'default'")
    args = ap.parse_args()

    profile = _load_profile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "basics", "profile.sh"))
    Gst.init(None)
    sock_path = f"/tmp/pandoraqwen3vl_concurrent_{os.getpid()}.sock"
    if os.path.exists(sock_path):
        os.unlink(sock_path)

    pipe = Gst.Pipeline.new("pandoraqwen3vl-2way")
    vlm = Gst.ElementFactory.make("pandoraqwen3vl", "vlm")
    assert vlm is not None, "Cannot create pandoraqwen3vl; did you `source gstreamer/setup_env.sh`?"
    vlm.set_property("model", args.model)
    vlm.set_property("max-concurrency", 2)
    vlm.set_property("video-affinity", args.video_affinity)
    vlm.set_property("trigger-mode", "external")
    vlm.set_property("trigger-socket", sock_path)
    vlm.set_property("window-seconds", args.window)
    vlm.set_property("max-new-tokens", args.max_tokens)
    vlm.set_property("do-sample", True)
    vlm.set_property("temperature", 0.7)
    vlm.set_property("top-p", 0.8)
    vlm.set_property("top-k", 20)
    vlm.set_property("repetition-penalty", 1.0)
    vlm.set_property("presence-penalty", 1.5)
    vlm.set_property("cooldown-seconds", 0.5)
    vlm.set_property("attach-meta", True)
    vlm.set_property("sample-fps", 2.0)
    vlm.set_property("pre-roll-seconds", 0.5)
    pipe.add(vlm)

    for i in range(2):
        src = Gst.ElementFactory.make("filesrc", f"src{i}")
        src.set_property("location", args.video0 if i == 0 else args.video1)
        demux = Gst.ElementFactory.make("qtdemux", f"demux{i}")
        parse = Gst.ElementFactory.make("h264parse", f"parse{i}")
        dec = Gst.ElementFactory.make(profile["H264_DEC"], f"dec{i}")
        assert dec is not None, f"Cannot create decoder {profile['H264_DEC']}"
        caps_hw = Gst.ElementFactory.make("capsfilter", f"caps_hw{i}")
        caps_hw.set_property("caps", Gst.Caps.from_string(profile["HW_CAPS"]))
        q1 = Gst.ElementFactory.make("queue", f"q1_{i}")
        q2 = Gst.ElementFactory.make("queue", f"q2_{i}")
        ov = Gst.ElementFactory.make("pandoraoverlay", f"ov{i}")
        ov.set_property("draw-text", True)
        ov.set_property("font-size", 20)
        sink = Gst.ElementFactory.make("fakesink", f"sink{i}")
        sink.set_property("sync", True)
        for e in (src, demux, parse, dec, caps_hw, q1, q2, ov, sink):
            pipe.add(e)
        src.link(demux)
        demux.connect("pad-added", lambda d, p, tgt=parse: p.link(tgt.get_static_pad("sink")) if "video" in (p.get_current_caps().to_string() if p.get_current_caps() else "") and not tgt.get_static_pad("sink").is_linked() else None)
        assert parse.link(dec) and dec.link(caps_hw) and caps_hw.link(q1)
        assert q1.get_static_pad("src").link(vlm.request_pad_simple(f"sink_{i}")) == Gst.PadLinkReturn.OK
        assert vlm.get_static_pad(f"src_{i}").link(q2.get_static_pad("sink")) == Gst.PadLinkReturn.OK
        assert q2.link(ov) and ov.link(sink)

    loop = GLib.MainLoop()
    deltas = []
    done = set()
    had_error = False
    t_trig = None

    def on_msg(bus, msg):
        nonlocal had_error
        if msg.type == Gst.MessageType.ERROR:
            had_error = True
            print("[ERROR]", msg.parse_error(), file=sys.stderr, flush=True)
            loop.quit()
        elif msg.type == Gst.MessageType.EOS:
            loop.quit()
        elif msg.type == Gst.MessageType.ELEMENT:
            st = msg.get_structure()
            if not st:
                return
            name = st.get_name()
            if name == "pandora-vlm-delta":
                sid = st.get_value("stream")
                deltas.append(sid)
                print(f"[S{sid}]", st.get_value("delta"), end="", flush=True)
            elif name == "pandora-vlm-result":
                sid = st.get_value("stream")
                dt = time.monotonic() - t_trig if t_trig else 0.0
                print(f"\n\n=== [RESULT Stream {sid} @ t+{dt:.2f}s] ===", flush=True)
                print("  Text :", st.get_value("text"), flush=True)
                print("  Stats:", st.get_value("statistics"), flush=True)
                done.add(sid)
                if len(done) >= 2:
                    GLib.timeout_add(500, loop.quit)

    bus = pipe.get_bus()
    bus.add_signal_watch()
    bus.connect("message", on_msg)

    def driver():
        nonlocal t_trig
        time.sleep(2.0)
        print(f"[IDLE 2.0s] triggers={vlm.get_property('triggers-accepted')}, completions={vlm.get_property('completions')} (0% NPU load)", flush=True)
        vlm.emit("set-stream-prompt", 0, "Describe what is happening in this video concisely in English.")
        vlm.emit("set-stream-prompt", 1, "请用简洁中文描述商店货架通道中顾客的进出和动作。")
        t_trig = time.monotonic()
        vlm.emit("trigger", 0, "")
        cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        cli.connect(sock_path)
        cli.sendall(json.dumps({"stream": 1}, ensure_ascii=False).encode("utf-8") + b"\n")
        cli.close()
        print("[TRIGGER] Fired Stream 0 (GObject signal) + Stream 1 (Unix Socket) simultaneously!\n", flush=True)

    if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
        print("[ERROR] Pipeline failed to enter PLAYING state", file=sys.stderr)
        pipe.set_state(Gst.State.NULL)
        sys.exit(1)
    threading.Thread(target=driver, daemon=True).start()
    GLib.timeout_add_seconds(35, loop.quit)
    loop.run()
    pipe.set_state(Gst.State.NULL)
    if os.path.exists(sock_path):
        os.unlink(sock_path)
    if had_error:
        sys.exit(1)
    switches = sum(1 for a, b in zip(deltas, deltas[1:]) if a != b)
    print(f"\n[SUMMARY] completed={len(done)}/2, streamed_deltas={len(deltas)}, interleave_switches={switches}")


if __name__ == "__main__":
    main()
