# Board profile, sourced by every basics script. These values are for QCS8550 with the Aidlux
# Ubuntu 22.04 image (GStreamer 1.20 with the Qualcomm IM SDK elements preinstalled).
# Each value can be overridden from the environment.
: "${H264_DEC:=qtic2vdec}"            # hardware H.264 decoder
: "${H264_ENC:=qtic2venc}"            # hardware H.264 encoder
: "${JPEG_ENC:=qtijpegenc}"           # hardware JPEG encoder
: "${CONVERTER:=qtivtransform}"       # scaling, cropping, color conversion
: "${CONVERTER_OPTS:=engine=fcv}"     # the default GLES engine crashes on this image
: "${COMPOSER:=qtivcomposer}"         # mixes several streams into one frame
: "${COMPOSER_OPTS:=engine=fcv}"      # the default GLES engine crashes on this image
: "${HW_CAPS:=video/x-raw(memory:GBM),format=NV12}"   # decoder output kept in hardware buffers
# A short queue between stages. Every queued frame holds a decoder buffer, so keep it at 2.
QUEUE="queue max-size-buffers=2 max-size-bytes=0 max-size-time=0"
