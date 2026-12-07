"""`hzc1` image container helpers.

Header layout, verified byte-for-byte against official depot files:

    +0x00  'hzc1'
    +0x04  u16  decompressed size, LOW 16 bits
    +0x06  u16  decompressed size, HIGH 16 bits   -> usize = (hi << 16) | lo
    +0x08  u32  0x00000020
    +0x0C  u32  0x4753564E  ('NVSG')  magic marker
    +0x10  u16  0x0100
    +0x12  u16  1 for depot files, 0 for some third-party repacks
    +0x14  u16  width
    +0x16  u16  height
    +0x18  u32  per-file payload detail (0 for most `graph/`, nonzero for `graph_bs/`)
    +0x1C  u32  0
    +0x20  u32  0
    +0x24  u64  0
    +0x2C  zlib stream

The zlib stream starts at **0x2C**, not 0x24: eight more zero bytes sit after the
two u32s. Verified across 200 `graph/` files -- the zlib header was at 0x2C every
time. Reading from 0x24 yields `zlib.error: unknown compression method`, which
looks like corrupt data but is just an 8-byte offset mistake.

Getting the size halves backwards yields a plausible-looking but wrong value;
`usize // (width * height)` is the channel count (3 or 4), which is how the
engine derives it -- there is no separate channel field.

A few third-party repacks store `usize + 2`, and some drop the alpha channel
(4 -> 3 bytes/pixel). Neither breaks rendering; see doc/04.
"""
import struct
import zlib

MAGIC = b'hzc1'
HEADER = 0x2C


class Hzc1:
    def __init__(self, data):
        if data[:4] != MAGIC:
            raise ValueError('not hzc1: %r' % data[:4])
        self.raw = data
        lo = struct.unpack('<H', data[4:6])[0]
        hi = struct.unpack('<H', data[6:8])[0]
        self.usize = (hi << 16) | lo
        self.width = struct.unpack('<H', data[0x14:0x16])[0]
        self.height = struct.unpack('<H', data[0x16:0x18])[0]
        self._pixels = None

    @classmethod
    def from_file(cls, path):
        with open(path, 'rb') as f:
            return cls(f.read())

    @property
    def pixels(self):
        if self._pixels is None:
            self._pixels = zlib.decompress(self.raw[HEADER:])
        return self._pixels

    @property
    def channels(self):
        area = self.width * self.height
        return self.usize // area if area else 0

    def describe(self):
        return 'hzc1 %dx%d ch=%d usize=%d file=%d' % (
            self.width, self.height, self.channels, self.usize, len(self.raw))


def peek(path):
    with open(path, 'rb') as f:
        head = f.read(HEADER)
        f.seek(0, 2)
        size = f.tell()
    if head[:4] != MAGIC:
        return dict(magic=head[:4], size=size)
    lo = struct.unpack('<H', head[4:6])[0]
    hi = struct.unpack('<H', head[6:8])[0]
    w = struct.unpack('<H', head[0x14:0x16])[0]
    h = struct.unpack('<H', head[0x16:0x18])[0]
    usize = (hi << 16) | lo
    return dict(magic=MAGIC, width=w, height=h, usize=usize,
                channels=usize // (w * h) if w * h else 0, size=size)


def same_pixels(a, b):
    return Hzc1.from_file(a).pixels == Hzc1.from_file(b).pixels


if __name__ == '__main__':
    import sys
    for p in sys.argv[1:]:
        print(p, peek(p))
