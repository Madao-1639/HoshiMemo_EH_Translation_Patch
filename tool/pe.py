"""Thin PE helpers: section lookup, file-offset <-> RVA, import IAT lookup.

Only used by build/verify scripts; nothing here touches the game at runtime.
"""
import pefile


class Pe:
    def __init__(self, path):
        self.path = path
        self.pe = pefile.PE(path, fast_load=True)
        self.pe.parse_data_directories()
        self.base = self.pe.OPTIONAL_HEADER.ImageBase
        with open(path, 'rb') as f:
            self.data = f.read()

    @property
    def machine(self):
        return self.pe.FILE_HEADER.Machine

    @property
    def size(self):
        return len(self.data)

    def section(self, name):
        want = name.encode() if isinstance(name, str) else name
        for s in self.pe.sections:
            if s.Name.rstrip(b'\0') == want:
                return s
        raise KeyError(name)

    def off2rva(self, off):
        for s in self.pe.sections:
            if s.PointerToRawData <= off < s.PointerToRawData + s.SizeOfRawData:
                return s.VirtualAddress + (off - s.PointerToRawData)
        raise ValueError('file offset %#x is not inside any section' % off)

    def rva2off(self, rva):
        for s in self.pe.sections:
            size = max(s.Misc_VirtualSize, s.SizeOfRawData)
            if s.VirtualAddress <= rva < s.VirtualAddress + size:
                return s.PointerToRawData + (rva - s.VirtualAddress)
        raise ValueError('RVA %#x is not inside any section' % rva)

    def read_rva(self, rva, n):
        off = self.rva2off(rva)
        return self.data[off:off + n]

    def iat(self, dll, func):
        """Return the IAT slot RVA for `dll!func` (case-insensitive)."""
        dll = dll.lower()
        for d in self.pe.DIRECTORY_ENTRY_IMPORT:
            if d.dll.decode().lower() != dll:
                continue
            for i in d.imports:
                if i.name and i.name.decode() == func:
                    return i.address - self.base
        raise KeyError('%s!%s' % (dll, func))

    def find(self, needle, start=0, stop=None):
        stop = len(self.data) if stop is None else stop
        i = self.data.find(needle, start, stop)
        return i if i >= 0 else None
