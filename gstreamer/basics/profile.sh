# Board profile, sourced by every basics and example script.
# Auto-detects the board's GStreamer video stack:
#   - Qualcomm IM SDK (e.g. QCS8550 AidLux Ubuntu 22.04): qtic2vdec / qtic2venc / qtivcomposer (memory:GBM)
#   - Standard Linux mainline V4L2 (e.g. IQ9 / QCS9075 Ubuntu 24.04): v4l2h264dec / v4l2h264enc / compositor
# Every value can still be overridden from the environment.

if [ -z "${BOARD_STACK:-}" ]; then
  if gst-inspect-1.0 qtic2vdec >/dev/null 2>&1; then
    BOARD_STACK="qti"
  else
    BOARD_STACK="v4l2"
  fi
fi

if [ "$BOARD_STACK" = "qti" ]; then
  : "${H264_DEC:=qtic2vdec}"                            # hardware H.264 decoder
  : "${H264_ENC:=qtic2venc}"                            # hardware H.264 encoder
  : "${JPEG_ENC:=qtijpegenc}"                           # hardware JPEG encoder
  : "${CONVERTER:=qtivtransform}"                       # scaling, cropping, color conversion
  : "${CONVERTER_OPTS:=engine=fcv}"                     # the default GLES engine crashes on AidLux 22.04
  : "${COMPOSER:=qtivcomposer}"                         # mixes several streams into one frame
  : "${COMPOSER_OPTS:=engine=fcv}"                      # the default GLES engine crashes on AidLux 22.04
  : "${COMPOSER_BG:=0}"                                 # qtivcomposer background color
  : "${HW_CAPS:=video/x-raw(memory:GBM),format=NV12}"   # decoder output kept in GBM hardware buffers
else
  : "${H264_DEC:=v4l2h264dec}"                          # mainline V4L2 hardware H.264 decoder (outputs DMA-BUF NV12)
  : "${H264_ENC:=v4l2h264enc}"                          # mainline V4L2 hardware H.264 encoder
  : "${JPEG_ENC:=jpegenc}"                              # standard JPEG encoder
  : "${CONVERTER:=videoscale}"                          # standard scaler
  : "${CONVERTER_OPTS:=}"
  : "${COMPOSER:=compositor}"                           # standard multi-stream compositor
  : "${COMPOSER_OPTS:=}"
  : "${COMPOSER_BG:=black}"                             # compositor background enum
  : "${HW_CAPS:=video/x-raw,format=NV12}"               # V4L2 decoder outputs NV12 with GstDmabufMemory
fi

# Per-stack H.264 encoder bitrate/rate-control options.
h264_enc_opts() {
  local br="${1:-4000000}"
  if [ "$H264_ENC" = "qtic2venc" ]; then
    printf 'control-rate=constant target-bitrate=%s' "$br"
  elif [ "$H264_ENC" = "v4l2h264enc" ]; then
    printf 'extra-controls=controls,video_bitrate=%s' "$br"
  fi
}

# Per-stack composer pad geometry options: composer_pad_opts <index> <x> <y> <w> <h>
composer_pad_opts() {
  local idx="$1" x="$2" y="$3" w="$4" h="$5"
  if [ "$COMPOSER" = "qtivcomposer" ]; then
    printf 'sink_%s::position=<%s,%s> sink_%s::dimensions=<%s,%s>' "$idx" "$x" "$y" "$idx" "$w" "$h"
  else
    printf 'sink_%s::xpos=%s sink_%s::ypos=%s sink_%s::width=%s sink_%s::height=%s' "$idx" "$x" "$idx" "$y" "$idx" "$w" "$idx" "$h"
  fi
}

# A short queue between stages. Every queued frame holds a decoder buffer, so keep it at 2.
QUEUE="queue max-size-buffers=2 max-size-bytes=0 max-size-time=0"
