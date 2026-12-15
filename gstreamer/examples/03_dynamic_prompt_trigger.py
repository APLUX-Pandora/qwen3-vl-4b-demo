#!/usr/bin/env python3
"""03_dynamic_prompt_trigger.py — Live prompt switching & manual trigger without pipeline restart.

Demonstrates updating prompts on a running pandoraqwen3vl pipeline using both:
  1. `vlm.emit("set-stream-prompt", 0, new_prompt)` + `vlm.emit("trigger", 0, "")`
  2. Per-trigger prompt override via Unix Domain Socket JSON: `{"stream": 0, "prompt": "..."}`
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
    ap.add_argument("--model", default="models")
    ap.add_argument("--video", default="samples/videos/home_security_nvr.mp4")
    args = ap.parse_args()

    profile = _load_profile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "basics", "profile.sh"))
    Gst.init(None)
    sock_path = f"/tmp/pandoraqwen3vl_dyn_{os.getpid()}.sock"
    if os.path.exists(sock_path):
        os.unlink(sock_path)

    pipe = Gst.Pipeline.new("pandoraqwen3vl-dynamic")
    src = Gst.ElementFactory.make("filesrc", "src")
    src.set_property("location", args.video)
    demux = Gst.ElementFactory.make("qtdemux", "demux")
    vlm = Gst.ElementFactory.make("pandoraqwen3vl", "vlm")
    vlm.set_property("model", args.model)
    vlm.set_property("max-concurrency", 1)
    vlm.set_property("trigger-mode", "external")
    vlm.set_property("trigger-socket", sock_path)
    vlm.set_property("window-seconds", 3.0)
    vlm.set_property("pre-roll-seconds", 0.5)
    vlm.set_property("max-new-tokens", 32)
    vlm.set_property("do-sample", True)
    vlm.set_property("temperature", 0.7)
    vlm.set_property("top-p", 0.8)
    vlm.set_property("top-k", 20)
    vlm.set_property("repetition-penalty", 1.0)
    vlm.set_property("presence-penalty", 1.5)
    vlm.set_property("cooldown-seconds", 0.5)
    parse = Gst.ElementFactory.make("h264parse", "parse")
    dec = Gst.ElementFactory.make(profile["H264_DEC"], "dec")
    assert dec is not None, f"Cannot create decoder {profile['H264_DEC']}"
    caps_hw = Gst.ElementFactory.make("capsfilter", "caps_hw")
    caps_hw.set_property("caps", Gst.Caps.from_string(profile["HW_CAPS"]))
    q1 = Gst.ElementFactory.make("queue", "q1")
    q2 = Gst.ElementFactory.make("queue", "q2")
    ov = Gst.ElementFactory.make("pandoraoverlay", "ov")
    sink = Gst.ElementFactory.make("fakesink", "sink")
    sink.set_property("sync", True)
    for e in (src, demux, parse, dec, caps_hw, q1, vlm, q2, ov, sink):
        pipe.add(e)
    src.link(demux)
    demux.connect("pad-added", lambda d, p: p.link(parse.get_static_pad("sink")) if "video" in (p.get_current_caps().to_string() if p.get_current_caps() else "") and not parse.get_static_pad("sink").is_linked() else None)
    assert parse.link(dec) and dec.link(caps_hw) and caps_hw.link(q1)
    assert q1.get_static_pad("src").link(vlm.request_pad_simple("sink_0")) == Gst.PadLinkReturn.OK
    assert vlm.get_static_pad("src_0").link(q2.get_static_pad("sink")) == Gst.PadLinkReturn.OK
    assert q2.link(ov) and ov.link(sink)

    loop = GLib.MainLoop()
    turn1_done = threading.Event()
    results = []
    had_error = False

    def on_msg(bus, msg):
        nonlocal had_error
        if msg.type == Gst.MessageType.ERROR:
            had_error = True
            err, dbg = msg.parse_error()
            print(f"[ERROR] {err} ({dbg})", file=sys.stderr, flush=True)
            loop.quit()
        elif msg.type == Gst.MessageType.EOS:
            loop.quit()
        elif msg.type == Gst.MessageType.ELEMENT:
            st = msg.get_structure()
            if st and st.get_name() == "pandora-vlm-result":
                print(f"\n[Turn {len(results)+1}] prompt={st.get_value('prompt')!r}", flush=True)
                print(f"  answer={st.get_value('text')!r}", flush=True)
                results.append(st.get_value("text"))
                if len(results) == 1:
                    turn1_done.set()
                elif len(results) >= 2:
                    GLib.timeout_add(300, loop.quit)

    bus = pipe.get_bus()
    bus.add_signal_watch()
    bus.connect("message", on_msg)

    def driver():
        time.sleep(1.5)
        vlm.emit("set-stream-prompt", 0, "Describe the room and people briefly in English.")
        vlm.emit("trigger", 0, "")
        if turn1_done.wait(timeout=18.0):
            time.sleep(0.6)
            # Live switch to a Chinese question via Unix Socket without restarting pipeline
            cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            cli.connect(sock_path)
            payload = {"stream": 0, "prompt": "这是室内还是室外场景？请用一句话简短回答。"}
            cli.sendall(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
            cli.close()

    if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
        msg = bus.pop_filtered(Gst.MessageType.ERROR)
        if msg:
            err, dbg = msg.parse_error()
            print(f"[ERROR] {err} ({dbg})", file=sys.stderr, flush=True)
        else:
            print("[ERROR] Pipeline failed to enter PLAYING state", file=sys.stderr, flush=True)
        pipe.set_state(Gst.State.NULL)
        if os.path.exists(sock_path):
            os.unlink(sock_path)
        sys.exit(1)
    threading.Thread(target=driver, daemon=True).start()
    GLib.timeout_add_seconds(30, loop.quit)
    loop.run()
    pipe.set_state(Gst.State.NULL)
    if os.path.exists(sock_path):
        os.unlink(sock_path)
    if had_error:
        sys.exit(1)
    print(f"\nCompleted {len(results)} dynamic prompt turns without pipeline restart.")


if __name__ == "__main__":
    main()
