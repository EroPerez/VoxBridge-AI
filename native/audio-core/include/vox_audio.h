#ifndef VOX_AUDIO_H
#define VOX_AUDIO_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

/* Single owner thread; callbacks must use a separate SPSC adapter. No I/O. */
enum { VB_SAMPLE_RATE = 16000, VB_FRAME_SAMPLES = 320, VB_MAX_QUEUE = 256 };
typedef enum { VB_MIC = 0, VB_REMOTE = 1 } vb_channel;
typedef enum { VB_MUTED = 0, VB_ORIGINAL = 1, VB_PROCESSED = 2 } vb_mode;
typedef enum { VB_OK = 0, VB_DROPPED = 1, VB_EMPTY = 2, VB_INVALID = -1,
               VB_STOPPED = -2, VB_STALE = -3, VB_WRONG_MODE = -4 } vb_result;
typedef struct { uint64_t generation, sequence; vb_channel channel; int16_t pcm[VB_FRAME_SAMPLES]; } vb_frame;
typedef struct { uint64_t input_drops, output_drops, underruns, captured, rendered; } vb_stats;
typedef struct vb_engine vb_engine;

vb_engine* vb_create(uint32_t capacity);
void vb_destroy(vb_engine* engine);
vb_result vb_start(vb_engine* engine);
vb_result vb_stop(vb_engine* engine);
vb_result vb_set_mode(vb_engine* engine, vb_channel channel, vb_mode mode);
vb_result vb_capture(vb_engine* engine, vb_channel channel, const int16_t* pcm, uint32_t samples);
vb_result vb_take_input(vb_engine* engine, vb_channel channel, vb_frame* frame);
vb_result vb_submit_processed(vb_engine* engine, vb_channel channel, const vb_frame* frame);
vb_result vb_render(vb_engine* engine, vb_channel channel, vb_frame* frame);
vb_result vb_get_stats(const vb_engine* engine, vb_channel channel, vb_stats* stats);
#ifdef __cplusplus
}
#endif
#endif
