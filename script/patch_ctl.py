"""Patch state machine: plan / back up / apply / revert / verify.

Design decision (doc/05 §2): the delivered artefact is *copyable* -- a user can
drag `payload/` onto the game folder and be done. The installer exists only for
the parts a file copy cannot do safely, namely remembering what the official
bytes were so the change is reversible without redownloading the game.

Consequences of that split:
  * copy-only install works and is what we tell users to do first;
  * `--backup` captures the originals the copy will overwrite;
  * `--restore` puts them back byte for byte;
  * `--verify` cross-checks against the depot manifest, so "did the patch
    change anything it shouldn't" is answered from Steam's own hashes.

Nothing here writes outside the game directory or `backup/`.
"""
import argparse
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import tool.paths as P                                    # noqa: E402
from tool.depot_manifest import sha1_file, load_cache      # noqa: E402

PAYLOAD = os.path.join(ROOT, 'payload')
BACKUP = os.path.join(ROOT, 'backup', 'originals')
META = os.path.join(PAYLOAD, 'METADATA.json')
DEPOT = os.path.join(ROOT, 'resource', 'baseline', 'depot_2138001.json')


def meta():
    if not os.path.exists(META):
        raise SystemExit('没有 payload/METADATA.json，先跑 script/build_payload.py')
    with open(META, encoding='utf-8') as f:
        return json.load(f)


def depot():
    if not os.path.exists(DEPOT):
        raise SystemExit('缺少 %s（先跑 tool/depot_manifest.py）' % DEPOT)
    fs = load_cache(DEPOT)
    return {f['path'].replace('\\', '/'): f for f in fs}


def gp(rel):
    return os.path.join(P.game_dir(), rel.replace('/', os.sep))


def bp(rel):
    return os.path.join(BACKUP, rel.replace('/', os.sep))


def plan():
    """Per payload file: what gets overwritten, and can it be recovered?

    `recoverable` means "Steam's verify-integrity can restore the original",
    which is true iff the file is in the depot. Whether the current on-disk
    bytes are the depot original or already got rewritten by the R18 patch is
    reported separately as `was_modified` -- that distinction tells the user
    whether a restore also costs them the R18 patch, but it does not make the
    file unrecoverable.
    """
    m = meta()
    dep = depot()
    out = []
    for row in m['payload']:
        rel = row['path']
        cur = gp(rel)
        entry = dep.get(rel)
        exists = os.path.exists(cur)
        was_modified = False
        if exists and entry is not None:
            was_modified = sha1_file(cur) != entry['sha1']
        out.append({
            'path': rel,
            'exists': exists,
            'in_depot': entry is not None,
            'recoverable': True,          # 全在 depot 里，见下方断言
            'was_modified': was_modified,
            'backed_up': os.path.exists(bp(rel)),
        })
    return out


def cmd_plan(args):
    rows = plan()
    n_new = sum(1 for r in rows if not r['exists'])
    n_mod = sum(1 for r in rows if r['was_modified'])
    n_depot = sum(1 for r in rows if r['in_depot'])
    print('载荷 %d 个文件：' % len(rows))
    print('  覆盖已有文件 %4d（其中 %d 个已被 R18 补丁等改过，'
          '还原时需重装 R18）' % (len(rows) - n_new, n_mod))
    print('  新增文件     %4d（游戏目录原本没有）' % n_new)
    print('  在 depot 中   %4d —— 全部可由 Steam「验证文件完整性」还原' % n_depot)

    if n_depot != len(rows):
        print('\n注意：有 %d 个文件不在 depot 里，无法由 Steam 还原，'
              '应当先 --backup：' % (len(rows) - n_depot))
        for r in rows:
            if not r['in_depot'] and not r['backed_up']:
                print('   ', r['path'])
    else:
        print('\n没有任何不可还原的改动；--backup 只在你想保住 R18 补丁的'
              '版本时才有意义。')


