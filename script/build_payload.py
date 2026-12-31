"""Build `payload/` from the official depot files plus the third-party CN script.

Inputs are **local copies**, so a build never reads outside this project
(`script/fetch_sources.py` refreshes them):

  * `backup/official/HoshimemoEH_HD.exe`  official engine, must match depot SHA-1
  * `resource/source/HoshimemoEH_HD.hcb`  CN script (third-party origin)
  * `resource/assets/graph/<name>`    localized assets

Outputs:
  payload/HoshimemoEH_HD.exe   official exe + byte patches + embedded plugin host
  payload/HoshimemoEH_HD.hcb   the CN script, verbatim
  payload/graph/...            only assets the official depot lacks and that do
                               not collide with files the R18 patch rewrites
  payload/METADATA.json        sizes, hashes, patch table, source baseline

Why a pre-patched exe copy and not runtime patching: this game has exactly one
launch entry and no second process to intercept, so the engine binary is the
only place the script pattern can change. A declarative exe copy costs 626 KB,
needs no injector and no DLL. See doc/05 §2.

Usage:
  python script/build_payload.py            # build + refresh METADATA
  python script/build_payload.py --check    # verify payload against METADATA
  python script/build_payload.py --plan     # list the asset delta only
"""
import argparse
import hashlib
import json
import os
import shutil
import struct
import sys
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import tool.paths as P                                    # noqa: E402
from tool.byte_patches import PATCHES, required, total_bytes, by_id  # noqa: E402
from tool.pe import Pe                                    # noqa: E402
from tool.hcb import Hcb                                  # noqa: E402
from tool import plugin_host as host                      # noqa: E402

EXE = 'HoshimemoEH_HD.exe'
# 中文脚本覆盖官方脚本本体：引擎按 FindFirstFileA("*.hcb") 取第一个，
# 官方文件名天然排在前面，无需改 exe 的模式串。
CN_HCB = 'HoshimemoEH_HD.hcb'
SCN = CN_HCB

BASELINE = os.path.join(ROOT, 'resource', 'baseline')
OFFICIAL_EXE = os.path.join(ROOT, 'backup', 'official', EXE)
CN_SCRIPT = os.path.join(ROOT, 'resource', 'source', CN_HCB)
ASSETS_GRAPH = os.path.join(ROOT, 'resource', 'assets', 'graph')
VERSION_FILE = os.path.join(ROOT, 'VERSION')
DEPOT = os.path.join(BASELINE, 'depot_2138001.json')
RULES = os.path.join(BASELINE, 'asset_rules.json')
DELTA_OUT = os.path.join(BASELINE, 'asset_delta.json')


def hash_file(p, algo='sha256'):
    h = hashlib.new(algo)
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 22), b''):
            h.update(b)
    return h.hexdigest()


def depot_index():
    if not os.path.exists(DEPOT):
        raise SystemExit(
            '缺少 depot 基线 %s\n先跑：python script/fetch_sources.py' % DEPOT)
    with open(DEPOT, encoding='utf-8', errors='surrogateescape') as f:
        files = json.load(f)
    return {f['path'].replace('\\', '/'): f for f in files}


R18_SCOPE = os.path.join(BASELINE, 'r18_scope.json')


def r18_scope():
    """Files the R18 patch rewrites, read from a frozen list.

    The list used to be derived by scanning `<game_dir>/res18/`, which tied
    builds to the installed game. It now lives in `resource/baseline/` and is
    refreshed by `script/fetch_sources.py`, so a build reads only this project.
    """
    if not os.path.exists(R18_SCOPE):
        raise SystemExit('缺少 %s，先跑：python script/fetch_sources.py'
                         % os.path.relpath(R18_SCOPE, ROOT))
    with open(R18_SCOPE, encoding='utf-8') as f:
        d = json.load(f)
    return set(d['files']) | set(d['also_replaced'])


