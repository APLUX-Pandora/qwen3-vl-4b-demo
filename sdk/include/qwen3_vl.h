#ifndef PANDORA_QWEN3_VL_H
#define PANDORA_QWEN3_VL_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__) || defined(__clang__)
#define QWEN3_VL_API __attribute__((visibility("default")))
#else
#define QWEN3_VL_API
#endif

typedef struct qwen3_vl_model qwen3_vl_model_t;
typedef struct qwen3_vl_cache qwen3_vl_cache_t;
typedef struct qwen3_vl_request qwen3_vl_request_t;
typedef struct pandora_runtime pandora_runtime_t;
typedef struct qwen3_vl_stream qwen3_vl_stream_t;

typedef enum qwen3_vl_status {
    QWEN3_VL_OK = 0,
    QWEN3_VL_ERR_INPUT = 1,
    QWEN3_VL_ERR_UNSUPPORTED = 2,
    QWEN3_VL_ERR_BUSY = 3,
    QWEN3_VL_ERR_CLOSED = 4,
    QWEN3_VL_ERR_RESOURCE = 5,
    QWEN3_VL_ERR_AUTH = 6,
    QWEN3_VL_ERR_BACKEND = 7,
    QWEN3_VL_ERR_INTERNAL = 8
} qwen3_vl_status_t;

typedef int (*qwen3_vl_token_cb)(const char* utf8_delta, size_t bytes, int is_final, void* user_data);
/* Structured streaming event callback: receives UTF-8 JSON objects:
 *   {"type":"text_delta","delta":"..."}
 *   {"type":"tool_call_delta","index":0,"id":"call_...","name":"...","arguments":"..."}
 *   {"type":"done","finish_reason":"stop|tool_calls|length|cancelled"}
 * Return 0 to continue, non-zero to cancel. */
typedef int (*qwen3_vl_event_cb)(const char* event_json, size_t bytes, void* user_data);

/* Last error message for current thread (never NULL). */
QWEN3_VL_API const char* qwen3_vl_last_error(void);
QWEN3_VL_API void qwen3_vl_free_string(char* str);

/* Open/close model. options_json supports:
 *   {"max_concurrency": 1, "async_init": true, "qnn_dir": "...", "video_decode_workers": 2}
 */
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_model_open(const char* model_dir,
                                      const char* options_json,
                                      qwen3_vl_model_t** out_model);
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_model_open_with_runtime(const char* model_dir,
                                                                const char* options_json,
                                                                const pandora_runtime_t* runtime,
                                                                qwen3_vl_model_t** out_model);
QWEN3_VL_API void qwen3_vl_model_close(qwen3_vl_model_t* model);

/* Query model capabilities & runtime state as JSON (caller frees with qwen3_vl_free_string). */
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_model_query(qwen3_vl_model_t* model, char** out_json);

/* Fast video container inspection (<20 ms, no pixel decode). */
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_inspect_video(qwen3_vl_model_t* model,
                                         const char* video_path,
                                         char** out_json);

/* Standalone video preprocessing (decode + plan + optional RGB frame export).
 * If out_rgb_frames != NULL and include_frames != 0, returns flat uint8 RGB buffer
 * (frame_count * width * height * 3 bytes); caller frees with qwen3_vl_free_buffer.
 */
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_preprocess_video(qwen3_vl_model_t* model,
                                            const char* video_path,
                                            const char* video_options_json,
                                            int include_frames,
                                            char** out_meta_json,
                                            uint8_t** out_rgb_frames,
                                            size_t* out_rgb_bytes);
QWEN3_VL_API void qwen3_vl_free_buffer(void* ptr);

/* Token counting without inference or cache mutation.
 * request_json: {"messages": [...], "video_options": {...}, "max_new_tokens": null}
 */
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_count_tokens(qwen3_vl_model_t* model,
                                        qwen3_vl_cache_t* cache,
                                        const char* request_json,
                                        char** out_json);

/* DynamicCache lifecycle & KV control (query / reset / save / load). */
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_cache_create(qwen3_vl_model_t* model, qwen3_vl_cache_t** out_cache);
QWEN3_VL_API void qwen3_vl_cache_destroy(qwen3_vl_cache_t* cache);
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_cache_query(qwen3_vl_cache_t* cache, char** out_json);
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_cache_reset(qwen3_vl_cache_t* cache);
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_cache_save(qwen3_vl_cache_t* cache, const char* dir_path, char** out_json);
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_cache_load(qwen3_vl_model_t* model,
                                      const char* dir_path,
                                      qwen3_vl_cache_t** out_cache,
                                      char** out_json);

/* Asynchronous streaming generation (supports K=1 and K>=2 concurrent requests).
 * request_json:
 *   {
 *     "messages": [...],
 *     "video_options": {...},
 *     "max_new_tokens": null,
 *     "do_sample": false,
 *     "temperature": 1.0,
 *     "top_p": 1.0,
 *     "top_k": 0,
 *     "repetition_penalty": 1.0,
 *     "presence_penalty": 0.0,
 *     "frequency_penalty": 0.0,
 *     "seed": 42,
 *     "prefill_error_threshold": 12
 *   }
 */
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_request_submit(qwen3_vl_model_t* model,
                                          qwen3_vl_cache_t* cache,
                                          const char* request_json,
                                          qwen3_vl_token_cb on_token,
                                          void* user_data,
                                          qwen3_vl_request_t** out_request);
/* v2 submit with structured JSON streaming events (supports tools, tool_choice, response_format). */
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_request_submit_v2(qwen3_vl_model_t* model,
                                             qwen3_vl_cache_t* cache,
                                             const char* request_json,
                                             qwen3_vl_event_cb on_event,
                                             void* user_data,
                                             qwen3_vl_request_t** out_request);
QWEN3_VL_API void qwen3_vl_request_cancel(qwen3_vl_request_t* request);
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_request_wait(qwen3_vl_request_t* request, char** out_result_json);
QWEN3_VL_API void qwen3_vl_request_destroy(qwen3_vl_request_t* request);


/* ---------------- Streaming incremental VLM session ----------------
 * Designed for live video pipelines (e.g. GStreamer pandoraqwen3vl):
 * frames pushed during an active trigger window run ViT + incremental KV prefill
 * immediately per T=2 pair, so finish() only prefills the short text prompt (~20 tok).
 * pixel_format: 0 = RGB24, 1 = BGR24, 2 = NV12 (y_data/stride + uv_data/uv_stride). */
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_stream_begin(qwen3_vl_model_t* model,
                                                     const char* options_json,
                                                     qwen3_vl_stream_t** out_stream);
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_stream_push_frame(qwen3_vl_stream_t* stream,
                                                          const uint8_t* data,
                                                          int width,
                                                          int height,
                                                          int stride,
                                                          const uint8_t* uv_data,
                                                          int uv_stride,
                                                          int pixel_format,
                                                          double timestamp_s);
QWEN3_VL_API qwen3_vl_status_t qwen3_vl_stream_finish(qwen3_vl_stream_t* stream,
                                                      const char* prompt,
                                                      const char* gen_options_json,
                                                      qwen3_vl_token_cb on_token,
                                                      void* user_data,
                                                      char** out_result_json);
QWEN3_VL_API void qwen3_vl_stream_abort(qwen3_vl_stream_t* stream);
QWEN3_VL_API void qwen3_vl_stream_destroy(qwen3_vl_stream_t* stream);

#ifdef __cplusplus
}
#endif

#endif /* PANDORA_QWEN3_VL_H */
