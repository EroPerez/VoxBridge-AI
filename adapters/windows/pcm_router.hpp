#ifndef VOX_WINDOWS_PCM_ROUTER_HPP
#define VOX_WINDOWS_PCM_ROUTER_HPP
#include "vox_audio.h"
#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <stdexcept>

namespace vox {
/* Single threaded, fixed-size PCM staging. Never drops and replays stale audio:
   overflow is an error; caller must stop and reset hardware streams. */
class PcmRouter {
public:
    static constexpr std::size_t capacity = VB_FRAME_SAMPLES * 8;
    PcmRouter() : engine_(vb_create(2), vb_destroy) {
        if (!engine_) throw std::runtime_error("Cannot allocate PCM core");
        check(vb_start(engine_.get()));
        check(vb_set_mode(engine_.get(), VB_MIC, VB_ORIGINAL));
        check(vb_set_mode(engine_.get(), VB_REMOTE, VB_ORIGINAL));
    }
    void ingest(vb_channel ch, const std::int16_t* samples, std::size_t count, bool silent = false) {
        auto& s = state(ch);
        if ((!samples && !silent && count) || count > capacity - s.size - s.partial_size)
            throw std::runtime_error("Invalid capture packet or audio backlog; stop session");
        for (std::size_t i=0; i<count; ++i) {
            s.partial[s.partial_size++] = silent ? 0 : samples[i];
            if (s.partial_size != VB_FRAME_SAMPLES) continue;
            vb_frame input{}, output{};
            check(vb_capture(engine_.get(),ch,s.partial.data(),VB_FRAME_SAMPLES));
            check(vb_take_input(engine_.get(),ch,&input));
            check(vb_render(engine_.get(),ch,&output));
            if (output.channel != ch || input.sequence != output.sequence)
                throw std::runtime_error("PCM route mismatch");
            for (auto v : output.pcm) {
                s.queue[(s.head+s.size)%capacity]=v;
                ++s.size;
            }
            s.partial_size=0;
        }
    }
    std::size_t pull(vb_channel ch, std::int16_t* dest, std::size_t count) {
        if (!dest && count) throw std::invalid_argument("Null output buffer");
        auto& s=state(ch);
        const auto n=std::min(s.size,count);
        for (std::size_t i=0;i<n;++i) {
            dest[i]=s.queue[s.head];
            s.queue[s.head]=0;
            s.head=(s.head+1)%capacity;
        }
        s.size-=n;
        if (count>n) std::fill(dest+n,dest+count,std::int16_t{0});
        return n;
    }
    std::size_t available(vb_channel ch) { return state(ch).size; }
    std::size_t free_samples(vb_channel ch) {
        const auto& s=state(ch);
        return capacity-s.size-s.partial_size;
    }
    void clear(vb_channel ch) {
        auto& s=state(ch);
        s=State{};
        check(vb_set_mode(engine_.get(),ch,VB_MUTED));
        check(vb_set_mode(engine_.get(),ch,VB_ORIGINAL));
    }
private:
    struct State {
        std::array<std::int16_t,capacity> queue{};
        std::array<std::int16_t,VB_FRAME_SAMPLES> partial{};
        std::size_t head=0,size=0,partial_size=0;
    };
    std::unique_ptr<vb_engine,decltype(&vb_destroy)> engine_;
    std::array<State,2> states_{};
    State& state(vb_channel ch) {
        if (ch!=VB_MIC && ch!=VB_REMOTE) throw std::invalid_argument("Invalid channel");
        return states_[static_cast<std::size_t>(ch)];
    }
    static void check(vb_result result) {
        if(result!=VB_OK) throw std::runtime_error("PCM core rejected frame");
    }
};
}
#endif
