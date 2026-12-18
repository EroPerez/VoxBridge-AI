#include "vox_audio.h"
#include <array>
#include <cassert>
#include <iostream>

using Pcm = std::array<int16_t, VB_FRAME_SAMPLES>;
Pcm signal(int16_t value) { Pcm p{}; p.fill(value); return p; }
void assert_signal(const vb_frame& f, int16_t val) { for (auto s : f.pcm) assert(s == val); }
void lifecycle() {
    assert(vb_create(0) == nullptr && vb_create(VB_MAX_QUEUE + 1) == nullptr);
    auto* e = vb_create(2); assert(e);
    auto p = signal(42); vb_frame f{};
    assert(vb_capture(e, VB_MIC, p.data(), static_cast<uint32_t>(p.size())) == VB_STOPPED);
    assert(vb_start(e) == VB_OK);
    assert(vb_capture(e, VB_MIC, p.data(), static_cast<uint32_t>(p.size())) == VB_WRONG_MODE);
    assert(vb_set_mode(e, VB_MIC, VB_ORIGINAL) == VB_OK);
    assert(vb_capture(e, VB_MIC, p.data(), static_cast<uint32_t>(p.size()-1)) == VB_INVALID);
    assert(vb_capture(e, VB_MIC, p.data(), static_cast<uint32_t>(p.size())) == VB_OK);
    assert(vb_start(e) == VB_OK);
    assert(vb_render(e, VB_MIC, &f) == VB_OK); assert_signal(f, 42);
    assert(vb_stop(e) == VB_OK);
    assert(vb_render(e, VB_MIC, &f) == VB_STOPPED); assert_signal(f, 0);
    assert(vb_start(e) == VB_OK);
    assert(vb_render(e, VB_MIC, &f) == VB_EMPTY); assert_signal(f, 0);
    vb_destroy(e);
}
void isolation() {
    auto* e = vb_create(2); assert(e); vb_start(e);
    vb_set_mode(e, VB_MIC, VB_ORIGINAL); vb_set_mode(e, VB_REMOTE, VB_ORIGINAL);
    auto mic = signal(111), remote = signal(-222); vb_frame f{};
    assert(vb_capture(e, VB_MIC, mic.data(), static_cast<uint32_t>(mic.size())) == VB_OK);
    assert(vb_capture(e, VB_REMOTE, remote.data(), static_cast<uint32_t>(remote.size())) == VB_OK);
    assert(vb_render(e, VB_REMOTE, &f) == VB_OK); assert_signal(f, -222);
    assert(vb_render(e, VB_MIC, &f) == VB_OK); assert_signal(f, 111);
    assert(vb_take_input(e, VB_MIC, &f) == VB_OK); assert_signal(f, 111);
    assert(vb_take_input(e, VB_REMOTE, &f) == VB_OK); assert_signal(f, -222);
    vb_destroy(e);
}
void processed_and_switch() {
    auto* e = vb_create(2); assert(e); vb_start(e);
    auto p=signal(42); vb_frame f{}, out{};
    vb_set_mode(e, VB_MIC, VB_PROCESSED);
    vb_set_mode(e, VB_REMOTE, VB_PROCESSED);
    vb_capture(e, VB_REMOTE, p.data(), static_cast<uint32_t>(p.size()));
    assert(vb_take_input(e, VB_REMOTE, &out) == VB_OK);
    vb_capture(e, VB_MIC, p.data(), static_cast<uint32_t>(p.size()));
    assert(vb_render(e, VB_MIC, &out) == VB_EMPTY); assert_signal(out, 0);
    assert(vb_take_input(e, VB_MIC, &f) == VB_OK);
    for(auto& v : f.pcm) v = 99;
    assert(vb_submit_processed(e, VB_REMOTE, &f) == VB_STALE);
    assert(vb_submit_processed(e, VB_MIC, &f) == VB_OK);
    assert(vb_submit_processed(e, VB_MIC, &f) == VB_STALE);
    assert(vb_render(e, VB_MIC, &out) == VB_OK); assert_signal(out, 99);
    vb_capture(e, VB_MIC, p.data(), static_cast<uint32_t>(p.size()));
    assert(vb_take_input(e, VB_MIC, &f) == VB_OK);
    vb_set_mode(e, VB_MIC, VB_ORIGINAL);
    vb_capture(e, VB_MIC, p.data(), static_cast<uint32_t>(p.size()));
    vb_set_mode(e, VB_MIC, VB_PROCESSED);
    assert(vb_submit_processed(e, VB_MIC, &f) == VB_STALE);
    assert(vb_render(e, VB_MIC, &out) == VB_EMPTY); assert_signal(out, 0);
    vb_destroy(e);
}
void backpressure() {
    auto* e=vb_create(2); assert(e); vb_start(e); vb_set_mode(e, VB_MIC, VB_ORIGINAL);
    vb_frame f{};
    for(int16_t i=1;i<=3;++i) {
        auto p=signal(i);
        assert(vb_capture(e, VB_MIC, p.data(), static_cast<uint32_t>(p.size())) == (i==3 ? VB_DROPPED : VB_OK));
    }
    assert(vb_render(e, VB_MIC, &f)==VB_OK); assert_signal(f,2);
    assert(vb_render(e, VB_MIC, &f)==VB_OK); assert_signal(f,3);
    assert(vb_render(e, VB_MIC, &f)==VB_EMPTY);
    assert(vb_take_input(e, VB_MIC, &f)==VB_OK); assert_signal(f,2);
    vb_stats s{}; assert(vb_get_stats(e, VB_MIC, &s)==VB_OK);
    assert(s.input_drops==1 && s.output_drops==1 && s.underruns==1 && s.captured==3 && s.rendered==2);
    vb_destroy(e);
}
int main() { lifecycle(); isolation(); processed_and_switch(); backpressure(); std::cout << "4 audio-core test groups passed\n"; }
