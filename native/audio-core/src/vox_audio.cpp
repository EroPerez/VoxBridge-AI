#include "vox_audio.h"
#include <array>
#include <algorithm>
#include <limits>
#include <new>

namespace {
struct Queue {
    std::array<vb_frame, VB_MAX_QUEUE> frames{};
    uint32_t head = 0, size = 0, capacity = 0;
    void clear() noexcept { frames.fill({}); head = size = 0; }
    vb_result push(const vb_frame& f) noexcept {
        const bool full = size == capacity;
        if (full) { head = (head + 1) % capacity; --size; }
        frames[(head + size) % capacity] = f;
        ++size;
        return full ? VB_DROPPED : VB_OK;
    }
    bool pop(vb_frame& f) noexcept {
        if (size == 0) return false;
        f = frames[head];
        frames[head] = {};
        head = (head + 1) % capacity;
        --size;
        return true;
    }
};
struct Channel {
    Queue input, output;
    vb_mode mode = VB_MUTED;
    uint64_t generation = 0, next = 0, last_taken = 0, last_submitted = 0;
    vb_stats stats{};
    bool reset(vb_mode m) noexcept {
        input.clear(); output.clear();
        mode = VB_MUTED;
        if (generation == std::numeric_limits<uint64_t>::max()) return false;
        ++generation; next = last_taken = last_submitted = 0; mode = m;
        return true;
    }
};
bool valid(vb_channel ch) noexcept { return ch == VB_MIC || ch == VB_REMOTE; }
bool valid(vb_mode mode) noexcept { return mode == VB_MUTED || mode == VB_ORIGINAL || mode == VB_PROCESSED; }
void bump(uint64_t& value) noexcept { if (value != std::numeric_limits<uint64_t>::max()) ++value; }
}
struct vb_engine { std::array<Channel, 2> channels{}; bool active = false; };

extern "C" {
vb_engine* vb_create(uint32_t capacity) {
    if (capacity == 0 || capacity > VB_MAX_QUEUE) return nullptr;
    auto* e = new (std::nothrow) vb_engine;
    if (e) for (auto& ch : e->channels) ch.input.capacity = ch.output.capacity = capacity;
    return e;
}
void vb_destroy(vb_engine* e) { delete e; }
vb_result vb_start(vb_engine* e) {
    if (!e) return VB_INVALID;
    if (e->active) return VB_OK;
    for (auto& c : e->channels) if (!c.reset(VB_MUTED)) return VB_STALE;
    e->active = true;
    return VB_OK;
}
vb_result vb_stop(vb_engine* e) {
    if (!e) return VB_INVALID;
    e->active = false;
    for (auto& c : e->channels) c.reset(VB_MUTED);
    return VB_OK;
}
vb_result vb_set_mode(vb_engine* e, vb_channel ch, vb_mode mode) {
    if (!e || !valid(ch) || !valid(mode)) return VB_INVALID;
    if (!e->active) return VB_STOPPED;
    auto& c = e->channels[ch];
    if (c.mode == mode) return VB_OK;
    return c.reset(mode) ? VB_OK : VB_STALE;
}
vb_result vb_capture(vb_engine* e, vb_channel ch, const int16_t* pcm, uint32_t samples) {
    if (!e || !valid(ch) || !pcm || samples != VB_FRAME_SAMPLES) return VB_INVALID;
    if (!e->active) return VB_STOPPED;
    auto& c = e->channels[ch];
    if (c.mode == VB_MUTED) return VB_WRONG_MODE;
    if (c.next == std::numeric_limits<uint64_t>::max()) return VB_STALE;
    vb_frame frame{};
    frame.generation = c.generation; frame.sequence = ++c.next; frame.channel = ch;
    std::copy_n(pcm, VB_FRAME_SAMPLES, frame.pcm);
    bump(c.stats.captured);
    const auto input_result = c.input.push(frame);
    if (input_result == VB_DROPPED) bump(c.stats.input_drops);
    auto output_result = VB_OK;
    if (c.mode == VB_ORIGINAL) {
        output_result = c.output.push(frame);
        if (output_result == VB_DROPPED) bump(c.stats.output_drops);
    }
    return input_result == VB_DROPPED || output_result == VB_DROPPED ? VB_DROPPED : VB_OK;
}
vb_result vb_take_input(vb_engine* e, vb_channel ch, vb_frame* frame) {
    if (!frame) return VB_INVALID;
    *frame = {};
    if (!e || !valid(ch)) return VB_INVALID;
    if (!e->active) return VB_STOPPED;
    auto& c = e->channels[ch];
    if (!c.input.pop(*frame)) return VB_EMPTY;
    c.last_taken = frame->sequence;
    return VB_OK;
}
vb_result vb_submit_processed(vb_engine* e, vb_channel ch, const vb_frame* frame) {
    if (!e || !valid(ch) || !frame) return VB_INVALID;
    if (!e->active) return VB_STOPPED;
    auto& c = e->channels[ch];
    if (c.mode != VB_PROCESSED) return VB_WRONG_MODE;
    if (frame->channel != ch || frame->generation != c.generation || frame->sequence <= c.last_submitted ||
        frame->sequence > c.last_taken) return VB_STALE;
    c.last_submitted = frame->sequence;
    const auto r = c.output.push(*frame);
    if (r == VB_DROPPED) bump(c.stats.output_drops);
    return r;
}
vb_result vb_render(vb_engine* e, vb_channel ch, vb_frame* frame) {
    if (!frame) return VB_INVALID;
    *frame = {};
    if (!e || !valid(ch)) return VB_INVALID;
    if (!e->active) return VB_STOPPED;
    auto& c = e->channels[ch];
    if (!c.output.pop(*frame)) { bump(c.stats.underruns); return VB_EMPTY; }
    bump(c.stats.rendered);
    return VB_OK;
}
vb_result vb_get_stats(const vb_engine* e, vb_channel ch, vb_stats* stats) {
    if (!e || !valid(ch) || !stats) return VB_INVALID;
    *stats = e->channels[ch].stats;
    return VB_OK;
}
}
