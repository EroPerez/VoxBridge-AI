"""Generate a local WAV from stdin without text in argv or persistent files."""
import sys
from .providers import load_providers, text_limit, wav_bytes


def main():
    if len(sys.argv) != 3 or sys.argv[2] not in ("en", "es"):
        return 2
    try:
        text = text_limit(sys.stdin.buffer.read(16001).decode("utf-8"))
        providers = load_providers(sys.argv[1], False, ("tts",))
        sys.stdout.buffer.write(wav_bytes(providers.tts.speak(text, sys.argv[2])))
        return 0
    except Exception as exc:
        # Curated reason only (ProviderError text with paths removed); anything
        # else stays generic so text and file paths never reach diagnostics.
        from .live import safe_detail
        detail = safe_detail(exc) or type(exc).__name__
        print("Speech preview failed: " + detail, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
