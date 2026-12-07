"""`.hcb` script container reader/writer.

Layout (verified byte-exact against the official scripts):

    u32 code_size                  code region ends here
    code region                    instruction stream, starts at offset 4
    --- header at code_size ---
    u32 entry_offset
    u8[6] unknown6                 per-script, must be preserved verbatim
    pascal string title            (1-byte length); this becomes the window title
    u16 import_count
    import[import_count]           u8 kind, u8 len, bytes name  (SJIS)
    -- header ends; optional appended code region follows ---

`title` and `imports` may be followed by an appended code region used to
outsource long strings; `follow_jmps()` handles that.
"""
import struct

NOP, RET, RET2 = 0x00, 0x04, 0x05
INITSTACK, CALL, SYSCALL = 0x01, 0x02, 0x03
JMP, JMPC = 0x06, 0x07
PUSHNIL, PUSHTRUE = 0x08, 0x09
PUSHINT32, PUSHINT16, PUSHINT8, PUSHFLOAT = 0x0A, 0x0B, 0x0C, 0x0D
PUSHSTRING = 0x0E
PUSHGLOBAL, PUSHSTACK, POPGLOBAL, COPYSTACK = 0x0F, 0x10, 0x15, 0x16

# opcode -> number of fixed argument bytes
FIXED = {
    0x00: 0, 0x04: 0, 0x05: 0,
    0x01: 2, 0x02: 4, 0x03: 2, 0x06: 4, 0x07: 4,
    0x08: 0, 0x09: 0,
    0x0A: 4, 0x0B: 2, 0x0C: 1, 0x0D: 4,
    0x0F: 2, 0x10: 1, 0x15: 2, 0x16: 1,
    0x19: 0, 0x1A: 0, 0x1B: 0, 0x1C: 0, 0x1D: 0, 0x1E: 0, 0x1F: 0,
    0x20: 0, 0x21: 0, 0x22: 0, 0x23: 0, 0x24: 0, 0x25: 0, 0x26: 0, 0x27: 0,
}


class Hcb:
    def __init__(self, data):
        self.data = bytearray(data)
        self._parse()

    @classmethod
    def from_file(cls, path):
        with open(path, 'rb') as f:
            return cls(f.read())

    def _parse(self):
        d = self.data
        self.code_size = struct.unpack('<I', bytes(d[:4]))[0]
        o = self.code_size
        self.entry = struct.unpack('<I', bytes(d[o:o + 4]))[0]
        self.unknown6 = bytes(d[o + 4:o + 10])
        o += 10
        n = d[o]
        self.title = bytes(d[o + 1:o + 1 + n])
        o += 1 + n
        cnt = struct.unpack('<H', bytes(d[o:o + 2]))[0]
        o += 2
        self.imports = []
        for _ in range(cnt):
            kind = d[o]
            ln = d[o + 1]
            self.imports.append((kind, bytes(d[o + 2:o + 2 + ln])))
            o += 2 + ln
        self.header_end = o + 2
        self.trailer = struct.unpack('<H', bytes(d[o:o + 2]))[0]

    # ---- inspection -----------------------------------------------------

    def walk(self, start=4, end=None, tolerant=True):
        """Yield (offset, opcode, payload) over the code region.

        `payload` is None for zero-operand opcodes, bytes otherwise.
        With `tolerant=True`, an unknown opcode advances by one byte.
        """
        d = self.data
        end = self.code_size if end is None else end
        i = start
        while i < end:
            op = d[i]
            if op == PUSHSTRING:
                ln = d[i + 1]
                yield i, op, bytes(d[i + 2:i + 2 + ln])
                i += 2 + ln
                continue
            step = FIXED.get(op)
            if step is None:
                if not tolerant:
                    raise ValueError('unknown opcode %#x at %#x' % (op, i))
                yield i, op, None
                i += 1
                continue
            payload = bytes(d[i + 1:i + 1 + step]) if step else None
            yield i, op, payload
            i += 1 + step

    def strings(self):
        """Every pushstring payload in the code region, in address order."""
        return [(off, p) for off, op, p in self.walk() if op == PUSHSTRING]

    def appended_strings(self):
        """pushstring payloads inside the appended code region, if any."""
        if self.header_end >= len(self.data):
            return []
        out = []
        for off, op, p in self.walk(self.header_end, len(self.data)):
            if op == PUSHSTRING:
                out.append((off, p))
        return out

    def syscall_counts(self):
        counts = {}
        for off, op, p in self.walk():
            if op == SYSCALL and p and len(p) == 2:
                idx = struct.unpack('<H', p)[0]
                counts[idx] = counts.get(idx, 0) + 1
        return counts

    def import_names(self):
        return [(k, n.decode('cp932', 'replace')) for k, n in self.imports]

    # ---- safe mutation --------------------------------------------------

    def replace_equal_length(self, off, old, new):
        """Overwrite `old` at `off` with `new`, requiring equal length."""
        assert len(old) == len(new), 'length must be preserved'
        got = bytes(self.data[off:off + len(old)])
        if got != old:
            raise ValueError('at %#x expected %s, found %s'
                             % (off, old.hex(), got.hex()))
        self.data[off:off + len(new)] = new

    def to_file(self, path):
        with open(path, 'wb') as f:
            f.write(self.data)


def decompile_hint(path):
    h = Hcb.from_file(path)
    print('code_size=%#x entry=%#x title=%r imports=%d header_end=%#x tail=%d'
          % (h.code_size, h.entry, h.title.decode('gbk', 'replace'),
             len(h.imports), h.header_end, len(h.data) - h.code_size))
    return h


if __name__ == '__main__':
    import sys
    decompile_hint(sys.argv[1])
