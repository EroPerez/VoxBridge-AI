"""Download the NeuTTS Mini 1 voice-cloning weights on explicit consent.

Exists as its own module so the frozen executable can run it through the
--vb-run dispatch: a frozen binary has no interpreter for `python -c`.

The repo is gated: the download needs the user's Hugging Face token (HF_TOKEN
or an earlier `hf auth login`) after accepting the model's terms.
"""
import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True, type=Path)
    args = parser.parse_args()
    from .model_studio import NEUTTS_MODEL, NEUTTS_FILES
    from huggingface_hub import snapshot_download
    args.target.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo_id=NEUTTS_MODEL,
                      allow_patterns=list(NEUTTS_FILES),
                      local_dir=str(args.target))
    print("Downloading NeuTTS model: listo")


if __name__ == "__main__":
    main()