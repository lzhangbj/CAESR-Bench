# Current native support sources

These are the exact PBD wrapper and contact-dispatch sources used by the admitted `native_d` binary. The current adapter is `../native.cpp`; the public ABI is `../interface.h`. The wrapper contains no fluid solver; contact responses dispatch to the submitted plugin.

Original provenance and commands remain unchanged in `artifacts/d5_5/gpu_plugin_20261023/native_d/receipt.json`. Source relocation hashes are recorded by `artifacts/d5_5/cleanup_20261026`. `../build_native.py` takes explicit qualified upstream source/build/archive inputs and writes a new output directory. It verifies the modified simulation archive against the original receipt. The qualified binary in the frozen public package remains authoritative; a new build is not automatically admitted. SPlisHSPlasH 2.18.1 upstream provenance and license are in `../../d5_5_gpu/`.