def load_rules():
    rules = {'carry_if_differs_from_depot': True}
    if os.path.exists(RULES):
        with open(RULES, encoding='utf-8') as f:
            rules = json.load(f).get('rules', rules)
    rules['never_override_r18'] = sorted(r18_scope())
    # language_overrides_r18 必须参与相减，否则三张界面图仍会被跳过
    return {'rules': rules}


def pe_checksum(data):
    """Recompute the PE checksum field (optional_header.CheckSum).

    Windows only enforces this for drivers and some signed images, but a patched
    image that carries a stale checksum is a needless tell, and some integrity
    tools flag it. The algorithm is the documented one: sum of little-endian
    words, folded twice, plus file length.
    """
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


def patch_exe(src, dst, include_optional=True):
    img = Pe(src)
    data = bytearray(img.data)
    applied = []
    for pid, rva, old, new, req, note in PATCHES:
        if not include_optional and not req:
            continue
        off = img.rva2off(rva)
        got = bytes(data[off:off + len(old)])
        if got != old:
            raise SystemExit(
                '补丁点 %s (RVA %#x, 文件 %#x) 原值不符：期望 %s，实际 %s。\n'
                '目标 exe 不是官方原件，拒绝构建。' % (pid, rva, off, old.hex(), got.hex()))
        data[off:off + len(new)] = new
        applied.append({'id': pid, 'rva': rva, 'file_offset': off, 'required': req,
                        'old': old.hex(), 'new': new.hex(), 'note': note})
    out, host_meta = host.apply_host(bytes(data), official_exe=src)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, 'wb') as f:
        f.write(out)
    return applied, host_meta


def reverse_patch_to_temp(src):
    """Undo our own patches on a copy, so a machine with the patch installed can
    still rebuild the payload. Returns the temp path, or None if the bytes do not
    look like our output."""
    data = bytearray(open(src, 'rb').read())
    img = Pe(src)
    stripped = host.strip_host(bytes(data))
    if len(stripped) != len(data):
        data = bytearray(stripped)
    for _pid, rva, old, new, _req, _note in PATCHES:
        off = img.rva2off(rva)
        if bytes(data[off:off + len(new)]) != new:
            return None                  # 不是我们的产物
        data[off:off + len(old)] = old
    # 校验和字段无所谓，sha1 比对前会重新写正确的值
    lf = int.from_bytes(data[0x3c:0x40], 'little')
    c = lf + 0x58
    data[c:c + 4] = pe_checksum(bytes(data)).to_bytes(4, 'little')
    tmp = os.path.join(ROOT, 'tmp', '_reverse_exe.exe')
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    with open(tmp, 'wb') as f:
        f.write(data)
    return tmp


def plan_assets(depot, rules):
    """Which `graph/` files the payload must carry, and why each one is needed."""
    src_dir = ASSETS_GRAPH
    never_r18 = set(rules['rules'].get('never_override_r18', []))
    # 内嵌文字的界面图：语言这条轴优先于「不覆盖 R18 作用域」
    overrides = set(rules['rules'].get('language_overrides_r18', []))
    never_r18 -= overrides
    rows, skipped = [], []
    for name in sorted(os.listdir(src_dir)):
        # `resource/assets/graph/` 里的文件名已经是「重映射后」的目标名
        # （fetch_sources 复制时完成的），这里不能再转一次 ——
        # 二次 GBK->CP932 会把 `x禁止` 变成 `xｽ鋓ｹ` 之类，永远命中不到 depot。
        target = name
        rel = 'graph/' + target
        entry = depot.get(rel)
        if entry is None:
            continue                      # not an official file: nothing to replace
        src = os.path.join(src_dir, name)
        digest = hash_file(src, 'sha1')
        if digest == entry['sha1']:
            continue                      # identical to the official original
        if rel in never_r18:
            skipped.append({'path': rel, 'reason': 'R18 补丁作用域，不覆盖'})
            continue
        rows.append({'target': rel, 'source': name, 'size': os.path.getsize(src),
                     'sha1': digest, 'depot_sha1': entry['sha1']})
    return rows, skipped


