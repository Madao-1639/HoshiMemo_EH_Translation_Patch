"""One entry point that re-runs every checkable claim. rc=0 means all green.

Covers what can be verified without launching the game:

  1. payload self-consistency (hashes + rebuild-from-official-exe)
  2. every asset is a valid hzc1
  3. the byte patches are exactly the documented ones and nothing else changed
  4. structural PE invariants (sections, entry point, checksum)
  5. the CN script still parses and its import table matches the engine's
  6. install plan has no unrecoverable overwrite
  7. plugin host metadata / section is present and reversible

Launching the game is `script/acceptance.py` (needs the single-instance mutex
free) and is not part of this self-test.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tool.byte_patches import PATCHES, total_bytes                 # noqa: E402
from tool.hcb import Hcb                                          # noqa: E402
from tool.pe import Pe                                            # noqa: E402
import tool.paths as P                                            # noqa: E402
from tool.depot_manifest import load_cache                        # noqa: E402

PAYLOAD = os.path.join(ROOT, 'payload')
META = os.path.join(PAYLOAD, 'METADATA.json')
DEPOT = os.path.join(ROOT, 'resource', 'baseline', 'depot_2138001.json')
EXE = 'HoshimemoEH_HD.exe'


def step(name):
    print('\n== %s' % name)


def main():
    bad = 0
    if not os.path.exists(META):
        raise SystemExit('缺少 payload/METADATA.json，先跑 script/build_payload.py')

    step('1. payload 自洽')
    rc = subprocess.call([sys.executable, os.path.join(ROOT, 'script', 'build_payload.py'),
                          '--check'])
    bad += 0 if rc == 0 else 1

    step('2. 素材格式')
    rc = subprocess.call([sys.executable, os.path.join(ROOT, 'script', 'verify_assets.py')])
    bad += 0 if rc == 0 else 1
    from tool.hzc1 import Hzc1
    opt011 = Hzc1.from_file(os.path.join(PAYLOAD, 'graph', 'opt_011'))
    stride = opt011.width * 4
    has_liang = any(opt011.pixels[y * stride + 83 * 4 + 3:y * stride + 103 * 4:4]
                    for y in range(22))
    print('  graph/opt_011 首行补齐「量」字:', 'OK' if has_liang else 'FAIL')
    if not has_liang:
        bad += 1

    step('3. 字节补丁与内置插件宿主')
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        'bp', os.path.join(ROOT, 'script', 'build_payload.py'))
    bp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bp)
    patched_path = os.path.join(PAYLOAD, EXE)
    patched = open(patched_path, 'rb').read()
    meta = json.load(open(META, encoding='utf-8'))
    restored = bp.reverse_patch_to_temp(patched_path)
    if not restored:
        print('  无法从 payload EXE 反向还原官方原件')
        bad += 1
        official = bp.official_exe()
    else:
        official = restored
    img = Pe(official)
    for _pid, rva, old, new, _req, _note in PATCHES:
        off = img.rva2off(rva)
        if patched[off:off + len(new)] != new:
            print('  补丁 %s 未生效' % _pid)
            bad += 1
    if restored:
        want = bp.depot_index()[EXE]['sha1']
        got = __import__('hashlib').sha1(open(restored, 'rb').read()).hexdigest()
        if got != want:
            print('  反向还原 EXE 与官方原件不一致')
            bad += 1
        else:
            print('  %d 处字体补丁 + 宿主节反向还原后与官方原件一致' % len(PATCHES))

    host = meta.get('host', {})
    pp = Pe(patched_path)
    hsec = next((x for x in pp.pe.sections if x.Name.rstrip(b'\0') == b'.h0st'), None)
    if not hsec:
        print('  缺少 .h0st 插件宿主节')
        bad += 1
    else:
        sec_rva = hsec.VirtualAddress
        sec_end = sec_rva + max(hsec.Misc_VirtualSize, hsec.SizeOfRawData)
        call_rva = host.get('postinit_call_rva')
        off = pp.rva2off(call_rva)
        call = patched[off:off + 5]
        disp = int.from_bytes(call[1:5], 'little')
        target = (call_rva + 5 + disp) & 0xFFFFFFFF
        entry = pp.pe.OPTIONAL_HEADER.AddressOfEntryPoint
        ok = (call[:1] == b'\xe8' and target == host.get('postinit_target_rva')
              and sec_rva <= target < sec_end
              and entry == host.get('entry_rva') and sec_rva <= entry < sec_end
              and pp.pe.verify_checksum())
        print('  宿主节 %#x..%#x  entry=%#x  PostInit->%#x  checksum=%s'
              % (sec_rva, sec_end, entry, target, 'OK' if pp.pe.verify_checksum() else 'BAD'))
        if not ok:
            print('  宿主节入口/PostInit 跳转/PE 校验和不符')
            bad += 1

    step('4. PE 结构不变量')
    po = Pe(official)
    same_original = (len(po.pe.sections) == 4 and
                     all(a.Name == b.Name and a.VirtualAddress == b.VirtualAddress
                         and a.Misc_VirtualSize == b.Misc_VirtualSize
                         and a.SizeOfRawData == b.SizeOfRawData
                         and a.PointerToRawData == b.PointerToRawData
                         for a, b in zip(po.pe.sections, pp.pe.sections[:4])))
    print('  原 4 节保持不变:', same_original)
    print('  新增节        :', [x.Name.rstrip(b'\0').decode() for x in pp.pe.sections[4:]])
    bad += 0 if (same_original and len(pp.pe.sections) == 5) else 1

    step('5. 中文脚本可解析且导入表匹配')
    h = Hcb.from_file(os.path.join(PAYLOAD, 'HoshimemoEH_HD.hcb'))
    print('  code_size=%#x entry=%#x imports=%d 标题=%r'
          % (h.code_size, h.entry, len(h.imports),
             h.title.decode('gbk', 'replace').rstrip('\x00')))
    # the engine's sprite/GUI imports must be present at the same indices
    names = {i: n.decode('cp932', 'replace').rstrip('\x00')
             for i, (_k, n) in enumerate(h.imports)}
    missing = []
    for idx, want in ((22, 'GraphLoad'), (113, 'TextFont'), (114, 'TextFontCount'),
                      (117, 'TextFontSet'), (123, 'TextPrint')):
        got = names.get(idx)
        if got != want:
            print('  import[%d] 期望 %s，实际 %r' % (idx, want, got))
            missing.append(idx)
    if missing:
        bad += 1
    else:
        print('  关键 import 位置全部匹配（%d 项）' % len(h.imports))
    if h.code_size >= len(h.data):
        print('  code_size 不小于文件长度，不是合法 .hcb')
        bad += 1
    rgb_got = [bytes(h.data[o + 2:o + 10]).rstrip(b'\x00').decode('ascii', 'replace')
               for o in (0x0445FC, 0x04463C, 0x04467C)]
    vol_got = bytes(h.data[0x044721 + 2:0x044721 + 10]).rstrip(b'\x00').decode('ascii', 'replace')
    help_ok = (rgb_got == ['opt_101', 'opt_101', 'opt_101'] and vol_got == 'opt_102')
    print('  设置页 P2 颜色滑条 HELP 引用: rgb=%s vol=%s' % (rgb_got, vol_got))
    if not help_ok:
        bad += 1

    step('6. 安装计划可还原')
    rc = subprocess.call([sys.executable, os.path.join(ROOT, 'script', 'patch_ctl.py'),
                          '--plan'])
    bad += 0 if rc == 0 else 1

    step('7. 发布物与版本号一致')
    ver = open(os.path.join(ROOT, 'VERSION'), encoding='utf-8').read().strip()
    meta_ver = json.load(open(META, encoding='utf-8')).get('version')
    print('  VERSION=%r  METADATA.version=%r' % (ver, meta_ver))
    if ver != meta_ver:
        print('  版本号不一致：payload 未按当前 VERSION 重建')
        bad += 1
    rel = os.path.join(ROOT, 'release')
    ver_dir = os.path.join(rel, 'version', ver)
    if os.path.isfile(os.path.join(ver_dir, 'METADATA.json')):
        rc = subprocess.call([sys.executable,
                              os.path.join(ROOT, 'script', 'make_release.py'),
                              '--check', '--version', ver])
        bad += 0 if rc == 0 else 1
    else:
        print('  本版本尚未打包（release/version/%s/METADATA.json 不存在），跳过' % ver)

    print('\nselftest: %s' % ('全部通过' if bad == 0 else '%d 项失败' % bad))
    return 0 if bad == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
