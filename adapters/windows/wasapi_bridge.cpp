#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <functiondiscoverykeys_devpkey.h>
#include <wrl/client.h>
#include <propvarutil.h>

#include "pcm_router.hpp"
#include <algorithm>
#include <array>
#include <vector>
#include <cstring>
#include <atomic>
#include <chrono>
#include <iostream>
#include <map>
#include <sstream>
#include <string>
#include <thread>

using Microsoft::WRL::ComPtr;
using Clock=std::chrono::steady_clock;
namespace {
std::atomic_bool stopping{false};
BOOL WINAPI console_handler(DWORD type) {
    if(type==CTRL_C_EVENT || type==CTRL_BREAK_EVENT || type==CTRL_CLOSE_EVENT) {
        stopping.store(true,std::memory_order_relaxed); return TRUE;
    }
    return FALSE;
}
void check(HRESULT hr,const char* operation) {
    if(FAILED(hr)) {
        std::ostringstream s; s<<operation<<" failed (HRESULT 0x"<<std::hex
                               <<static_cast<unsigned long>(hr)<<")";
        throw std::runtime_error(s.str());
    }
}
struct ComApartment {
    ComApartment(){check(CoInitializeEx(nullptr,COINIT_MULTITHREADED),"CoInitializeEx");}
    ~ComApartment(){CoUninitialize();}
};
struct ConsoleControl {
    ConsoleControl(){if(!SetConsoleCtrlHandler(console_handler,TRUE)) throw std::runtime_error("Cannot install stop handler");}
    ~ConsoleControl(){SetConsoleCtrlHandler(console_handler,FALSE);}
};
struct TaskString {
    LPWSTR value=nullptr;
    ~TaskString(){CoTaskMemFree(value);}
};
struct PropValue {
    PROPVARIANT value{};
    ~PropValue(){PropVariantClear(&value);}
};
struct Endpoint {
    ComPtr<IMMDevice> device;
    void ensure_active() const {
        DWORD state=0; check(device->GetState(&state),"GetState");
        if(state!=DEVICE_STATE_ACTIVE) throw std::runtime_error("Selected endpoint no longer active");
    }
};
Endpoint select(IMMDeviceEnumerator& enumerator,const std::wstring& id,EDataFlow expected) {
    Endpoint endpoint;
    check(enumerator.GetDevice(id.c_str(),endpoint.device.GetAddressOf()),"GetDevice");
    ComPtr<IMMEndpoint> direction;
    check(endpoint.device.As(&direction),"IMMEndpoint");
    EDataFlow flow=eAll;
    check(direction->GetDataFlow(&flow),"GetDataFlow");
    if(flow!=expected) throw std::runtime_error("Wrong endpoint direction");
    endpoint.ensure_active(); return endpoint;
}
void list(IMMDeviceEnumerator& enumerator,EDataFlow flow) {
    ComPtr<IMMDeviceCollection> collection;
    check(enumerator.EnumAudioEndpoints(flow,DEVICE_STATE_ACTIVE,collection.GetAddressOf()),"EnumAudioEndpoints");
    UINT count=0; check(collection->GetCount(&count),"GetCount");
    std::wcout<<(flow==eCapture?L"CAPTURE":L"RENDER")<<L"\n";
    for(UINT i=0;i<count;++i) {
        ComPtr<IMMDevice> device;
        check(collection->Item(i,device.GetAddressOf()),"Item");
        TaskString id; check(device->GetId(&id.value),"GetId");
        ComPtr<IPropertyStore> properties;
        PropValue label;
        if(SUCCEEDED(device->OpenPropertyStore(STGM_READ,properties.GetAddressOf())))
            properties->GetValue(PKEY_Device_FriendlyName,&label.value);
        if(label.value.vt==VT_LPWSTR && label.value.pwszVal)
            std::wcout<<L"  "<<label.value.pwszVal<<L"\n";
        std::wcout<<L"    "<<id.value<<L"\n";
    }
}
class AudioStream {
public:
    AudioStream(const Endpoint& endpoint,bool capture,bool loopback) : capture_(capture) {
        check(endpoint.device->Activate(__uuidof(IAudioClient),CLSCTX_ALL,nullptr,
              reinterpret_cast<void**>(client_.GetAddressOf())),"Activate IAudioClient");
        WAVEFORMATEX format{};
        format.wFormatTag=WAVE_FORMAT_PCM;
        format.nChannels=1;
        format.nSamplesPerSec=VB_SAMPLE_RATE;
        format.wBitsPerSample=16;
        format.nBlockAlign=2;
        format.nAvgBytesPerSec=VB_SAMPLE_RATE*2;
        DWORD flags=AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM|AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY;
        if(loopback) flags|=AUDCLNT_STREAMFLAGS_LOOPBACK;
        // Shared-mode polling for Windows 10/11; request 40ms, actual buffer is negotiated.
        check(client_->Initialize(AUDCLNT_SHAREMODE_SHARED,flags,400000,0,&format,nullptr),"Initialize WASAPI");
        check(client_->GetBufferSize(&capacity_),"GetBufferSize");
        if(capacity_==0 || capacity_>vox::PcmRouter::capacity)
            throw std::runtime_error("Endpoint buffer outside supported latency budget");
        if(capture_) {
            check(client_->GetService(__uuidof(IAudioCaptureClient),
                  reinterpret_cast<void**>(capture_client_.GetAddressOf())),"GetService capture");
        } else {
            check(client_->GetService(__uuidof(IAudioRenderClient),
                  reinterpret_cast<void**>(render_client_.GetAddressOf())),"GetService render");
        }
    }
    ~AudioStream() {
        if(started_) client_->Stop();
        client_->Reset();
    }
    void start() {
        if(!capture_) {
            BYTE* bytes=nullptr;
            check(render_client_->GetBuffer(capacity_,&bytes),"Initial render buffer");
            check(render_client_->ReleaseBuffer(capacity_,AUDCLNT_BUFFERFLAGS_SILENT),"Initial silence");
        }
        check(client_->Start(),"Start audio stream"); started_=true;
    }
    // A mobile phrase is mono S16LE at 16 kHz. Never open a capture endpoint.
    void play_phrase() {
        std::array<BYTE, 32768> chunk{};
        const HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
        if (GetFileType(input) != FILE_TYPE_PIPE) throw std::runtime_error("Expected audio pipe");
        std::vector<BYTE> pcm;
        for (;;) {
            DWORD amount = 0;
            if (!ReadFile(input, chunk.data(), static_cast<DWORD>(chunk.size()), &amount, nullptr)) {
                if (GetLastError() == ERROR_BROKEN_PIPE) break;
                throw std::runtime_error("Audio pipe failed");
            }
            if (!amount) break;
            if (pcm.size() + amount > 800000) throw std::runtime_error("Phrase too long");
            pcm.insert(pcm.end(), chunk.data(), chunk.data() + amount);
        }
        if (pcm.empty() || pcm.size() % 2 != 0) throw std::runtime_error("Invalid PCM");
        start();
        std::size_t offset = 0;
        while (true) {
            UINT32 padding = 0;
            check(client_->GetCurrentPadding(&padding), "Phrase padding");
            if (padding > capacity_) throw std::runtime_error("Invalid padding");
            if (offset == pcm.size() && !padding) break;
            const auto remaining = static_cast<UINT32>((pcm.size() - offset) / 2);
            const UINT32 frames = std::min(capacity_ - padding, remaining);
            if (frames) {
                BYTE* data = nullptr;
                check(render_client_->GetBuffer(frames, &data), "Phrase buffer");
                std::memcpy(data, pcm.data() + offset, frames * 2u);
                check(render_client_->ReleaseBuffer(frames, 0), "Phrase playback");
                offset += frames * 2u;
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(4));
        }
    }
    bool capture(vox::PcmRouter& router,vb_channel ch) {
        bool received=false;
        for(unsigned iteration=0;iteration<64;++iteration) {
            UINT32 packet=0;
            check(capture_client_->GetNextPacketSize(&packet),"GetNextPacketSize");
            if(!packet) return received;
            BYTE* data=nullptr; UINT32 frames=0; DWORD flags=0;
            check(capture_client_->GetBuffer(&data,&frames,&flags,nullptr,nullptr),"Capture GetBuffer");
            try {
                if((flags&AUDCLNT_BUFFERFLAGS_DATA_DISCONTINUITY) && received_any_)
                    throw std::runtime_error("Capture discontinuity; stopped");
                if(flags&AUDCLNT_BUFFERFLAGS_DATA_DISCONTINUITY) router.clear(ch);
                router.ingest(ch,reinterpret_cast<const std::int16_t*>(data),frames,
                              (flags&AUDCLNT_BUFFERFLAGS_SILENT)!=0);
            } catch(...) {
                capture_client_->ReleaseBuffer(frames);
                throw;
            }
            check(capture_client_->ReleaseBuffer(frames),"Capture ReleaseBuffer");
            received_any_=true;
            received=true;
        }
        throw std::runtime_error("Capture queue did not drain; stopped");
    }
    void render(vox::PcmRouter& router,vb_channel ch) {
        UINT32 padding=0;
        check(client_->GetCurrentPadding(&padding),"GetCurrentPadding");
        if(padding>capacity_) throw std::runtime_error("Invalid render padding");
        auto n=capacity_-padding;
        if(!n) return;
        BYTE* data=nullptr;
        check(render_client_->GetBuffer(n,&data),"Render GetBuffer");
        std::size_t produced=0;
        try {
            if(!data) throw std::runtime_error("Null WASAPI render buffer");
            produced=router.pull(ch,reinterpret_cast<std::int16_t*>(data),n);
        } catch(...) {
            render_client_->ReleaseBuffer(n,AUDCLNT_BUFFERFLAGS_SILENT);
            throw;
        }
        check(render_client_->ReleaseBuffer(n,produced?0:AUDCLNT_BUFFERFLAGS_SILENT),"Render ReleaseBuffer");
    }
private:
    bool capture_,started_=false,received_any_=false;
    UINT32 capacity_=0;
    ComPtr<IAudioClient> client_;
    ComPtr<IAudioCaptureClient> capture_client_;
    ComPtr<IAudioRenderClient> render_client_;
};
// DLL session owns COM and all audio interfaces on the calling thread.
class WindowsSession {
public:
    WindowsSession(const wchar_t* mic,const wchar_t* call,const wchar_t* send,const wchar_t* headphones) {
        if(!mic || !call || !send || !headphones || !*mic || !*call || !*send || !*headphones)
            throw std::invalid_argument("Explicit endpoint IDs required");
        std::wstring a=call,b=send,c=headphones;
        if(a==b || a==c || b==c)throw std::invalid_argument("Render endpoints must be distinct");
        check(CoCreateInstance(__uuidof(MMDeviceEnumerator),nullptr,CLSCTX_ALL,
                              IID_PPV_ARGS(enumerator_.GetAddressOf())),"MMDeviceEnumerator");
        endpoints_={select(*enumerator_.Get(),mic,eCapture),select(*enumerator_.Get(),call,eRender),
                    select(*enumerator_.Get(),send,eRender),select(*enumerator_.Get(),headphones,eRender)};
        mic_=std::make_unique<AudioStream>(endpoints_[0],true,false);
        remote_=std::make_unique<AudioStream>(endpoints_[1],true,true);
        send_=std::make_unique<AudioStream>(endpoints_[2],false,false);
        headphones_=std::make_unique<AudioStream>(endpoints_[3],false,false);
        send_->start();headphones_->start();mic_->start();remote_->start();
        last_mic_=last_remote_=last_check_=Clock::now();
    }
    void step() {
        const auto now=Clock::now();
        if(now-last_check_>=std::chrono::milliseconds(200)) {
            for(const auto& endpoint:endpoints_)endpoint.ensure_active();
            last_check_=now;
        }
        if(mic_->capture(capture_,VB_MIC))last_mic_=now;
        else if(now-last_mic_>=std::chrono::milliseconds(160)){capture_.clear(VB_MIC);last_mic_=now;}
        if(remote_->capture(capture_,VB_REMOTE))last_remote_=now;
        else if(now-last_remote_>=std::chrono::milliseconds(160)){capture_.clear(VB_REMOTE);last_remote_=now;}
        send_->render(playback_,VB_MIC);headphones_->render(playback_,VB_REMOTE);
    }
    bool take(vb_channel ch,std::int16_t* output) {
        if(!output)throw std::invalid_argument("Null capture target");
        if(capture_.available(ch)<VB_FRAME_SAMPLES)return false;
        return capture_.pull(ch,output,VB_FRAME_SAMPLES)==VB_FRAME_SAMPLES;
    }
    bool submit(vb_channel ch,const std::int16_t* input) {
        if(!input)throw std::invalid_argument("Null playback input");
        if(playback_.free_samples(ch)<VB_FRAME_SAMPLES)return false;
        playback_.ingest(ch,input,VB_FRAME_SAMPLES);
        return true;
    }
    bool unhealthy=false;
private:
    ComApartment com_;
    ComPtr<IMMDeviceEnumerator> enumerator_;
    std::array<Endpoint,4> endpoints_{};
    vox::PcmRouter capture_,playback_;
    std::unique_ptr<AudioStream> mic_,remote_,send_,headphones_;
    Clock::time_point last_mic_,last_remote_,last_check_;
};
void usage() {
    std::wcout<<L"voxbridge-wasapi devices\n"
              <<L"voxbridge-wasapi start --mic ID --call-speaker ID --send ID --headphones ID --confirm-original-audio\n";
}
void run(IMMDeviceEnumerator& enumerator,int argc,wchar_t** argv) {
    std::map<std::wstring,std::wstring> values;
    bool consent=false;
    for(int i=2;i<argc;++i) {
        std::wstring flag=argv[i];
        if(flag==L"--confirm-original-audio") {
            if(consent) throw std::runtime_error("Duplicate confirmation");
            consent=true;continue;
        }
        if(flag!=L"--mic" && flag!=L"--call-speaker" && flag!=L"--send" && flag!=L"--headphones")
            throw std::runtime_error("Unknown flag");
        if(i+1>=argc || !*argv[i+1] || std::wstring(argv[i+1]).rfind(L"--",0)==0 ||
           !values.emplace(flag,argv[i+1]).second) throw std::runtime_error("Missing or repeated endpoint ID");
        ++i;
    }
    if(!consent || values.size()!=4) throw std::runtime_error("Four explicit endpoint IDs and consent are required");
    auto& mic=values.at(L"--mic");
    auto& call=values.at(L"--call-speaker");
    auto& send=values.at(L"--send");
    auto& headphones=values.at(L"--headphones");
    if(call==send || call==headphones || send==headphones)
        throw std::runtime_error("Render endpoints must be distinct");
    const auto a=select(enumerator,mic,eCapture), b=select(enumerator,call,eRender),
               c=select(enumerator,send,eRender), d=select(enumerator,headphones,eRender);
    vox::PcmRouter router;
    AudioStream microphone(a,true,false), remote(b,true,true), outgoing(c,false,false), playback(d,false,false);
    ConsoleControl control;
    outgoing.start(); playback.start(); microphone.start(); remote.start();
    std::wcout<<L"ACTIVE - original audio, no recording. Ctrl+C to stop.\n"<<std::flush;
    auto last_mic=Clock::now(),last_remote=last_mic,last_check=last_mic;
    while(!stopping.load(std::memory_order_relaxed)) {
        const auto now=Clock::now();
        if(now-last_check>=std::chrono::milliseconds(200)) {
            a.ensure_active(); b.ensure_active(); c.ensure_active(); d.ensure_active(); last_check=now;
        }
        if(microphone.capture(router,VB_MIC)) last_mic=now;
        else if(now-last_mic>=std::chrono::milliseconds(160)) { router.clear(VB_MIC); last_mic=now; }
        if(remote.capture(router,VB_REMOTE)) last_remote=now;
        else if(now-last_remote>=std::chrono::milliseconds(160)) { router.clear(VB_REMOTE); last_remote=now; }
        outgoing.render(router,VB_MIC); playback.render(router,VB_REMOTE);
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
    }
    std::wcout<<L"Stopped. Restore original devices in the meeting app.\n";
}
}
extern "C" {
__declspec(dllexport) void* vb_windows_create(const wchar_t* mic,const wchar_t* call,
    const wchar_t* send,const wchar_t* headphones) noexcept {
    try{return new WindowsSession(mic,call,send,headphones);}
    catch(...){return nullptr;}
}
__declspec(dllexport) void vb_windows_destroy(void* handle) noexcept {delete static_cast<WindowsSession*>(handle);}
__declspec(dllexport) int vb_windows_step(void* handle) noexcept {
    auto* s=static_cast<WindowsSession*>(handle);
    if(!s || s->unhealthy)return -1;
    try{s->step();return 0;}catch(...){s->unhealthy=true;return -1;}
}
__declspec(dllexport) int vb_windows_take(void* handle,int channel,std::int16_t* out) noexcept {
    auto* s=static_cast<WindowsSession*>(handle);
    if(!s || s->unhealthy || channel<0 || channel>1)return -1;
    try{return s->take(static_cast<vb_channel>(channel),out)?1:0;}catch(...){s->unhealthy=true;return -1;}
}
__declspec(dllexport) int vb_windows_submit(void* handle,int channel,const std::int16_t* in) noexcept {
    auto* s=static_cast<WindowsSession*>(handle);
    if(!s || s->unhealthy || channel<0 || channel>1)return -1;
    try{return s->submit(static_cast<vb_channel>(channel),in)?1:0;}catch(...){s->unhealthy=true;return -1;}
}
}
int wmain(int argc,wchar_t** argv) {
    if(argc==1 || (argc==2 && std::wstring(argv[1])==L"--help")) {usage(); return 0;}
    try {
        ComApartment com;
        ComPtr<IMMDeviceEnumerator> enumerator;
        check(CoCreateInstance(__uuidof(MMDeviceEnumerator),nullptr,CLSCTX_ALL,
                              IID_PPV_ARGS(enumerator.GetAddressOf())),"MMDeviceEnumerator");
        if(argc==2 && std::wstring(argv[1])==L"devices") {
            list(*enumerator.Get(),eCapture);list(*enumerator.Get(),eRender);
        } else if(argc==3 && std::wstring(argv[1])==L"meeting-output") {
            const auto endpoint = select(*enumerator.Get(),argv[2],eRender);
            AudioStream stream(endpoint,false,false);
            stream.play_phrase();
        } else if(std::wstring(argv[1])==L"start") run(*enumerator.Get(),argc,argv);
        else {usage();return 2;}
        return 0;
    } catch(const std::exception& e) {std::cerr<<"VoxBridge: "<<e.what()<<"\n";return 1;}
}
