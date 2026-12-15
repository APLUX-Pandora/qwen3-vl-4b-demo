#!/usr/bin/env python3
"""04_read_results.py — Read streaming `pandora-vlm-delta` and `pandora-vlm-result` Bus messages."""
import argparse
import json
import os
import sys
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
    desc = 'filesrc location="{video}" ! qtdemux ! h264parse ! {dec} ! {caps} ! pandoraqwen3vl name=vlm model="{model}" trigger-mode=periodic interval-seconds=5.0 window-seconds=3.0 sample-fps=2.0 max-new-tokens=48 do-sample=true temperature=0.7 top-p=0.8 top-k=20 repetition-penalty=1.0 presence-penalty=1.5 ! fakesink sync=true'.format(video=args.video, model=args.model, dec=profile["H264_DEC"], caps=profile["HW_CAPS"])
    pipe = Gst.parse_launch(desc)
    loop = GLib.MainLoop()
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
            if not st:
                return
            name = st.get_name()
            if name == "pandora-vlm-delta":
                print(st.get_value("delta"), end="", flush=True)
            elif name == "pandora-vlm-result":
                stats = json.loads(st.get_value("statistics") or "{}")
                print(f"\n[FINAL stream={st.get_value('stream')} seq={st.get_value('seq')}]: {st.get_value('text')}")
                print(f"[STATS]: {json.dumps(stats, ensure_ascii=False)}")
                loop.quit()

    bus = pipe.get_bus()
    bus.add_signal_watch()
    bus.connect("message", on_msg)
    if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
        msg = bus.pop_filtered(Gst.MessageType.ERROR)
        if msg:
            err, dbg = msg.parse_error()
            print(f"[ERROR] {err} ({dbg})", file=sys.stderr, flush=True)
        else:
            print("[ERROR] Pipeline failed to enter PLAYING state", file=sys.stderr, flush=True)
        pipe.set_state(Gst.State.NULL)
        sys.exit(1)
    GLib.timeout_add_seconds(25, loop.quit)
    loop.run()
    pipe.set_state(Gst.State.NULL)
    if had_error:
        sys.exit(1)


if __name__ == "__main__":
    main()
