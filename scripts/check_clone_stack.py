"""Import the whole XTTS clone stack inside a frozen binary.

The clone installer variant bundles torch/Coqui; packaging gaps in the frozen
bundle (partial directories the import system reads as namespace packages)
only surface at runtime. This check runs through the --vb-run dispatch so CI
exercises the actual executable, never the build environment.
"""
import importlib
import sys


def main():
    for module in ("numpy", "packaging.version", "certifi", "regex", "soundfile",
                   "monotonic_alignment_search", "sympy", "networkx", "filelock",
                   "jinja2", "transformers", "torch", "torchaudio", "torchcodec",
                   "librosa", "TTS.api"):
        importlib.import_module(module)
    import numpy
    import torch
    print("Clone runtime imports OK (numpy %s, torch %s)" % (numpy.__version__, torch.__version__))
    return 0


if __name__ == "__main__":
    sys.exit(main())