"""CoreAudio via PortAudio, using two independently selected virtual cables."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from voxbridge.live import LiveProcessor
from voxbridge.pipeline import Route, FRAME, MAX_RESULT


def devices(sd):
    result = {"sources": [], "sinks": []}
    apis = sd.query_hostapis()
    for i, d in enumerate(sd.query_devices()):
        if apis[d["hostapi"]]["name"] != "Core Audio":
            continue
        for group, key in (("sources", "max_input_channels"), ("sinks", "max_output_channels")):
            if d[key] > 0:
                result[group].append({"id": str(i), "name": d["name"]})
    return result


def validate(sd, ids):
    if len(set(ids)) != 4:
        raise ValueError("Four distinct CoreAudio endpoints are required")
    available = devices(sd)
    for i, identifier in enumerate(ids):
        group = "sources" if i < 2 else "sinks"
        if not any(d["id"] == str(identifier) for d in available[group]):
            raise ValueError("Selected CoreAudio endpoint unavailable")
        check = sd.check_input_settings if i < 2 else sd.check_output_settings
        check(device=identifier, channels=1, dtype="int16", samplerate=16000)


def loop(inputs, outputs, processor, stopping=lambda: False, echo=None):
    from voxbridge.playback import PlaybackQueue
    from voxbridge.microphone import MicrophoneControl
    microphone = MicrophoneControl()
    pending = [PlaybackQueue(FRAME*8,0.3) if r.mode in ("original","captions") else PlaybackQueue(MAX_RESULT) for r in processor.routes]
    silence = bytes(FRAME)
    def clear_microphone():
        pending[0].clear()
        for _ in range(min(8, inputs[0].read_available // 320)):
            inputs[0].read(320)
    while not stopping():
        microphone.apply(processor, clear_microphone)
        for buffer in pending:buffer.check()
        for ch, stream in enumerate(inputs):
            if not stream.active:
                raise RuntimeError("Capture endpoint disconnected")
            if stream.read_available > 320 * 8:
                raise RuntimeError("Capture overflow; session stopped")
            for _ in range(min(8, stream.read_available // 320)):
                data, overflow = stream.read(320)
                if overflow or len(data) != FRAME:
                    raise RuntimeError("Capture overflow; session stopped")
                frame = bytes(data)
                pending[ch].extend(processor.accept(ch, echo.capture(frame) if echo is not None and ch == 0 else frame))
        for item in processor.drain():
            ch, pcm = item
            pending[ch].extend(pcm+bytes(-len(pcm) % FRAME),
                               phrase=getattr(item, "phrase", None))
        for ch, stream in enumerate(outputs):
            if not stream.active:
                raise RuntimeError("Playback endpoint disconnected")
            for _ in range(min(4, stream.write_available // 320)):
                if len(pending[ch]) >= FRAME:
                    frame = pending[ch].peek(FRAME)
                    pending[ch].consume(FRAME)
                else:
                    frame = silence
                if stream.write(frame):
                    raise RuntimeError("Playback underflow; session stopped")
                if echo is not None and ch == 1:
                    echo.rendered(frame)
        time.sleep(.005)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("devices", "start"))
    for name in ("mic", "call-speaker", "send", "headphones"):
        parser.add_argument("--" + name, type=int)
    parser.add_argument("--config")
    parser.add_argument("--my-language", choices=("en", "es"), default="es")
    parser.add_argument("--their-language", choices=("en", "es"), default="en")
    for mode in ("out-mode", "in-mode"):
        parser.add_argument("--" + mode, choices=("translate", "normalize", "captions", "original", "mute"), default="translate")
    for flag in ("confirm-processed-audio", "confirm-original-audio", "allow-cloud", "show-captions", "json-events"):
        parser.add_argument("--" + flag, action="store_true")
    parser.add_argument("--echo-delay-ms", type=int)
    parser.add_argument("--vad-silence-ms", type=int, default=400,
                        help="Trailing silence that closes a phrase (100-1000 ms)")
    parser.add_argument("--max-segment-ms", type=int, default=4000,
                        help="Maximum phrase length before a forced cut (160-8000 ms)")
    parser.add_argument("--stream-captions", action="store_true",
                        help="Emit live partial transcripts while a phrase is still being spoken")
    args = parser.parse_args()
    if sys.platform != "darwin":
        print("CoreAudio adapter requires macOS.", file=sys.stderr)
        return 1
    try:
        import sounddevice as sd
        if args.action == "devices":
            print(json.dumps(devices(sd)))
            return 0
        if not args.config or not args.confirm_processed_audio:
            raise ValueError("Explicit processing permission and config required")
        if {"original", "captions"} & {args.out_mode, args.in_mode} and not args.confirm_original_audio:
            raise ValueError("Original audio permission required")
        ids = (args.mic, args.call_speaker, args.send, args.headphones)
        if any(i is None or i < 0 for i in ids):
            raise ValueError("Explicit audio device IDs required")
        validate(sd, ids)
        routes = (Route(args.my_language, args.their_language, args.out_mode),
                  Route(args.their_language, args.my_language, args.in_mode, theirs=True))
        with ExitStack() as stack:
            processor = LiveProcessor(args.config, args.allow_cloud, routes, show_captions=args.show_captions, json_events=args.json_events, silence_ms=args.vad_silence_ms, stream_captions=args.stream_captions, max_segment_ms=args.max_segment_ms)
            stack.callback(processor.close)
            validate(sd, ids)
            options = dict(samplerate=16000, blocksize=320, channels=1, dtype="int16", latency="low")
            def open_stream(kind, identifier):
                stream = kind(device=identifier, **options)
                stack.callback(stream.close)
                return stream
            inputs = [open_stream(sd.RawInputStream, i) for i in ids[:2]]
            outputs = [open_stream(sd.RawOutputStream, i) for i in ids[2:]]
            for stream in inputs + outputs:
                stream.start()
                stack.callback(stream.abort)
            print("ACTIVE — CoreAudio routes; no automatic recording.", flush=True)
            echo = None
            if args.echo_delay_ms is not None:
                from voxbridge.echo import AcousticFilter
                echo = AcousticFilter(args.echo_delay_ms)
                stack.callback(echo.close)
            loop(inputs, outputs, processor, echo=echo)
        return 0
    except KeyboardInterrupt:
        return 0
    except (RuntimeError, ValueError, OSError, ImportError) as exc:
        print("VoxBridge:", exc, file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
