"""把构建所需的外部来源，复制成本地副本。

目的：让 `build_payload.py` 不再依赖游戏安装目录之外的任何东西。

    resource/source/       现有汉化包的脚本与素材（第三方来源）
    resource/assets/   同上，graph/ 素材按目标文件名存放
    resource/baseline/     depot 基线、R18 作用域清单（这两份入库，可复跑）
    backup/official/       游戏原生原件（官方 exe / 官方脚本）
    backup/asset_restore/  被本补丁覆盖的原生文件（R18 状态）

`resource/source/`、`resource/assets/`、`backup/` 都不入库（见 `.gitignore`），
它们是本机副本，可随时由本脚本重建。`resource/baseline/` 里的两份 JSON 入库。

    python script/fetch_sources.py            # 建立/刷新全部副本
    python script/fetch_sources.py --check    # 只核对现有副本是否齐全
"""
import argparse
import hashlib
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import tool.paths as P                                    # noqa: E402
from tool.depot_manifest import load_cache, save_cache, sha1_file  # noqa: E402
import tool.depot_manifest as dm                          # noqa: E402

RESOURCE = os.path.join(ROOT, 'resource')
BACKUP = os.path.join(ROOT, 'backup')
DEPOT = os.path.join(RESOURCE, 'baseline', 'depot_2138001.json')

EXE = 'HoshimemoEH_HD.exe'
HCB = 'HoshimemoEH_HD.hcb'
# 本补丁会覆盖的、且处于 R18 作用域内的三个界面图
R18_UI = ('opt_parts', 'a_mas_p1', 'a_top_p1')


def dep():
    return {f['path'].replace('\\', '/'): f for f in load_cache(DEPOT)}


def cp(src, dst, overwrite):
    if not os.path.exists(src):
        return 'MISSING_SRC'
    if os.path.exists(dst) and not overwrite:
        if sha1_file(src) == sha1_file(dst):
            return 'OK'
        return 'STALE'
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)
    return 'COPIED'


def plan():
    """(类别, 源, 目标) 三联，供 fetch 与 check 共用。"""
    exp = P.get('exp_pack')
    game = P.game_dir()
    jobs = []

    # --- 第三方：现有汉化包 ---
    jobs.append(('resource', os.path.join(exp, HCB),
                 os.path.join(RESOURCE, 'source', HCB)))
    # 素材：按「与官方原件不同」判定，而不是读 asset_delta.json ——
    # 后者是构建产物，可能滞后于 depot 基线（曾漏掉 `x禁止`）。
    d = dep()
    src_dir = os.path.join(exp, 'graph')
    for name in sorted(os.listdir(src_dir)):
        try:
            target = name.encode('gbk').decode('cp932')
        except (UnicodeDecodeError, UnicodeEncodeError):
            target = name
        entry = d.get('graph/' + target)
        if entry is None:
            continue
        src = os.path.join(src_dir, name)
        if sha1_file(src) == entry['sha1']:
            continue
        jobs.append(('resource', src,
                     os.path.join(RESOURCE, 'assets', 'graph', target)))

    # --- 原生：官方原件 ---
    jobs.append(('backup', os.path.join(game, EXE),
                 os.path.join(BACKUP, 'official', EXE)))
    # 官方脚本此时是中文版（补丁已装），官方原件在 resall/
    jobs.append(('backup', os.path.join(game, 'resall', HCB),
                 os.path.join(BACKUP, 'official', HCB)))

    # --- 原生：R18 状态下的三个界面图 ---
    for n in R18_UI:
        jobs.append(('backup', os.path.join(game, 'res18', n),
                     os.path.join(BACKUP, 'asset_restore', 'r18', n)))
    return jobs


def ensure_baseline():
    """depot 基线入库，但首次需要从本机 Steam 生成。"""
    if os.path.exists(DEPOT):
        return False
    manifest = P.get('steam_manifest')
    if not os.path.exists(manifest):
        raise SystemExit(
            '缺少 depot 基线，且找不到 Steam manifest：%s\n'
            '在 paths.local.json 里配置 `steam_manifest`。' % manifest)
    files = dm.load(manifest)
    save_cache(files, DEPOT)
    print('已生成 depot 基线：%s（%d 条目）' % (os.path.relpath(DEPOT, ROOT), len(files)))
    return True


def ensure_r18_scope():
    """R18 作用域清单入库；缺失时从 <游戏目录>/res18/ 生成。"""
    out = os.path.join(RESOURCE, 'baseline', 'r18_scope.json')
    if os.path.exists(out):
        return out
    root = os.path.join(P.game_dir(), 'res18')
    if not os.path.isdir(root):
        raise SystemExit('找不到 %s，无法生成 R18 作用域清单' % root)
    files, also = [], []
    for f in sorted(os.listdir(root)):
        if f.endswith(('.bin', '.hcb')):
            also.append(f)
        else:
            files.append('graph/' + f)
    payload = {
        '_comment': [
            'R18 官方补丁改写的文件清单（相对游戏目录）。',
            '由 script/fetch_sources.py 从 <游戏目录>/res18/ 的实际内容生成。',
            '',
            '含义：这些文件的数据属于 R18 补丁的作用域。本补丁默认不覆盖它们，',
            '例外见 asset_rules.json 的 language_overrides_r18（内嵌文字的界面图，语言优先）。',
        ],
        'files': files,
        'also_replaced': also,
    }
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
        f.write('\n')
    print('已生成 R18 作用域清单：%s（%d 项）'
          % (os.path.relpath(out, ROOT), len(files) + len(also)))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--overwrite', action='store_true')
    args = ap.parse_args()

    ensure_baseline()
    ensure_r18_scope()

    jobs = plan()
    counts = {}
    bytes_total = 0
    for cat, src, dst in jobs:
        if args.check:
            st = 'OK' if os.path.exists(dst) else 'MISSING'
            if st == 'MISSING':
                counts[st] = counts.get(st, 0) + 1
                print(f'  缺少 {os.path.relpath(dst, ROOT)}')
            continue
        st = cp(src, dst, args.overwrite)
        counts[st] = counts.get(st, 0) + 1
        if os.path.exists(dst):
            bytes_total += os.path.getsize(dst)
        if st not in ('OK', 'COPIED'):
            print(f'  {st:12} {os.path.relpath(dst, ROOT)}  <- {src}')

    print()
    print('resource/:', sum(1 for c, _, d in jobs if c == 'resource'),
          '份，', 'backup/:', sum(1 for c, _, d in jobs if c == 'backup'), '份')
    for k, v in sorted(counts.items()):
        print(f'  {k:12} {v}')
    if not args.check:
        print(f'  本地副本合计 {bytes_total/1e6:.1f} MB')


if __name__ == '__main__':
    main()
