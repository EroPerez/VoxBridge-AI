"""Download the XTTS voice-cloning weights on explicit consent.

Exists as its own module so the frozen executable can run it through the
--vb-run dispatch: a frozen binary has no interpreter for `python -c`.
"""
import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True, type=Path)
    args = parser.parse_args()
    from .model_studio import XTTS_MODEL, XTTS_REVISION
    from huggingface_hub import snapshot_download
    args.target.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo_id=XTTS_MODEL, revision=XTTS_REVISION,
                      local_dir=str(args.target))
    print("Downloading XTTS model: listo")


if __name__ == "__main__":
    main()