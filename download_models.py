"""Fetch only the requested text or English speech model and verify its local files."""

import argparse
import hashlib
from pathlib import Path

from huggingface_hub import HfApi, hf_hub_download

import model_catalog as catalog


def download(repo: str, revision: str, destination: Path, names: list[str]) -> None:
    metadata = HfApi().model_info(repo, revision=revision, files_metadata=True)
    by_name = {f.rfilename: f for f in metadata.siblings}
    for name in names:
        file = by_name[name]
        path = hf_hub_download(repo, name, revision=revision, local_dir=destination)
        print(f"Checking {name}...")
        if file.lfs:
            with open(path, "rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != file.lfs.sha256:
                    raise ValueError(f"SHA-256 mismatch. Move {path} aside and rerun setup.")
        elif Path(path).stat().st_size != file.size:
            raise ValueError(f"Incorrect size for {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=("all", "chatterbox", "turbo", "qwen4"))
    args = parser.parse_args()
    if args.model in ("all", "chatterbox"):
        download(catalog.CHATTERBOX_REPO, catalog.CHATTERBOX_REVISION, catalog.CHATTERBOX_DIR,
                 list(catalog.CHATTERBOX_FILES))
    if args.model in ("all", "turbo"):
        download(catalog.TURBO_REPO, catalog.TURBO_REVISION, catalog.TURBO_DIR, list(catalog.TURBO_FILES))
    if args.model in ("all", "qwen4"):
        download(catalog.QWEN_REPO, catalog.QWEN_REVISION, catalog.MODELS,
                 [p.relative_to(catalog.MODELS).as_posix() for p in catalog.QWEN_SHARDS])
