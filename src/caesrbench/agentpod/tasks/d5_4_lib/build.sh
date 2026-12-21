#!/bin/bash
# Build the D5.4 component library (final recipe; host compiles only, never runs the result).
# usage: build.sh <mujoco-3.3.7 source dir> <model_stripped.mjb> <out dir>
#   mujoco source: git clone --depth 1 --branch 3.3.7 https://github.com/google-deepmind/mujoco
#                  (commit f1d45bd5422c74beddfb0d1deb590a02583d21de); no third-party sources needed.
#   toolchain: gcc/g++ 11.4 (Ubuntu 22.04), GNU ld; TMPDIR must point at a budgeted directory.
set -euo pipefail
RECIPE=$(cd "$(dirname "$0")" && pwd)
MJ=$(readlink -f "$1"); MODEL=$(readlink -f "$2"); B=$3
[ "$(git -C "$MJ" rev-parse HEAD)" = f1d45bd5422c74beddfb0d1deb590a02583d21de ] || { echo "wrong MuJoCo commit" >&2; exit 1; }
if [ -e "$B" ]; then echo "out dir $B exists" >&2; exit 1; fi
mkdir -p "$B/src/engine" "$B/src/thread" "$B/obj" "$B/out"
B=$(readlink -f "$B")
ENGINE=(engine_callback.c engine_core_constraint.c engine_core_smooth.c engine_core_util.c
        engine_derivative.c engine_forward.c engine_init.c engine_island.c engine_io.c
        engine_memory.c engine_name.c engine_passive.c engine_sensor.c engine_solver.c
        engine_support.c engine_util_blas.c engine_util_container.c engine_util_errmem.c
        engine_util_misc.c engine_util_solve.c engine_util_sparse.c engine_util_spatial.c)
cp "$MJ"/src/engine/*.h "$B/src/engine/"
cp "$MJ"/src/thread/thread_pool.h "$MJ"/src/thread/thread_task.h "$B/src/thread/"
for f in "${ENGINE[@]}"; do cp "$MJ/src/engine/$f" "$B/src/engine/$f"; done
for p in engine_core_constraint.c engine_passive.c engine_core_util.c engine_support.c; do
  patch --no-backup-if-mismatch -s -p1 -d "$B/src/engine" < "$RECIPE/patches/$p.diff"
done
cp "$RECIPE"/src/d54support.c "$RECIPE"/src/stubs.c "$RECIPE"/src/exports.map "$B/src/"
# r3: engine names removed from error/log strings (scrub_strings.py; behaviour unchanged)
python3 -B -I "$RECIPE/scrub_strings.py" "$B"
sed "s#@MODEL@#$MODEL#" "$RECIPE/src/model_blob.S.in" > "$B/src/model_blob.S"
# official MuJoCo flags (MujocoOptions.cmake, CheckAvxSupport.cmake, CMakeLists.txt; Release + IPO)
# + -fno-builtin-sin -fno-builtin-cos (keep separate sin/cos calls like the clang-built wheel;
#   gcc's sincos fusion changes last bits) + build-time hitch site ids (names are zeroed in the model)
CFLAGS=(-std=c11 -O3 -DNDEBUG -mavx -fPIC -fvisibility=hidden -fdata-sections -ffunction-sections
        -flto -ffp-contract=off -D_GNU_SOURCE -DCCD_STATIC_DEFINE -DMC_IMPLEM_ENABLE
        -DmjUSEPLATFORMSIMD -DMJ_STATIC -I"$MJ/include" -I"$B/src"
        -fno-builtin-sin -fno-builtin-cos -DD54_SITE_DOG=1 -DD54_SITE_CART=2)
printf '%s\n' "${CFLAGS[@]}" > "$B/out/cflags.txt"
OBJS=()
for f in "${ENGINE[@]}"; do gcc "${CFLAGS[@]}" -c "$B/src/engine/$f" -o "$B/obj/${f%.c}.o"; OBJS+=("$B/obj/${f%.c}.o"); done
gcc "${CFLAGS[@]}" -c "$B/src/d54support.c" -o "$B/obj/d54support.o"
gcc "${CFLAGS[@]}" -c "$B/src/stubs.c" -o "$B/obj/stubs.o"
gcc -c "$B/src/model_blob.S" -o "$B/obj/model_blob.o"
OBJS+=("$B/obj/d54support.o" "$B/obj/stubs.o" "$B/obj/model_blob.o")
LDFLAGS=(-shared -flto=16 -O3 -mavx -ffp-contract=off -fPIC -Wl,--gc-sections -Wl,-z,defs
         -Wl,-z,now -Wl,-z,relro -Wl,--version-script="$B/src/exports.map" -static-libgcc
         -Wl,-Map="$B/out/link.map" -Wl,-soname,libd54support.so)
printf '%s\n' "${LDFLAGS[@]}" > "$B/out/ldflags.txt"
gcc "${LDFLAGS[@]}" -o "$B/out/libd54support.unstripped.so" "${OBJS[@]}" -lm
strip --strip-all -o "$B/out/libd54support.so" "$B/out/libd54support.unstripped.so"
cp "$RECIPE/d54support.py" "$B/out/"
nm -D --defined-only "$B/out/libd54support.so" > "$B/out/exports.txt"
sha256sum "$B/out/libd54support.so" "$B/out/libd54support.unstripped.so" "$MODEL" > "$B/out/sha256.txt"
cat "$B/out/sha256.txt"
