"""Import the whole NeuTTS clone stack inside a frozen binary.

The clone installer variant bundles NeuTTS; packaging gaps in the frozen
bundle (partial directories the import system reads as namespace packages)
only surface at runtime. This check runs through the --vb-run dispatch so CI
exercises the actual executable, never the build environment.
"""
import importlib
import sys


def main():
    for module in ("neutts", "numpy", "soundfile", "huggingface_hub", "filelock"):
        importlib.import_module(module)
    import neutts
    from importlib.metadata import version
    print("Clone runtime imports OK (neutts %s)" % version("neutts"))
    if len(sys.argv) > 1:  # optional: synthesize with a clone profile inside the binary
        from pathlib import Path
        from voxbridge.providers import load_config, VoiceClone
        cfg, base = load_config(Path(sys.argv[1]))
        voice = VoiceClone(cfg["tts"], base)
        for language, text in (("es", "Hola, ¿cómo estás hoy?"), ("en", "Hello there.")):
            chunks = list(voice.speak_stream(text, language))
            print("synth", language, len(chunks), sum(map(len, chunks)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())