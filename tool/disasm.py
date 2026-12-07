"""Disassembly helpers keyed on RVA.

Import from here rather than `capstone` directly: capstone on Windows resolves
its native library through `CONDA_PREFIX`, which is unset when python.exe is
invoked by absolute path.

`show_rva()` maps RVA -> file offset through the section table before handing
bytes to capstone, so the printed addresses are real VAs. Passing the whole file
at a raw RVA silently disassembles the wrong bytes near section ends -- that is
how a jump table gets mistaken for a function prologue.
"""
import os

os.environ.setdefault('CONDA_PREFIX', os.environ.get('CONDA_PREFIX')
                      or r'D:\miniforge3\envs\GalRev')

import capstone  # noqa: E402
import pefile  # noqa: E402

MD = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
MD.detail = True


class Image:
    def __init__(self, path):
        self.pe = pefile.PE(path, fast_load=True)
        self.base = self.pe.OPTIONAL_HEADER.ImageBase
        with open(path, 'rb') as f:
            self.data = f.read()

    def rva2off(self, rva):
        for s in self.pe.sections:
            size = max(s.Misc_VirtualSize, s.SizeOfRawData)
            if s.VirtualAddress <= rva < s.VirtualAddress + size:
                return s.PointerToRawData + (rva - s.VirtualAddress)
        raise ValueError('RVA %#x not in any section' % rva)

    def off2rva(self, off):
        for s in self.pe.sections:
            if s.PointerToRawData <= off < s.PointerToRawData + s.SizeOfRawData:
                return s.VirtualAddress + (off - s.PointerToRawData)
        raise ValueError('file offset %#x not in any section' % off)

    def iter(self, rva, count=32):
        off = self.rva2off(rva)
        chunk = self.data[off:off + count * 16]
        out = []
        for ins in MD.disasm(chunk, self.base + rva):
            out.append((ins.address, ins.bytes, ins.mnemonic, ins.op_str))
            if len(out) >= count:
                break
        return out

    def show(self, rva, count=24):
        for addr, raw, mn, op in self.iter(rva, count):
            print('%#010x  %-20s %s %s' % (addr, raw.hex(), mn, op))

    def call_targets(self, rva):
        """(dest_rva) if the instruction at `rva` is a direct call, else None."""
        off = self.rva2off(rva)
        if self.data[off] != 0xE8:
            return None
        import struct
        rel = struct.unpack('<i', self.data[off + 1:off + 5])[0]
        return (rva + 5 + rel) & 0xFFFFFFFF


def show(path_or_image, rva, count=24):
    img = path_or_image if isinstance(path_or_image, Image) else Image(path_or_image)
    img.show(rva, count)