def official_exe():
    """Return a path to the official (unpatched) engine bytes.

    The game directory may already carry this patch, in which case we undo our
    own 4 bytes on a temp copy. Never mutates the installed file.
    """
    expect = depot_index()[EXE]['sha1']
    game_exe = None
    try:
        game_exe = os.path.join(P.game_dir(), EXE)
    except SystemExit:
        pass
    for src in filter(None, (OFFICIAL_EXE, game_exe)):
        if not os.path.exists(src):
            continue
        if hash_file(src, 'sha1') == expect:
            return src
        restored = reverse_patch_to_temp(src)
        if restored and hash_file(restored, 'sha1') == expect:
            return restored
    raise SystemExit(
        '找不到官方原件（%s 缺失或哈希不符）。\n'
        '先跑：python script/fetch_sources.py' % os.path.relpath(OFFICIAL_EXE, ROOT))


# 设置页 P2「角色文本颜色设置」R/G/B 滑条帮助图引用修正（opt_102 -> opt_101）
OPT_HELP_SITES = (
    ('R', 0x0445FC, bytes.fromhex('0fa2050bff000c24')),
    ('G', 0x04463C, bytes.fromhex('0fa3050bff000c25')),
    ('B', 0x04467C, bytes.fromhex('0fa4050bff000c26')),
)
OPT_VOICE_VOL_OFFSET = 0x044721


def patch_opt_help_script(raw):
    """等长修正设置页 P2 RGB 三条滑条的帮助图名（opt_102 -> opt_101）。"""
    data = bytearray(raw)
    old_slot = b'opt_102\x00'
    new_slot = b'opt_101\x00'
    for ch, off, prefix in OPT_HELP_SITES:
        got_pre = bytes(data[off - len(prefix):off])
        if got_pre != prefix:
            raise SystemExit('脚本 %s %#x 前缀不符：%s != %s'
                             % (ch, off, got_pre.hex(), prefix.hex()))
        if data[off] != 0x0E or data[off + 1] != len(old_slot):
            raise SystemExit('脚本 %s %#x 不是 8 B pushstring' % (ch, off))
        cur = bytes(data[off + 2:off + 2 + len(old_slot)])
        if cur == old_slot:
            data[off + 2:off + 2 + len(new_slot)] = new_slot
        elif cur != new_slot:
            raise SystemExit('脚本 %s %#x 意外内容：%r' % (ch, off, cur))
    vol = bytes(data[OPT_VOICE_VOL_OFFSET + 2:OPT_VOICE_VOL_OFFSET + 2 + len(old_slot)])
    if data[OPT_VOICE_VOL_OFFSET] != 0x0E or vol != old_slot:
        raise SystemExit('脚本语音音量处 %#x 异常：%r' % (OPT_VOICE_VOL_OFFSET, vol))
    return bytes(data)


def repair_opt_011(opt011_bytes, opt012_bytes):
    """从 opt_012 拷贝「量」字补齐 opt_011 首行「效果音音量」缺失的末字。"""
    u11, hs11 = struct.unpack_from('<II', opt011_bytes, 4)
    u12, hs12 = struct.unpack_from('<II', opt012_bytes, 4)
    if opt011_bytes[:4] != b'hzc1' or opt012_bytes[:4] != b'hzc1' or hs11 != 32 or hs12 != 32:
        raise SystemExit('opt_011 / opt_012 头部格式异常')
    _, w11, h11 = struct.unpack_from('<HHH', opt011_bytes[12:44], 6)
    _, w12, h12 = struct.unpack_from('<HHH', opt012_bytes[12:44], 6)
    if (w11, h11) != (445, 47) or (w12, h12) != (445, 47):
        raise SystemExit('opt_011 / opt_012 尺寸非预期：%dx%d / %dx%d' % (w11, h11, w12, h12))
    raw11 = bytearray(zlib.decompress(opt011_bytes[44:]))
    raw12 = zlib.decompress(opt012_bytes[44:])
    if len(raw11) != u11 or len(raw12) != u12:
        raise SystemExit('opt_011 / opt_012 解压长度与头部不符')
    stride = w11 * 4
    # 确认目标位置 (x=83..102, y=0..21) 为透明空白，再从 opt_012 (x=82..101, y=0..21) 拷贝「量」
    for y in range(22):
        dst_off = y * stride + 83 * 4
        src_off = y * stride + 82 * 4
        if any(raw11[dst_off + 3:dst_off + 20 * 4:4]):
            raise SystemExit('opt_011 目标补字区域非空（y=%d）' % y)
        raw11[dst_off:dst_off + 20 * 4] = raw12[src_off:src_off + 20 * 4]
    return opt011_bytes[:44] + zlib.compress(bytes(raw11), level=9)