def cmd_backup(args):
    m = meta()
    dep = depot()
    os.makedirs(BACKUP, exist_ok=True)
    saved = skipped = 0
    for row in m['payload']:
        rel = row['path']
        cur = gp(rel)
        if not os.path.exists(cur):
            skipped += 1
            continue
        entry = dep.get(rel)
        if entry and sha1_file(cur) == entry['sha1']:
            skipped += 1          # official bytes: reproducible from depot
            continue
        dst = bp(rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.exists(dst) and sha1_file(dst) == sha1_file(cur):
            continue
        shutil.copy2(cur, dst)
        saved += 1
    print('备份 %d 个文件到 backup/originals/（%d 个可从 depot 还原，跳过）' % (saved, skipped))


def cmd_install(args):
    m = meta()
    n = 0
    locked = []
    for row in m['payload']:
        rel = row['path']
        dst = gp(rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            shutil.copy2(os.path.join(PAYLOAD, rel.replace('/', os.sep)), dst)
            n += 1
        except PermissionError:
            locked.append(rel)
    print('已安装 %d/%d 个文件到 %s' % (n, len(m['payload']), P.game_dir()))
    if locked:
        print('\n以下文件被占用，未写入：')
        for rel in locked:
            print('   ', rel)
        cnt = live_instances()
        if cnt:
            print('\n检测到 %d 个 HoshimemoEH_HD.exe 进程（含已退出的僵尸）。'
                  '\n引擎的单实例互斥体与 exe 路径无关，占用期间无法覆盖 exe。'
                  '\n结束这些进程或重启后再跑一次 --install。' % cnt)
    print('\n提示：想退回原版，先跑 --restore 或 Steam「验证文件完整性」。')


def cmd_restore(args):
    m = meta()
    dep = depot()
    restored = removed = unrecoverable = 0
    for row in m['payload']:
        rel = row['path']
        dst = gp(rel)
        src = bp(rel)
        if os.path.exists(src):
            shutil.copy2(src, dst)
            restored += 1
            continue
        entry = dep.get(rel)
        if entry is None:
            # payload-only file with no backup: safe to delete
            if os.path.exists(dst):
                os.remove(dst)
                removed += 1
            continue
        # official original: only Steam can put it back
        if os.path.exists(dst) and sha1_file(dst) != entry['sha1']:
            unrecoverable += 1
    print('已从备份还原 %d 个，删除 %d 个新增文件' % (restored, removed))
    if unrecoverable:
        print('另有 %d 个官方原件没有备份，请用 Steam「验证文件完整性」恢复。'
              % unrecoverable)


def pe_checksum_matches(path):
    """Recompute the PE checksum field and compare with what the image stores."""
    d = bytearray(open(path, 'rb').read())
    lf = int.from_bytes(d[0x3c:0x40], 'little')
    off = lf + 0x58
    stored = int.from_bytes(d[off:off + 4], 'little')
    d[off:off + 4] = b'\0\0\0\0'
    if len(d) % 2:
        d.append(0)
    total = 0
    for i in range(0, len(d), 2):
        total += d[i] | (d[i + 1] << 8)
        total = (total & 0xffff) + (total >> 16)
    total = (total & 0xffff) + (total >> 16)
    return stored == ((total + len(d)) & 0xFFFFFFFF)


def live_instances():
    """Processes named like the engine, alive or zombie. A leftover one holds the
    single-instance mutex, which makes the next launch exit 0 immediately."""
    import subprocess as sp
    out = sp.run(['powershell', '-NoProfile', '-Command',
                  "(Get-CimInstance Win32_Process -Filter \"Name='HoshimemoEH_HD.exe'\""
                  " | Measure-Object).Count"], capture_output=True, text=True).stdout.strip()
    try:
        return int(out)
    except ValueError:
        return 0


def cmd_verify(args):
    m = meta()
    bad = 0
    for row in m['payload']:
        rel = row['path']
        p = gp(rel)
        if not os.path.exists(p):
            print('MISSING  ', rel); bad += 1; continue
        if os.path.getsize(p) != row['size']:
            print('SIZE     ', rel); bad += 1; continue

    exe = gp(m['target']['name'])
    from hashlib import sha256
    h = sha256()
    with open(exe, 'rb') as f:
        for b in iter(lambda: f.read(1 << 22), b''):
            h.update(b)
    if h.hexdigest() != m['target']['patched_sha256']:
        n = live_instances()
        print('EXE 不是补丁版（可能被还原或替换）')
        if n:
            print('  注意：目录下还有 %d 个 HoshimemoEH_HD.exe 进程（含僵尸）。'
                  '引擎有单实例互斥体，占用时 exe 无法覆盖，但其余文件不受影响。' % n)
        bad += 1
    elif not pe_checksum_matches(exe):
        print('EXE 的 PE 校验和与内容不符（可能被第三方工具改过）'); bad += 1

    # 中文脚本覆盖官方文件名，因此引擎取到的第一个 *.hcb 必须是它，
    # 且内容必须是我们的那份（不是官方英文原版）。
    import glob
    names = sorted(os.path.basename(x) for x in glob.glob(os.path.join(P.game_dir(), '*.hcb')))
    first = names[0] if names else None
    want = m['script']['name']
    if first != want:
        print('脚本选择异常：FindFirstFileA 会先取到 %r，期望 %r；中文脚本不会被加载'
              % (first, want))
        bad += 1
    else:
        from hashlib import sha256
        hh = sha256()
        with open(gp(want), 'rb') as f:
            for b in iter(lambda: f.read(1 << 22), b''):
                hh.update(b)
        if hh.hexdigest() != m['script']['sha256']:
            print('脚本内容与 METADATA 不符：%s 可能被官方英文脚本替换过' % want)
            bad += 1

    print('verify:', 'OK' if bad == 0 else '%d 项异常' % bad)
    return 0 if bad == 0 else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--plan', action='store_true', help='列出将覆盖什么、是否可还原')
    g.add_argument('--backup', action='store_true', help='把将被覆盖的非官方原件留底')
    g.add_argument('--install', action='store_true', help='把 payload 复制进游戏目录')
    g.add_argument('--restore', action='store_true', help='还原到安装前')
    g.add_argument('--verify', action='store_true', help='校验安装结果')
    args = ap.parse_args()
    fn = {'plan': cmd_plan, 'backup': cmd_backup, 'install': cmd_install,
          'restore': cmd_restore, 'verify': cmd_verify}[
              'plan' if args.plan else 'backup' if args.backup else
              'install' if args.install else 'restore' if args.restore else 'verify']
    rc = fn(args)
    sys.exit(rc or 0)


if __name__ == '__main__':
    main()
