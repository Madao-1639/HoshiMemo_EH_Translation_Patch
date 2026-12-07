"""Verify every asset in `payload/` is a well-formed `hzc1` image.

A file can be byte-identical to what we copied and still be useless if our
understanding of the container is wrong, so this re-derives the invariants from
the bytes rather than trusting the copy:

  * magic is `hzc1`
  * the zlib stream at offset 0x2C decompresses
  * channel count `usize // (w*h)` is 3 or 4
  * decompressed length equals the header's declared size (third-party repacks
    often carry `usize + 2`, hence the tolerance)

  python script/verify_assets.py
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tool.hzc1 import Hzc1                             # noqa: E402

PAYLOAD = os.path.join(ROOT, 'payload')
META = os.path.join(PAYLOAD, 'METADATA.json')
SIZE_TOLERANCE = 2


def main():
    if not os.path.exists(META):
        raise SystemExit('没有 payload/METADATA.json，先跑 script/build_payload.py')
    meta = json.load(open(META, encoding='utf-8'))
    rows = meta['assets']['files']
    problems = []
    for a in rows:
        p = os.path.join(PAYLOAD, a['path'].replace('/', os.sep))
        try:
            img = Hzc1.from_file(p)
            pixels = img.pixels
        except Exception as exc:
            problems.append((a['path'], '%s: %s' % (type(exc).__name__, exc)))
            continue
        if img.channels not in (3, 4):
            problems.append((a['path'], 'channels=%d (expected 3 or 4)' % img.channels))
        if abs(len(pixels) - img.usize) > SIZE_TOLERANCE:
            problems.append((a['path'], 'decompressed %d != declared %d'
                             % (len(pixels), img.usize)))

    for path, why in problems:
        print('BAD  %-28s %s' % (path, why))
    print('%d 个素材，%d 个有问题' % (len(rows), len(problems)))
    return 0 if not problems else 1


if __name__ == '__main__':
    sys.exit(main())
