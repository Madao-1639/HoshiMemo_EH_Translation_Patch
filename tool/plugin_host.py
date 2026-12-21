"""Build and embed the FD plugin host into the modified engine EXE.

The host is a position-independent freestanding i386 stub placed in an added
PE section (`.h0st`). It has no DLL and no CRT dependency; it resolves Win32
APIs through the EXE's existing kernel32 import table, scans plugin/*.plugin.dll,
launches a loader thread for Init, and redirects the first-frame call at
RVA 0x3F795 to its render hook for PostInit. The original entry point is
restored by the bootstrap before jumping back to the engine.
"""
import os
import struct
import subprocess

from tool import paths as P
from tool.pe import Pe

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST_SRC = os.path.join(ROOT, 'tool', 'plugin_host.c')
HOST_LD = os.path.join(ROOT, 'tool', 'plugin_host.ld')
POSTINIT_CALL_RVA = 0x3F795
POSTINIT_DISP_RVA = 0x3F796
RENDER_TARGET_RVA = 0x38D20
POSTINIT_ORIG_DISP = 0xFFFF9586
SECTION_NAME = b'.h0st'
SECTION_CHAR = 0xE0000060


def _tool(bin_dir, names):
    for name in names:
        path = os.path.join(bin_dir, name)
        if os.path.isfile(path):
            return path
    raise RuntimeError('missing tool: %s' % ' / '.join(names))


def pe_checksum(data):
    d = bytearray(data)
    lf = int.from_bytes(d[0x3c:0x40], 'little')
    off = lf + 0x58
    d[off:off + 4] = b'\0\0\0\0'
    if len(d) % 2:
        d.append(0)
    total = 0
    for i in range(0, len(d), 2):
        total += d[i] | (d[i + 1] << 8)
        total = (total & 0xffff) + (total >> 16)
    total = (total & 0xffff) + (total >> 16)
    return (total + len(d)) & 0xFFFFFFFF


def _write_config(path, official_exe):
    pe = Pe(official_exe)
    gmh = pe.base + pe.iat('KERNEL32.dll', 'GetModuleHandleA')
    gpa = pe.base + pe.iat('KERNEL32.dll', 'GetProcAddress')
    off = pe.rva2off(POSTINIT_CALL_RVA)
    call = pe.data[off:off + 5]
    if call != bytes.fromhex('e88695ffff'):
        raise RuntimeError('unexpected PostInit call bytes: %s' % call.hex())
    ep = pe.pe.OPTIONAL_HEADER.AddressOfEntryPoint
    text = (
        '#define FD_IAT_GetModuleHandleA 0x%XUL\n'
        '#define FD_IAT_GetProcAddress 0x%XUL\n'
        '#define FD_ORIGINAL_ENTRY_RVA 0x%XUL\n'
        '#define FD_ORIGINAL_ENTRY_VA 0x%XUL\n'
        '#define FD_RENDER_TARGET_RVA 0x%XUL\n'
        '#define FD_POSTINIT_CALL_RVA 0x%XUL\n'
        '#define FD_POSTINIT_DISP_RVA 0x%XUL\n'
        '#define FD_POSTINIT_ORIG_DISP 0x%XUL\n'
        % (gmh, gpa, ep, pe.base + ep, RENDER_TARGET_RVA,
           POSTINIT_CALL_RVA, POSTINIT_DISP_RVA, POSTINIT_ORIG_DISP))
    with open(path, 'w', encoding='ascii') as f:
        f.write(text)


