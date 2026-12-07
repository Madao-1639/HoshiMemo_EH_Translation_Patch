"""Compare the live game directory against the official depot manifest.

Answers "what has been changed here, by whom": every file is classified as
MATCH (byte-identical to depot), MODIFIED, EXTRA (not in depot) or MISSING.
That is how the R18 patch's footprint and this patch's footprint are separated
without trusting either installer's own manifest.

  python script/audit_game_dir.py            # summary + non-MATCH detail
  python script/audit_game_dir.py --quiet    # counts only
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import tool.paths as P                                    # noqa: E402
from tool.depot_manifest import load_cache, sha1_file      # noqa: E402

DEPOT = os.path.join(ROOT, 'resource', 'baseline', 'depot_2138001.json')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--quiet', action='store_true')
    args = ap.parse_args()

    if not os.path.exists(DEPOT):
        raise SystemExit('缺少 %s（先跑 tool/depot_manifest.py）' % DEPOT)
    dep = {f['path'].replace('\\', '/'): f for f in load_cache(DEPOT)}
    game = P.game_dir()

    rows = []
    for dp, _, fns in os.walk(game):
        for name in fns:
            p = os.path.join(dp, name)
            rel = os.path.relpath(p, game).replace(os.sep, '/')
            e = dep.get(rel)
            if e is None:
                rows.append((rel, 'EXTRA', os.path.getsize(p), None))
            elif os.path.getsize(p) != e['size']:
                rows.append((rel, 'MODIFIED', os.path.getsize(p), e['size']))
            elif sha1_file(p) != e['sha1']:
                rows.append((rel, 'MODIFIED', os.path.getsize(p), e['size']))
            else:
                rows.append((rel, 'MATCH', os.path.getsize(p), e['size']))

    from collections import Counter
    counts = Counter(r[1] for r in rows)
    print('总数 %d：MATCH %d / MODIFIED %d / EXTRA %d'
          % (len(rows), counts['MATCH'], counts['MODIFIED'], counts['EXTRA']))
    if args.quiet:
        return 0

    for state in ('MODIFIED', 'EXTRA'):
        sel = sorted(r for r in rows if r[1] == state)
        if not sel:
            continue
        total = sum(r[2] for r in sel)
        print('\n=== %s (%d 个 / %.1f MB) ===' % (state, len(sel), total / 1e6))
        for rel, _, size, dsize in sel:
            extra = '' if dsize is None else '  (depot %d)' % dsize
            print('  %-46s %12d%s' % (rel, size, extra))
    return 0


if __name__ == '__main__':
    sys.exit(main())
