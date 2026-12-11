/* Runs a GStreamer pipeline from a C program: builds it from a gst-launch style description,
 * watches the bus for errors and end-of-stream, stops cleanly on Ctrl-C, and reads every frame
 * that passes the element named "tap", printing the regions of interest attached to it
 * (GstVideoRegionOfInterestMeta, as AI elements such as pandorayolov5s attach them).
 *
 *   build: ./build.sh
 *   run:   ./app_pipeline ["PIPELINE"]   (the pipeline must contain an element named tap)
 *   you should see: "frame 30, 0 regions" every 30 frames, then "end of stream after 300 frames"
 */
#include <gst/gst.h>
#include <gst/video/video.h>
#include <signal.h>
#include <stdio.h>

static GMainLoop *loop;
static GstElement *pipeline;
static guint64 frames;

/* Called for every buffer leaving "tap". Keep it short: it runs on the streaming thread. */
static GstPadProbeReturn on_buffer(GstPad *pad, GstPadProbeInfo *info, gpointer data) {
    GstBuffer *buffer = GST_PAD_PROBE_INFO_BUFFER(info);
    gpointer state = NULL;
    GstMeta *meta;
    guint regions = 0;
    (void)pad; (void)data;
    ++frames;
    while ((meta = gst_buffer_iterate_meta_filtered(buffer, &state, GST_VIDEO_REGION_OF_INTEREST_META_API_TYPE))) {
        GstVideoRegionOfInterestMeta *roi = (GstVideoRegionOfInterestMeta *)meta;
        GstStructure *detection = gst_video_region_of_interest_meta_get_param(roi, "ObjectDetection");
        gdouble confidence = 0;
        if (detection) gst_structure_get_double(detection, "confidence", &confidence);
        if (frames % 30 == 0)  /* print about once a second at 30 fps */
            printf("  frame %" G_GUINT64_FORMAT ": %s %.0f%% at %u,%u %ux%u\n", frames,
                   g_quark_to_string(roi->roi_type), confidence, roi->x, roi->y, roi->w, roi->h);
        ++regions;
    }
    if (frames % 30 == 0) printf("frame %" G_GUINT64_FORMAT ", %u regions\n", frames, regions);
    return GST_PAD_PROBE_OK;
}

static gboolean on_message(GstBus *bus, GstMessage *message, gpointer data) {
    (void)bus; (void)data;
    switch (GST_MESSAGE_TYPE(message)) {
    case GST_MESSAGE_ERROR: {
        GError *error = NULL;
        gchar *debug = NULL;
        gst_message_parse_error(message, &error, &debug);
        fprintf(stderr, "error from %s: %s\n%s\n", GST_OBJECT_NAME(message->src), error->message, debug ? debug : "");
        g_clear_error(&error);
        g_free(debug);
        g_main_loop_quit(loop);
        break;
    }
    case GST_MESSAGE_EOS:
        printf("end of stream after %" G_GUINT64_FORMAT " frames\n", frames);
        g_main_loop_quit(loop);
        break;
    case GST_MESSAGE_ELEMENT:  /* elements post their own messages, e.g. pandorayolov5s post-messages=true */
        if (gst_message_get_structure(message) && frames % 30 == 0)
            printf("message: %s\n", gst_structure_get_name(gst_message_get_structure(message)));
        break;
    default:
        break;
    }
    return TRUE;
}

/* Ctrl-C sends end-of-stream so that files such as mp4 are finalized before exit. */
static void on_sigint(int signum) {
    (void)signum;
    gst_element_send_event(pipeline, gst_event_new_eos());
}

int main(int argc, char **argv) {
    const char *description = argc > 1 ? argv[1]
        : "videotestsrc num-buffers=300 ! video/x-raw,width=1280,height=720,framerate=30/1 ! identity name=tap ! fakesink";
    GError *error = NULL;
    GstElement *tap;
    GstPad *pad;
    GstBus *bus;

    gst_init(&argc, &argv);
    pipeline = gst_parse_launch(description, &error);
    if (!pipeline || error) {
        fprintf(stderr, "cannot build the pipeline: %s\n", error ? error->message : "unknown error");
        return 1;
    }
    tap = gst_bin_get_by_name(GST_BIN(pipeline), "tap");
    if (!tap) {
        fprintf(stderr, "the pipeline needs an element named tap (for example: identity name=tap)\n");
        gst_object_unref(pipeline);
        return 1;
    }
    pad = gst_element_get_static_pad(tap, "src");
    gst_pad_add_probe(pad, GST_PAD_PROBE_TYPE_BUFFER, on_buffer, NULL, NULL);
    gst_object_unref(pad);
    gst_object_unref(tap);

    loop = g_main_loop_new(NULL, FALSE);
    bus = gst_element_get_bus(pipeline);
    gst_bus_add_watch(bus, on_message, NULL);
    gst_object_unref(bus);
    signal(SIGINT, on_sigint);

    if (gst_element_set_state(pipeline, GST_STATE_PLAYING) == GST_STATE_CHANGE_FAILURE) {
        fprintf(stderr, "the pipeline cannot start; run with GST_DEBUG=3 for details\n");
    } else {
        g_main_loop_run(loop);
    }
    gst_element_set_state(pipeline, GST_STATE_NULL);
    gst_object_unref(pipeline);
    g_main_loop_unref(loop);
    return 0;
}