def _extract_stub(pe_path):
    raw = open(pe_path, 'rb').read()
    if raw[:2] != b'MZ':
        raise RuntimeError('plugin_host link output is not PE')
    pe_off = struct.unpack_from('<I', raw, 0x3C)[0]
    if raw[pe_off:pe_off + 4] != b'PE\0\0':
        raise RuntimeError('plugin_host PE signature mismatch')
    coff = pe_off + 4
    nsec = struct.unpack_from('<H', raw, coff + 2)[0]
    opt_size = struct.unpack_from('<H', raw, coff + 16)[0]
    sec_off = pe_off + 24 + opt_size
    base = 0x1000
    secs = {}
    max_end = base
    for i in range(nsec):
        sh = sec_off + 40 * i
        name = raw[sh:sh + 8].split(b'\0', 1)[0].decode('ascii', 'replace')
        vsize, vaddr, rawsize, rawptr = struct.unpack_from('<IIII', raw, sh + 8)
        secs[name] = (vsize, vaddr, rawsize, rawptr)
        if name in ('.text', '.rdata', '.data', '.bss'):
            end = vaddr + (vsize if vsize else rawsize)
            max_end = max(max_end, end)
    image_size = max_end - base
    image = bytearray(image_size)
    for name in ('.text', '.rdata', '.data'):
        if name not in secs:
            continue
        vsize, vaddr, rawsize, rawptr = secs[name]
        if not rawptr or not rawsize:
            continue
        n = min(vsize if vsize else rawsize, rawsize)
        image[vaddr - base:vaddr - base + n] = raw[rawptr:rawptr + n]
    if '.bss' not in secs or '.reloc' not in secs:
        raise RuntimeError('plugin_host missing .bss or .reloc')
    rv, rva, rsize, rptr = secs['.reloc']
    loc = raw[rptr:rptr + rsize]
    fixups = []
    pos = 0
    while pos + 8 <= len(loc):
        page, block = struct.unpack_from('<II', loc, pos)
        if block < 8 or pos + block > len(loc):
            break
        for j in range((block - 8) // 2):
            ent = struct.unpack_from('<H', loc, pos + 8 + 2 * j)[0]
            typ, off = ent >> 12, ent & 0xFFF
            if typ == 3:
                rel = page + off - base
                if not 0 <= rel <= image_size - 4:
                    raise RuntimeError('host relocation out of range: %#x' % (page + off))
                fixups.append(rel)
        pos += block
    fixups = sorted(set(fixups))
    gcc = P.get('i686_gcc')
    nm = _tool(os.path.dirname(gcc), ('i686-w64-mingw32-nm.exe', 'nm.exe'))
    r = subprocess.run([nm, '-n', pe_path], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr or 'nm failed')
    wanted = {'host_boot_entry', 'render_hook', 'stub_entry', 'g_init', 'g_next_entry'}
    syms = {}
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        name = parts[2].lstrip('_')
        if name in wanted:
            syms[name] = int(parts[0], 16) - base
    missing = wanted - set(syms)
    if missing:
        raise RuntimeError('host missing symbols: %s' % ', '.join(sorted(missing)))
    return bytes(image), fixups, syms


def build_host_image(official_exe=None):
    """Compile the freestanding host stub and return image/relocs/symbols."""
    gcc = P.get('i686_gcc')
    bin_dir = os.path.dirname(gcc)
    ld = _tool(bin_dir, ('i686-w64-mingw32-ld.exe', 'ld.exe'))
    work = os.path.join(ROOT, 'tmp', 'plugin_host_build')
    os.makedirs(work, exist_ok=True)
    config = os.path.join(work, 'fd_host_config.h')
    _write_config(config, official_exe or os.path.join(ROOT, 'backup', 'official', 'HoshimemoEH_HD.exe'))
    obj = os.path.join(work, 'plugin_host.o')
    exe = os.path.join(work, 'plugin_host.exe')
    cmd = [gcc, '-m32', '-O2', '-fPIC', '-ffreestanding',
           '-fno-stack-protector', '-fno-asynchronous-unwind-tables',
           '-fno-exceptions', '-fno-builtin', '-Wall', '-Wextra',
           '-Wno-cast-function-type',
           '-I', os.path.join(ROOT, 'include'), '-I', os.path.join(ROOT, 'tool'),
           '-I', work, '-c', HOST_SRC, '-o', obj]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError('compile plugin_host failed:\n%s\n%s' % (r.stdout, r.stderr))
    cmd = [ld, '-m', 'i386pe', '-e', '_host_boot_entry', '-nostdlib',
           '--image-base', '0', '--section-alignment', '0x1000',
           '--file-alignment', '0x200', '-T', HOST_LD, '-o', exe, obj]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError('link plugin_host failed:\n%s\n%s' % (r.stdout, r.stderr))
    return _extract_stub(exe)


def _align(v, a):
    return (v + a - 1) & ~(a - 1)


def apply_host(data, official_exe=None):
    """Add the native plugin host section and return (new_bytes, host_meta)."""
    raw = bytearray(data)
    lf = struct.unpack_from('<I', raw, 0x3C)[0]
    nsec = struct.unpack_from('<H', raw, lf + 6)[0]
    opt_size = struct.unpack_from('<H', raw, lf + 20)[0]
    opt = lf + 24
    if struct.unpack_from('<H', raw, opt)[0] != 0x10B:
        raise RuntimeError('not PE32')
    sec_align = struct.unpack_from('<I', raw, opt + 32)[0]
    file_align = struct.unpack_from('<I', raw, opt + 36)[0]
    image_base = struct.unpack_from('<I', raw, opt + 28)[0]
    size_image = struct.unpack_from('<I', raw, opt + 56)[0]
    size_headers = struct.unpack_from('<I', raw, opt + 60)[0]
    sec_table = opt + opt_size
    if sec_table + (nsec + 1) * 40 > size_headers:
        raise RuntimeError('no room for a new section header')
    max_rva = size_image
    max_raw = len(raw)
    for i in range(nsec):
        sh = sec_table + i * 40
        vs, va, rs, rp = struct.unpack_from('<IIII', raw, sh + 8)
        max_rva = max(max_rva, _align(va + max(vs, rs), sec_align))
        max_raw = max(max_raw, rp + rs)
    new_rva = _align(max_rva, sec_align)
    new_raw_ptr = _align(max_raw, file_align)
    image, fixups, syms = build_host_image(official_exe)
    # Apply link-time relocations to the runtime section address.
    img = bytearray(image)
    delta = (image_base + new_rva) - 0x1000
    for rel in fixups:
        v = struct.unpack_from('<I', img, rel)[0]
        struct.pack_into('<I', img, rel, (v + delta) & 0xFFFFFFFF)
    # Original PostInit call must still be present before redirecting it.
    orig_call = bytes.fromhex('e88695ffff')
    # Locate call by original RVA using section table (same as Pe.rva2off).
    def rva2off(rva):
        for i in range(nsec):
            sh = sec_table + i * 40
            vs, va, rs, rp = struct.unpack_from('<IIII', raw, sh + 8)
            if va <= rva < va + max(vs, rs):
                return rp + (rva - va)
        raise RuntimeError('RVA %#x not in section' % rva)
    call_file = rva2off(POSTINIT_CALL_RVA)
    if bytes(raw[call_file:call_file + 5]) != orig_call:
        raise RuntimeError('PostInit call bytes mismatch before host patch')
    target_rva = new_rva + syms['render_hook']
    disp = (target_rva - (POSTINIT_CALL_RVA + 5)) & 0xFFFFFFFF
    struct.pack_into('<I', raw, call_file + 1, disp)
    # Append section header and data.
    sh = sec_table + nsec * 40
    raw_name = SECTION_NAME.ljust(8, b'\0')
    raw[sh:sh + 40] = (raw_name +
                       struct.pack('<IIII', len(img), new_rva, len(img), new_raw_ptr) +
                       b'\0' * 12 + struct.pack('<I', SECTION_CHAR))
    # Pad raw data to file alignment.
    raw_size = _align(len(img), file_align)
    if len(raw) < new_raw_ptr:
        raw.extend(b'\0' * (new_raw_ptr - len(raw)))
    raw.extend(img)
    raw.extend(b'\0' * (raw_size - len(img)))
    struct.pack_into('<H', raw, lf + 6, nsec + 1)
    new_size_image = _align(new_rva + len(img), sec_align)
    struct.pack_into('<I', raw, opt + 56, new_size_image)
    entry = new_rva + syms['host_boot_entry']
    struct.pack_into('<I', raw, opt + 16, entry)
    # Optional header fields describing initialized data/code remain valid;
    # update checksum last.
    cs = pe_checksum(raw)
    struct.pack_into('<I', raw, opt + 64, cs)
    meta = {
        'section': '.h0st',
        'section_rva': new_rva,
        'section_raw': new_raw_ptr,
        'section_size': len(img),
        'host_image_base': 0x1000,
        'host_image_size': len(img),
        'original_entry_rva': pe_entry_rva(data),
        'entry_rva': entry,
        'postinit_call_rva': POSTINIT_CALL_RVA,
        'postinit_disp_rva': POSTINIT_DISP_RVA,
        'postinit_target_rva': target_rva,
        'host_boot_entry': syms['host_boot_entry'],
        'host_render_hook': syms['render_hook'],
        'host_stub_entry': syms['stub_entry'],
        'image_base': image_base,
        'checksum': cs,
    }
    return bytes(raw), meta


def strip_host(data):
    """Undo the added host section, entry/call patches and checksum change."""
    raw = bytearray(data)
    lf = struct.unpack_from('<I', raw, 0x3C)[0]
    nsec = struct.unpack_from('<H', raw, lf + 6)[0]
    opt_size = struct.unpack_from('<H', raw, lf + 20)[0]
    opt = lf + 24
    sec_align = struct.unpack_from('<I', raw, opt + 32)[0]
    sec_table = opt + opt_size
    host_idx = None
    for i in range(nsec):
        sh = sec_table + i * 40
        if raw[sh:sh + 8].rstrip(b'\0') == SECTION_NAME:
            host_idx = i
            break
    if host_idx is None:
        return bytes(data)
    sh = sec_table + host_idx * 40
    vs, va, rs, rp = struct.unpack_from('<IIII', raw, sh + 8)
    if host_idx != nsec - 1:
        raise RuntimeError('host section is not last')
    # Restore original call instruction and entrypoint.
    max_rva = 0
    for i in range(nsec):
        if i == host_idx:
            continue
        shi = sec_table + i * 40
        vsi, vai, rsi, rpi = struct.unpack_from('<IIII', raw, shi + 8)
        max_rva = max(max_rva, _align(vai + max(vsi, rsi), sec_align))
        if vai <= POSTINIT_CALL_RVA < vai + max(vsi, rsi):
            off = rpi + (POSTINIT_CALL_RVA - vai)
            raw[off:off + 5] = b'\xE8' + struct.pack('<I', POSTINIT_ORIG_DISP)
    # Byte patches are restored by build_payload after strip_host.
    del raw[rp:]
    raw[sh:sh + 40] = b'\0' * 40
    struct.pack_into('<H', raw, lf + 6, nsec - 1)
    struct.pack_into('<I', raw, opt + 56, max_rva)
    # Original entrypoint RVA is stored in the host config; read from backup if
    # available, otherwise use the pinned engine constant.
    orig_entry = 0x491E6
    struct.pack_into('<I', raw, opt + 16, orig_entry)
    cs = pe_checksum(raw)
    struct.pack_into('<I', raw, opt + 64, cs)
    return bytes(raw)

def pe_entry_rva(data):
    lf = struct.unpack_from('<I', data, 0x3C)[0]
    return struct.unpack_from('<I', data, lf + 24 + 16)[0]
