"""Replace the bodies of the contact-only engine functions.

usage: python3 -B make_patches.py <dir with copies>
Each listed function's body (from its signature line to the first '}' in column 0) is replaced
by a body that has no contact code. All of them are reached only with d->ncon > 0, which the
collision stub never produces, so outputs are unchanged."""
import sys
from pathlib import Path

REPL = {
    'engine_core_constraint.c': [
        ('void mj_instantiateContact(const mjModel* m, mjData* d) {',
         '  // d54: contact constraint instantiation removed (no contact rows can be created)\n'
         '  (void)m;\n  (void)d;\n'),
        ('static int mj_nc(const mjModel* m, mjData* d, int* nnz) {',
         '  // d54: contact rows are never counted\n  (void)m;\n  (void)d;\n  (void)nnz;\n'
         '  return 0;\n'),
    ],
    'engine_passive.c': [
        ('int mj_contactPassive(const mjModel* m, mjData* d) {',
         '  // d54: passive contact forces removed\n  (void)m;\n  (void)d;\n  return 0;\n'),
    ],
    'engine_core_util.c': [
        ('void mj_contactForce(const mjModel* m, const mjData* d, int id, mjtNum result[6]) {',
         '  // d54: contact force extraction removed\n  (void)m;\n  (void)d;\n  (void)id;\n'
         '  mju_zero(result, 6);\n'),
    ],
}


REPL['engine_support.c'] = [
    ('mjtNum mj_geomDistance(const mjModel* m, const mjData* d, int geom1, int geom2, mjtNum distmax,',
     None),  # two-line signature, handled below
]
SUPPORT_DROP_INCLUDES = ('#include "engine/engine_collision_convex.h"',
                         '#include "engine/engine_collision_gjk.h"',
                         '#include "engine/engine_collision_primitive.h"')
SUPPORT_CCD_START = ('static mjtNum mj_geomDistanceCCD(const mjModel* m, const mjData* d, int g1, int g2,')


def patch_support(root):
    lines = (root / 'engine_support.c').read_text().split('\n')
    for inc in SUPPORT_DROP_INCLUDES:
        lines.remove(inc)
    # delete the nativeccd helper (comment line above it, signature, body)
    s = lines.index(SUPPORT_CCD_START)
    assert lines[s - 1].startswith('// returns the smallest distance between two geoms (using nativeccd)')
    e = next(i for i in range(s + 1, len(lines)) if lines[i] == '}')
    del lines[s - 1:e + 2]
    # mj_geomDistance: signature spans two lines; body replaced by an engine error
    s = lines.index(REPL['engine_support.c'][0][0])
    assert lines[s + 1].strip() == 'mjtNum fromto[6]) {'
    e = next(i for i in range(s + 2, len(lines)) if lines[i] == '}')
    lines[s + 2:e] = ['  // d54: geom distance (narrow-phase collision) removed',
                      '  (void)m;', '  (void)d;', '  (void)geom1;', '  (void)geom2;',
                      '  if (fromto) mju_zero(fromto, 6);',
                      '  mjERROR("d54support: geom distance is not available");',
                      '  return distmax;']
    (root / 'engine_support.c').write_text('\n'.join(lines))


def main():
    root = Path(sys.argv[1])
    patch_support(root)
    for name, items in REPL.items():
        if name == 'engine_support.c':
            continue
        lines = (root / name).read_text().split('\n')
        for sig, body in items:
            idx = [i for i, l in enumerate(lines) if l == sig]
            assert len(idx) == 1, (name, sig, idx)
            start = idx[0]
            end = next(i for i in range(start + 1, len(lines)) if lines[i] == '}')
            lines[start + 1:end] = body.rstrip('\n').split('\n')
        (root / name).write_text('\n'.join(lines))


if __name__ == '__main__':
    main()
