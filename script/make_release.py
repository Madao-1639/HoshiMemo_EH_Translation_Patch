"""把 `payload/` 打成 `release/` 下的分发包。

目录结构
--------
    release/
    ├── README.txt                 安装说明（取自 resource/release/）
    ├── asset/                     补丁载荷：内容与游戏目录同构
    │   ├── HoshimemoEH_HD.exe     官方引擎 + 3 处等长改动（共 4 字节）
    │   ├── HoshimemoEH_HD.hcb     GBK 简体中文脚本（覆盖官方英文脚本）
    │   └── graph/…                170 个中文化素材
    └── version/<版本>/
        └── METADATA.json          该版本的校验元数据

为什么 `asset/` 只放游戏目录该有的东西
--------------------------------------
`asset/` 就是用户要拖进游戏目录的那一层：`asset/graph/a.png` 落到
`<游戏目录>/graph/a.png`。说明与元数据若放进 `asset/`，会被一起拖进游戏目录，
变成无关文件，所以它们留在包根与 `version/` 下。

为什么元数据按版本分目录
------------------------
同一版本可以并存（热修、回滚），`version/<版本>/` 各带一份完整清单，
用于事后核对某个具体版本发了哪些文件。

版本号取工程根的 `VERSION`（不带 `v` 前缀，它直接成为目录名）；
`--version` 只覆盖本次产物的目录名，不回写 `VERSION`。

用法
----
    python script/make_release.py                 # 版本取 VERSION
    python script/make_release.py --version 0.1.1 # 不改 VERSION，临时打一份
    python script/make_release.py --zip           # 额外打 zip 包
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

PAYLOAD = os.path.join(ROOT, 'payload')
RELEASE = os.path.join(ROOT, 'release')
VERSION_FILE = os.path.join(ROOT, 'VERSION')
README_SRC = os.path.join(ROOT, 'resource', 'release', 'README.txt')
METADATA = os.path.join(PAYLOAD, 'METADATA.json')

# 可选功能「文本回跳」：由 script/build_jump.py 从 payload 里的稳定脚本派生。
# 它**不进** `asset/` 的游戏目录同构层，而是单独放进一个子目录：
# 主包用法是「全选拖进游戏目录」，两份同名 hcb 同级会出现覆盖歧义。
JUMP_HCB_SRC = os.path.join(PAYLOAD, 'HoshimemoEH_HD.hcb.jump')
JUMP_README_SRC = os.path.join(ROOT, 'resource', 'release',
                               'README-可选功能-文本回跳.txt')
JUMP_DIR_NAME = '可选功能-文本回跳' 


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 22), b''):
            h.update(b)
    return h.hexdigest()


def read_version():
    if not os.path.exists(VERSION_FILE):
        raise SystemExit('缺少 VERSION')
    v = open(VERSION_FILE, encoding='utf-8').read().strip()
    if not v:
        raise SystemExit('VERSION 为空')
    return v


def build(version=None):
    if not os.path.exists(METADATA):
        raise SystemExit('没有 payload/METADATA.json，先跑 script/build_payload.py')
    ver = version or read_version()

    asset = os.path.join(RELEASE, 'asset')
    if os.path.isdir(asset):
        shutil.rmtree(asset)
    # `*.hcb.jump` 是可选功能的构建产物，绝不能进 `asset/`——
    # 那一层会被整份拖进游戏目录，多出来的脚本会让用户看到两个 hcb。
    shutil.copytree(PAYLOAD, asset,
                    ignore=shutil.ignore_patterns('METADATA.json', '*.hcb.jump'))

    if os.path.exists(README_SRC):
        shutil.copy2(README_SRC, os.path.join(RELEASE, 'README.txt'))
    else:
        print('警告：缺 %s，发布包将没有安装说明'
              % os.path.relpath(README_SRC, ROOT))

    # 可选功能：子目录内放**同名** hcb，用户复制过去即覆盖，不需要改名。
    jump_row = None
    jump_dir = os.path.join(RELEASE, JUMP_DIR_NAME)
    if os.path.isdir(jump_dir):
        shutil.rmtree(jump_dir)
    if os.path.isfile(JUMP_HCB_SRC):
        os.makedirs(jump_dir)
        shutil.copy2(JUMP_HCB_SRC, os.path.join(jump_dir, 'HoshimemoEH_HD.hcb'))
        if os.path.isfile(JUMP_README_SRC):
            shutil.copy2(JUMP_README_SRC, os.path.join(jump_dir, 'README.txt'))
        jump_row = {
            'dir': JUMP_DIR_NAME,
            'hcb': '%s/HoshimemoEH_HD.hcb' % JUMP_DIR_NAME,
            'size': os.path.getsize(JUMP_HCB_SRC),
            'sha256': sha256(JUMP_HCB_SRC),
            'base_sha256': sha256(os.path.join(os.path.join(PAYLOAD),
                                               'HoshimemoEH_HD.hcb')),
        }

    ver_dir = os.path.join(RELEASE, 'version', ver)
    os.makedirs(ver_dir, exist_ok=True)
    meta = json.load(open(METADATA, encoding='utf-8'))
    meta['version'] = ver
    # 清单里补上发布层才有的文件，让 release/ 自包含
    meta['release_files'] = []
    for dirpath, _, fns in os.walk(asset):
        for fn in fns:
            p = os.path.join(dirpath, fn)
            meta['release_files'].append({
                'path': os.path.relpath(p, asset).replace(os.sep, '/'),
                'size': os.path.getsize(p),
                'sha256': sha256(p),
            })
    if jump_row:
        meta['optional'] = {'text_jump': jump_row}
    for extra in ('README.txt',):
        p = os.path.join(RELEASE, extra)
        if os.path.exists(p):
            meta['release_files'].append({'path': extra, 'size': os.path.getsize(p),
                                          'sha256': sha256(p)})
    meta['release_files'].sort(key=lambda x: x['path'])
    with open(os.path.join(ver_dir, 'METADATA.json'), 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)

    total = sum(r['size'] for r in meta['release_files'])
    print('release 构建完成  版本 %s' % ver)
    print('  asset/  %d 个文件 / %.1f MB' % (len(meta['release_files']) - 1,
                                            (total - os.path.getsize(
                                                os.path.join(RELEASE, 'README.txt'))) / 1e6
                                            if os.path.exists(os.path.join(RELEASE, 'README.txt'))
                                            else total / 1e6))
    print('  说明    README.txt')
    if jump_row:
        print('  可选     %s/HoshimemoEH_HD.hcb（%d B，基于 %s…）'
              % (JUMP_DIR_NAME, jump_row['size'],
                 jump_row['base_sha256'][:16]))
    else:
        print('  可选     无（payload/HoshimemoEH_HD.hcb.jump 不存在，'
              '需要时先跑 python script/build_jump.py）')
    print('  元数据  version/%s/METADATA.json' % ver)
    return ver


def make_zip(ver):
    name = 'HoshiMemo_EH_Translation_Patch_%s.zip' % ver
    out = os.path.join(RELEASE, name)
    if os.path.exists(out):
        os.remove(out)
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for dirpath, _, fns in os.walk(os.path.join(RELEASE, 'asset')):
            for fn in fns:
                p = os.path.join(dirpath, fn)
                arc = os.path.relpath(p, os.path.join(RELEASE, 'asset'))
                z.write(p, arc)
        rp = os.path.join(RELEASE, 'README.txt')
        if os.path.exists(rp):
            z.write(rp, 'README.txt')
        jd = os.path.join(RELEASE, JUMP_DIR_NAME)
        for dirpath, _, fns in os.walk(jd):
            for fn in fns:
                p = os.path.join(dirpath, fn)
                arc = os.path.relpath(p, RELEASE)
                z.write(p, arc)
    print('  压缩包  %s (%.1f MB)' % (name, os.path.getsize(out) / 1e6))


def check(ver):
    """核对 release 产物与 payload 一致。"""
    meta_path = os.path.join(RELEASE, 'version', ver, 'METADATA.json')
    if not os.path.exists(meta_path):
        raise SystemExit('没有 version/%s/METADATA.json' % ver)
    meta = json.load(open(meta_path, encoding='utf-8'))
    bad = 0
    for r in meta['release_files']:
        base = os.path.join(RELEASE, 'asset')
        p = (os.path.join(RELEASE, r['path']) if r['path'] == 'README.txt'
             else os.path.join(base, r['path'].replace('/', os.sep)))
        if not os.path.exists(p):
            print('MISSING', r['path']); bad += 1
        elif os.path.getsize(p) != r['size'] or sha256(p) != r['sha256']:
            print('CHANGED', r['path']); bad += 1
    print('check:', 'OK' if bad == 0 else '%d 项异常' % bad)
    return 0 if bad == 0 else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--version', default=None, help='只覆盖本次目录名，不回写 VERSION')
    ap.add_argument('--zip', action='store_true', help='额外打 zip 包')
    ap.add_argument('--check', action='store_true', help='核对现有 release 产物')
    args = ap.parse_args()
    if args.check:
        sys.exit(check(args.version or read_version()))
    ver = build(args.version)
    if args.zip:
        make_zip(ver)


if __name__ == '__main__':
    main()
