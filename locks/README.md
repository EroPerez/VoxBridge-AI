# Locked Python dependencies

`locks/*.txt` are the fully pinned, hash-verified resolutions of the
`requirements-*.txt` range files at the repository root. They are what CI and
`scripts/install_desktop.py` actually install:

```sh
python -m pip install --require-hashes -r locks/local.txt
```

Each lock is resolved with uv for every target the release matrix supports
(CPython 3.11 on Linux/macOS/Windows, x64 and arm64; macOS is resolved with a
14.0 deployment target, the floor for current torch wheels). Every entry lists
the SHA-256 of every PyPI file for that version, so `--require-hashes` verifies
downloads on all platforms and architectures.

- Entries **without** an environment marker install everywhere.
- Entries **with** a marker exist only when the resolver picked different
  versions per target (e.g. a newer release has no wheel for one architecture);
  each marked entry covers exactly the targets that resolved to it.
- If a whole requirements file is unsatisfiable on one target (e.g. torch >=2.9
  publishes no Intel macOS wheels, so `locks/clone.txt` cannot install there),
  the lock says so in its header and entries stay unmarked: installation on
  that target fails loudly, exactly like the range file always did.

## Rules

- Never edit a lock by hand; it is generated output.
- After changing a `requirements-*.txt` range file, regenerate and commit the
  locks in the same change:

  ```sh
  python scripts/update_locks.py        # or: make locks
  python scripts/update_locks.py local  # a single lock
  ```

  Requires `uv` on PATH (`pip install uv`; CI pins `uv==0.14.0`).

- The `Dependency supply chain` workflow (`.github/workflows/supply-chain.yml`)
  fails pull requests whose locks do not match their range files
  (`make lock-check`), audits every locked version with pip-audit against
  OSV, and a weekly scheduled job regenerates the locks and opens a refresh PR.
- Dependabot (`.github/dependabot.yml`) updates the range files only. It
  deliberately never sees these locks — Dependabot's pip detection matches
  files whose name contains "requirements", and the lock names do not — so a
  bot can never half-update a pinned, hashed lock.

Model weights are pinned separately (revision + SHA-256 manifests handled by
`scripts/install_models.py`); these locks cover pip packages only.