def build(args):
    depot = depot_index()
    rules = load_rules()

    expect = depot[EXE]['sha1']
    src_exe = official_exe()
    if src_exe != OFFICIAL_EXE:
        print('提示：%s 缺失，改用游戏目录里的 exe' % os.path.relpath(OFFICIAL_EXE, ROOT))

    payload = os.path.join(ROOT, 'payload')
    # `payload/` 是纯派生产物：每次从空目录重建，避免上一版的孤儿文件
    # （例如改名前的 scn.hcb）留在包里被一起分发。
    if os.path.isdir(payload):
        shutil.rmtree(payload)
    os.makedirs(payload)

    applied, host_meta = patch_exe(src_exe, os.path.join(payload, EXE))

    if not os.path.exists(CN_SCRIPT):
        raise SystemExit('缺少 %s，先跑：python script/fetch_sources.py'
                         % os.path.relpath(CN_SCRIPT, ROOT))
    patched_scn = patch_opt_help_script(open(CN_SCRIPT, 'rb').read())
    with open(os.path.join(payload, SCN), 'wb') as f:
        f.write(patched_scn)

    assets, skipped = plan_assets(depot, rules)
    asset_root = os.path.join(payload, 'graph')
    if os.path.isdir(asset_root):
        shutil.rmtree(asset_root)
    for row in assets:
        dst = os.path.join(payload, row['target'].replace('/', os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        src_p = os.path.join(ASSETS_GRAPH, row['source'])
        if row['target'] == 'graph/opt_011':
            opt012_p = os.path.join(ASSETS_GRAPH, 'opt_012')
            if not os.path.exists(opt012_p):
                raise SystemExit('缺少 %s，无法补齐 opt_011 缺失的「量」字' % opt012_p)
            repaired = repair_opt_011(open(src_p, 'rb').read(), open(opt012_p, 'rb').read())
            with open(dst, 'wb') as f:
                f.write(repaired)
            row['size'] = len(repaired)
            row['sha1'] = hashlib.sha1(repaired).hexdigest()
        else:
            shutil.copy2(src_p, dst)

    os.makedirs(BASELINE, exist_ok=True)
    with open(DELTA_OUT, 'w', encoding='utf-8') as f:
        json.dump({'carried': assets, 'skipped': skipped}, f, ensure_ascii=False, indent=1)

    h = Hcb.from_file(os.path.join(payload, SCN))
    files = []
    for dp, _, fns in os.walk(payload):
        for fn in fns:
            if fn == 'METADATA.json':
                continue
            p = os.path.join(dp, fn)
            files.append({'path': os.path.relpath(p, payload).replace(os.sep, '/'),
                          'size': os.path.getsize(p), 'sha256': hash_file(p)})
    files.sort(key=lambda x: x['path'])

    ver = ''
    if os.path.exists(VERSION_FILE):
        ver = open(VERSION_FILE, encoding='utf-8').read().strip()
    meta = {
        'version': ver,
        'target': {
            'name': EXE,
            'source_sha1': expect,
            'patched_sha256': hash_file(os.path.join(payload, EXE)),
            'patched_size': os.path.getsize(os.path.join(payload, EXE)),
        },
        'patches': applied,
        'patch_bytes_total': total_bytes(),
        'patch_bytes_required': total_bytes(only_required=True),
        'host': {
            'interface': 'HoshiPlugin',
            'abi_version': 1,
            'arch': 'x86',
            'scan': 'plugin/*.plugin.dll',
            'log': 'hoshi_plugin.log',
            **host_meta,
        },
        'script': {
            'name': SCN,
            'sha256': hash_file(os.path.join(payload, SCN)),
            'size': os.path.getsize(os.path.join(payload, SCN)),
            'code_size': h.code_size,
            'entry': h.entry,
            'imports': len(h.imports),
            'title': h.title.decode('gbk', 'replace').rstrip('\x00'),
            'appended_region': len(h.data) - h.header_end,
        },
        'assets': {
            'count': len(assets),
            'bytes': sum(a['size'] for a in assets),
            'skipped_r18_conflicts': [s['path'] for s in skipped],
            'files': [{'path': a['target'], 'size': a['size'], 'sha1': a['sha1'],
                       'sha256': hash_file(os.path.join(payload, a['target'].replace('/', os.sep)))}
                      for a in assets],
        },
        'requires': {
            'r18_patch': True,
            'ansi_codepage_936': True,
            'note': 'R18 剧情素材只存在于 R18 补丁替换后的 graph_vis.bin / voice.bin 中；'
                    '资源名按 ACP 解释，故要求系统 ANSI 代码页为 936',
        },
        'payload': files,
    }
    with open(os.path.join(payload, 'METADATA.json'), 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)

    print('payload 构建完成')
    print('  exe    %s  %d B, %d 处补丁 / %d 字节（必需 %d）'
          % (EXE, meta['target']['patched_size'], len(applied),
             meta['patch_bytes_total'], meta['patch_bytes_required']))
    print('  script %s  %d B, imports %d, 标题 %r'
          % (SCN, meta['script']['size'], meta['script']['imports'], meta['script']['title']))
    print('  assets %d 个 / %.1f MB（跳过 R18 冲突 %d）'
          % (len(assets), meta['assets']['bytes'] / 1e6, len(skipped)))
    print('  合计   %d 个文件 / %.1f MB'
          % (len(files), sum(x['size'] for x in files) / 1e6))


def check(args):
    payload = os.path.join(ROOT, 'payload')
    mp = os.path.join(payload, 'METADATA.json')
    if not os.path.exists(mp):
        raise SystemExit('没有 payload/METADATA.json，先跑 build_payload.py')
    meta = json.load(open(mp, encoding='utf-8'))
    bad = 0
    for row in meta['payload']:
        p = os.path.join(payload, row['path'].replace('/', os.sep))
        if not os.path.exists(p):
            print('MISSING', row['path']); bad += 1; continue
        if os.path.getsize(p) != row['size'] or hash_file(p) != row['sha256']:
            print('CHANGED', row['path']); bad += 1
    tmp = os.path.join(ROOT, 'tmp', '_rebuild_exe.exe')
    patch_exe(official_exe(), tmp)
    if hash_file(tmp) != meta['target']['patched_sha256']:
        print('EXE 重建结果与 METADATA 不符'); bad += 1
    os.remove(tmp)
    print('check:', 'OK' if bad == 0 else '%d 项异常' % bad)
    return 0 if bad == 0 else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--plan', action='store_true')
    args = ap.parse_args()
    if args.plan:
        depot = depot_index(); rules = load_rules()
        rows, skipped = plan_assets(depot, rules)
        print('携带 %d 个 / %.1f MB；跳过 R18 冲突 %d 个'
              % (len(rows), sum(r['size'] for r in rows) / 1e6, len(skipped)))
        for s in skipped:
            print('  skip', s['path'])
        return
    if args.check:
        sys.exit(check(args))
    build(args)


if __name__ == '__main__':
    main()
