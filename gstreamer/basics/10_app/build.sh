#!/bin/bash
# Builds app_pipeline against the system GStreamer (needs gcc and the GStreamer development headers).
cd "$(dirname "$0")"
gcc -O2 -Wall -o app_pipeline app_pipeline.c $(pkg-config --cflags --libs gstreamer-1.0 gstreamer-video-1.0) && echo "Built 10_app/app_pipeline"
