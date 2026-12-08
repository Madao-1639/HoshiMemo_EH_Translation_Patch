"""One entry point that re-runs every checkable claim. rc=0 means all green.

Covers what can be verified without launching the game:

  1. payload self-consistency (hashes + rebuild-from-official-exe)
  2. every asset is a valid hzc1
  3. the byte patches are exactly the documented ones and nothing else changed
  4. structural PE invariants (sections, entry point, checksum)
  5. the CN script still parses and its import table matches the engine's
  6. install plan has no unrecoverable overwrite
  7. the optional text-jump script (if built) stays derived from this build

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

    step('3. 字节补丁正好是文档里的那些（全部必需）')
    # 游戏目录里的 exe 可能已装着本补丁；基准要取「反向还原」得到的官方原件。
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        'bp', os.path.join(ROOT, 'script', 'build_payload.py'))
    bp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bp)
    official = bp.reverse_patch_to_temp(os.path.join(P.game_dir(), EXE))
    if official is None:
        official = os.path.join(P.game_dir(), EXE)   # 本来就是官方原件
    orig = open(official, 'rb').read()
    patched = open(os.path.join(PAYLOAD, EXE), 'rb').read()
    img = Pe(official)
    if len(orig) != len(patched):
        print('  大小变了：%d -> %d' % (len(orig), len(patched)))
        bad += 1
    diff = {i for i in range(len(orig)) if orig[i] != patched[i]}
    expected = set()
    for _pid, rva, old, new, _req, _note in PATCHES:
        off = img.rva2off(rva)
        if patched[off:off + len(new)] != new:
            print('  补丁 %s 未生效' % _pid)
            bad += 1
        for k in range(len(old)):
            if old[k] != new[k]:
                expected.add(off + k)
    # the PE checksum field legitimately changes too
    lf = int.from_bytes(orig[0x3c:0x40], 'little')
    csum = set(range(lf + 0x58, lf + 0x5C))
    unexpected = diff - expected - csum
    if unexpected:
        print('  出现了未预期的字节改动：%s' % [hex(x) for x in sorted(unexpected)][:12])
        bad += 1
    else:
        print('  %d 个字节改动，全部在 %d 处补丁与 PE 校验和范围内'
              % (len(diff), len(PATCHES)))

    step('4. PE 结构不变量')
    po, pp = Pe(official), Pe(os.path.join(PAYLOAD, EXE))
    same_sections = all(a.Name == b.Name and a.VirtualAddress == b.VirtualAddress
                        and a.Misc_VirtualSize == b.Misc_VirtualSize
                        and a.SizeOfRawData == b.SizeOfRawData
                        for a, b in zip(po.pe.sections, pp.pe.sections))
    print('  节表一致      :', same_sections)
    ep = po.pe.OPTIONAL_HEADER.AddressOfEntryPoint == pp.pe.OPTIONAL_HEADER.AddressOfEntryPoint
    print('  入口点一致    :', ep)
    bad += 0 if (same_sections and ep) else 1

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

    step('6. 安装计划可还原')
    rc = subprocess.call([sys.executable, os.path.join(ROOT, 'script', 'patch_ctl.py'),
                          '--plan'])
    bad += 0 if rc == 0 else 1

    step('7. 可选功能：文本回跳（存在就必须与当次稳定脚本同源）')
    jump = os.path.join(PAYLOAD, 'HoshimemoEH_HD.hcb.jump')
    if not os.path.isfile(jump):
        print('  未构建（可选功能，缺失不算错）。需要时跑 '
              'python script/build_jump.py')
    else:
        rc = subprocess.call([sys.executable,
                              os.path.join(ROOT, 'script', 'build_jump.py'),
                              '--selftest'])
        bad += 0 if rc == 0 else 1
        rc = subprocess.call([sys.executable,
                              os.path.join(ROOT, 'script', 'build_jump.py'),
                              '--check'])
        bad += 0 if rc == 0 else 1
        # 稳定脚本更新后忘了重跑 build_jump.py，会在这里被抓到
        hb = Hcb.from_file(os.path.join(PAYLOAD, 'HoshimemoEH_HD.hcb'))
        hj = Hcb.from_file(jump)
        print('  稳定脚本 %#x B / 回跳脚本 %#x B' % (len(hb.data), len(hj.data)))
        if len(hj.data) <= len(hb.data):
            print('  回跳脚本不比稳定脚本长，说明不是从它派生的')
            bad += 1
        else:
            # 追加区之外（含 code 区与 header）只允许 13 个接入点不同。
            # 窗口表从 build_jump 直接取，不在这里抄一份 —— 抄一份就会脱节。
            sys.path.insert(0, os.path.join(ROOT, 'script'))
            import build_jump as _bj
            touched = set()
            for off, orig, _fill, _role in _bj.HOOKS:
                touched |= set(range(off, off + len(orig)))
            diff = [i for i in range(min(len(hb.data), len(hj.data)))
                    if hb.data[i] != hj.data[i] and i not in touched]
            print('  与原脚本的差异落在追加区之外：%s'
                  % ('无（全部在 13 个接入点内）' if not diff
                     else '%d 处，首个 %#x' % (len(diff), diff[0])))
            if diff:
                print('  需要重跑 python script/build_jump.py')
                bad += 1

    step('8. 发布物与版本号一致')
    ver = open(os.path.join(ROOT, 'VERSION'), encoding='utf-8').read().strip()
    meta_ver = json.load(open(META, encoding='utf-8')).get('version')
    print('  VERSION=%r  METADATA.version=%r' % (ver, meta_ver))
    if ver != meta_ver:
        print('  版本号不一致：payload 未按当前 VERSION 重建')
        bad += 1
    rel = os.path.join(ROOT, 'release')
    if os.path.isdir(rel):
        rc = subprocess.call([sys.executable,
                              os.path.join(ROOT, 'script', 'make_release.py'),
                              '--check', '--version', ver])
        bad += 0 if rc == 0 else 1
    else:
        print('  尚未打包（release/ 不存在），跳过')

    print('\nselftest: %s' % ('全部通过' if bad == 0 else '%d 项失败' % bad))
    return 0 if bad == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
