"""r3: remove engine names from the error/log STRINGS of the copied sources (behaviour unchanged:
the library's error handler ignores message texts, and caller names are used only in messages).
usage: python3 -B scrub_strings.py <build dir with src/engine, src/stubs.c>   (called by build.sh)
Each replacement must match exactly the stated number of times."""
import re
import sys
from pathlib import Path
B = Path(sys.argv[1]) / 'src'
EDITS = [
    ('engine/engine_util_errmem.h', 'strlen(__func__)', 'strlen("op")', 1),          # mjERROR caller prefix
    ('engine/engine_util_errmem.h', 'strncpy(_errbuf, __func__,', 'strncpy(_errbuf, "op",', 1),
    ('engine/engine_memory.h', '_Alignof(type), __func__, __LINE__)', '_Alignof(type), "op", __LINE__)', 1),
    ('engine/engine_util_errmem.c', '"MUJOCO_LOG.TXT"', '"component.log"', 1),
    ('engine/engine_memory.c', '"mj_stackAlloc: out of memory, stack overflow%s\\n"', '"stack: out of memory%s\\n"', 1),
    ('engine/engine_memory.c', '"mj_markStack %s has no corresponding mj_freeStack (detected %s)"',
     '"stack mark %s has no corresponding release (detected %s)"', 1),
    ('stubs.c', 'mju_error("d54support: " #name " is not available")', 'mju_error("d54support: operation not available")', 1),
]
for rel, old, new, n in EDITS:
    p = B / rel
    t = p.read_text()
    if t.count(old) != n:
        sys.exit(f'scrub: {rel}: expected {n} x {old!r}, found {t.count(old)}')
    p.write_text(t.replace(old, new))
# then: engine type names inside string literals of the compiled C sources (messages only), e.g.
# "could not allocate mjModel" -> "could not allocate model"; #include lines are not touched.
LIT = re.compile(r'"(?:[^"\\\n]|\\.)*"')
TOK = re.compile(r'\bmj[A-Za-z_]+')
NAMES = {'mjModel': 'model', 'mjData': 'data'}
generic = {}
for p in sorted([*(B / 'engine').glob('*.c'), *(B / 'engine').glob('*.h'), B / 'stubs.c', B / 'd54support.c']):
    lines = p.read_text().split('\n')
    n = 0
    for i, line in enumerate(lines):
        if line.lstrip().startswith('#include'):
            continue
        def lit(mo):
            nonlocal_n[0] += len(TOK.findall(mo.group(0)))
            return TOK.sub(lambda t: NAMES.get(t.group(0), 'op'), mo.group(0))
        nonlocal_n = [0]
        lines[i] = LIT.sub(lit, line)
        n += nonlocal_n[0]
    if n:
        p.write_text('\n'.join(lines))
        generic[p.name] = n
print(f'scrub: {len(EDITS)} exact string edits; generic literal tokens replaced: {generic}')
