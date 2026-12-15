# GStreamer basics

Runnable pipelines for the board's hardware video elements, without AI. Run the steps in order: each one takes a minute and ends with a line you can check. Then copy the parts you need. For what each element and option does, follow the links to the [official documentation](#official-documentation); this page only shows how to run things.

Supports both **Qualcomm IM SDK images** (such as QCS8550 with Aidlux Ubuntu 22.04 and GStreamer 1.20) and **standard Linux mainline V4L2 images** (such as IQ9 / QCS9075 with Ubuntu 24.04 and GStreamer 1.24). [profile.sh](profile.sh) auto-detects the board stack (`qtic2vdec`/`qtic2venc`/`qtivcomposer` vs `v4l2h264dec`/`v4l2h264enc`/`compositor`) and every variable can still be overridden from the environment.

## Steps

Every script works from any folder; inputs and outputs are relative to where you run it. The first lines of each script show its pipeline, its optional arguments and what you should see.

| Step | You learn | Run | You should see |
| --- | --- | --- | --- |
| 01 | Which video elements the board has | `./01_check_env.sh` | Every element `ok`, then `Ready.` |
| 02 | Encode video in hardware | `./02_make_sample.sh` | `Wrote sample.mp4`: 10 s of 1080p30 test pattern, the input of the next steps |
| 03 | Decode in hardware and measure the speed | `./03_decode_file.sh` | `Decoded 300 frames in … s: … frames per second, start-up included` |
| 04 | Scale and re-encode | `./04_transcode.sh` | `Wrote transcoded.mp4 (1280x720, 2000000 bit/s)` |
| 05 | Serve an RTSP stream from the board | `./05_rtsp_serve.sh` (keep it running) | `Serving rtsp://127.0.0.1:8554/live …`; any RTSP player on your network opens it with the board's IP |
| 06 | Pull an RTSP stream | `./06_rtsp_pull.sh` (second terminal) | `Wrote pulled.mp4`: 10 s of the stream from step 05 |
| 07 | Push to an RTSP server | `./05_rtsp_serve.sh --record` (keep it running), then `./07_rtsp_push.sh` and Ctrl-C after a few seconds | `Publishing to rtsp://127.0.0.1:8555/live`; the receiving side writes `received.ts` |
| 08 | Combine 4 or 16 streams into one view | `./08_mosaic.sh 4` or `./08_mosaic.sh 16` | `Wrote mosaic.mp4 (2x2, 1920x1080)` or `(4x4, 3840x2160)` |
| 09 | Save JPEG snapshots | `./09_snapshot.sh` | `Wrote 5 images to snapshots/`: one every 2 s |
| 10 | Run a pipeline from your own C program | `10_app/build.sh`, then `10_app/app_pipeline` | `frame 30, 0 regions` … `end of stream after 300 frames` |

For a real camera or server, pass its URL to `06_rtsp_pull.sh` or `07_rtsp_push.sh`, for example `./06_rtsp_pull.sh rtsp://camera/stream`.

[10_app/app_pipeline.c](10_app/app_pipeline.c) runs any pipeline from C, stops it cleanly on Ctrl-C, and prints the regions of interest (`GstVideoRegionOfInterestMeta`) on the frames passing the element named `tap`. AI elements attach their results this way:

```bash
10_app/app_pipeline "filesrc location=sample.mp4 ! qtdemux ! h264parse ! qtic2vdec ! video/x-raw(memory:GBM),format=NV12 ! identity name=tap ! fakesink"
```

## Official documentation

| Topic | Link |
| --- | --- |
| Pipelines, `gst-launch-1.0`, `gst-inspect-1.0` | [Basic tutorial 10: GStreamer tools](https://gstreamer.freedesktop.org/documentation/tutorials/basic/gstreamer-tools.html), [gst-launch-1.0](https://gstreamer.freedesktop.org/documentation/tools/gst-launch.html) |
| Writing applications in C | [Basic tutorials](https://gstreamer.freedesktop.org/documentation/tutorials/basic/index.html), starting with [Hello world](https://gstreamer.freedesktop.org/documentation/tutorials/basic/hello-world.html) |
| Debugging (`GST_DEBUG`, pipeline graphs) | [Basic tutorial 11: Debugging tools](https://gstreamer.freedesktop.org/documentation/tutorials/basic/debugging-tools.html) |
| Regions of interest and other frame metadata | [GstVideoMeta](https://gstreamer.freedesktop.org/documentation/video/gstvideometa.html) |
| RTSP | [rtspsrc](https://gstreamer.freedesktop.org/documentation/rtsp/rtspsrc.html), [rtspclientsink](https://gstreamer.freedesktop.org/documentation/rtspclientsink/index.html) |
| Qualcomm elements | [IM SDK plugin reference](https://imsdkdocs.qualcomm.com/plugin-reference/introduction): [qtivtransform](https://imsdkdocs.qualcomm.com/plugin-reference/qtivtransform), [qtivcomposer](https://imsdkdocs.qualcomm.com/plugin-reference/qtivcomposer), [qtijpegenc](https://imsdkdocs.qualcomm.com/plugin-reference/qtijpegenc) |
| `qtic2vdec`, `qtic2venc` (Codec2 decoder and encoder of this image) | [QIM SDK Reference (PDF)](https://docs.qualcomm.com/doc/80-50450-50/80-50450-50_REV_AC_Qualcomm_Intelligent_Multimedia_SDK__QIM_SDK__Reference.pdf); newer images use the V4L2 elements in the plugin reference |

## Notes from our boards

Measured on QCS8550 (Aidlux Ubuntu 22.04, QTI IM SDK) and IQ9 / QCS9075 (Ubuntu 24.04, mainline Linux V4L2 + Mesa Freedreno); not in the official documentation.

- **IQ series (Ubuntu 24.04 mainline Linux)**: uses `v4l2h264dec` / `v4l2h264enc` (automatically selected by `profile.sh`; `v4l2h264dec` outputs `video/x-raw,format=NV12` backed by `GstDmabufMemory` for zero-copy `Pandora::VisionEgl` Freedreno GPU preprocessing). If `./01_check_env.sh` reports missing standard elements on a fresh image, install:
  `sudo apt-get update && sudo apt-get install -y gstreamer1.0-plugins-bad gstreamer1.0-rtsp gir1.2-gst-rtsp-server-1.0 gir1.2-gst-plugins-base-1.0`
- Keep the queues between elements short (`max-size-buffers=2`, as `QUEUE` in profile.sh). Each queued frame holds a decoder buffer; with many streams, long queues use up the decoders' buffer pools and decoding stops.
- Each hardware decoder opens many file descriptors. With 16 streams, raise the limit first: `ulimit -n 65536` (mosaic.sh does).
- Use `engine=fcv` on `qtivcomposer` and `qtivtransform`: the default GLES engine crashes on this image. `qtioverlay` crashes too.
- A crashed `gst-launch-1.0` waits for a debugger and keeps its codec sessions. Stop leftover processes (`pkill -x gst-launch-1.0`) before starting new pipelines.
- The hardware encoder handles about 265 frames per second at 1080p, so it cannot encode 16 separate 1080p30 streams. Encode one combined view, as mosaic.sh does.
