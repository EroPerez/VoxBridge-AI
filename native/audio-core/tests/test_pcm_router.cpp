#include "pcm_router.hpp"
#include <array>
#include <cassert>
#include <iostream>

int main() {
    vox::PcmRouter router;
    std::array<std::int16_t,320> mic{},remote{},out{};
    mic.fill(123);remote.fill(-456);
    router.ingest(VB_MIC,mic.data(),19);
    assert(router.pull(VB_MIC,out.data(),320)==0);
    for(auto x:out)assert(x==0);
    router.ingest(VB_MIC,mic.data()+19,301);
    router.ingest(VB_REMOTE,remote.data(),320);
    assert(router.pull(VB_REMOTE,out.data(),320)==320);
    assert(out==remote);
    assert(router.pull(VB_MIC,out.data(),100)==100);
    for(std::size_t i=0;i<100;++i)assert(out[i]==123);
    assert(router.pull(VB_MIC,out.data(),320)==220);
    for(std::size_t i=0;i<out.size();++i)assert(out[i]==(i<220?123:0));
    router.ingest(VB_MIC,nullptr,320,true);
    assert(router.pull(VB_MIC,out.data(),320)==320);
    for(auto x:out)assert(x==0);
    router.ingest(VB_MIC,mic.data(),319);
    router.clear(VB_MIC);
    router.ingest(VB_MIC,mic.data(),1);
    assert(router.pull(VB_MIC,out.data(),320)==0);
    router.clear(VB_MIC);
    for(int i=0;i<8;++i)router.ingest(VB_MIC,mic.data(),320);
    bool overflow=false;
    try{router.ingest(VB_MIC,mic.data(),1);}catch(const std::runtime_error&){overflow=true;}
    assert(overflow);
    for(int i=0;i<8;++i){assert(router.pull(VB_MIC,out.data(),320)==320);assert(out==mic);}
    assert(router.pull(VB_MIC,out.data(),320)==0);
    // Wrap and queue partial output, then successfully clear the independent route.
    for(int i=0;i<12;++i){router.ingest(VB_REMOTE,remote.data(),320);assert(router.pull(VB_REMOTE,out.data(),320)==320);assert(out==remote);}
    router.ingest(VB_MIC,mic.data(),320);
    router.ingest(VB_REMOTE,remote.data(),320);
    router.clear(VB_MIC);
    assert(router.pull(VB_MIC,out.data(),320)==0);
    assert(router.pull(VB_REMOTE,out.data(),320)==320);assert(out==remote);
    std::cout<<"PCM router: packet assembly, duplex isolation, silence, overflow, wrap and reset passed\n";
}
