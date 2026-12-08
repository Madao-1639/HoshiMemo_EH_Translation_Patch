"""把可选功能「文本回跳」装进游戏目录，并当场校验。

主补丁的 `payload/HoshimemoEH_HD.hcb` 是稳定版；回跳版是**另一个文件**
（`payload/HoshimemoEH_HD.hcb.jump`），安装流程不会自动装它，必须手工覆盖。

手工覆盖最容易出的错是「解压了但没复制到游戏根目录」——子目录
`可选功能-文本回跳/` 里的那份不会被引擎读到：`FindFirstFileA("*.hcb")`
只扫游戏根目录、不递归，而且它取的是字典序第一个 `*.hcb`。

本脚本就是为这个失败加的：装完立刻用字节判据确认装上去的是回跳版。

    python script/install_jump.py            # 装（覆盖游戏根目录的 .hcb）
    python script/install_jump.py --verify    # 只查当前装的是哪一版
    python script/install_jump.py --restore   # 还原成稳定版
"""
import argparse
import hashlib
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import tool.paths as P                                    # noqa: E402

PAYLOAD = os.path.join(ROOT, 'payload')
STABLE = os.path.join(PAYLOAD, 'HoshimemoEH_HD.hcb')
JUMP = STABLE + '.jump'
TARGET = 'HoshimemoEH_HD.hcb'

# 这两个偏移是稳定版 / 回跳版的判据（见 doc/03 §6.7）：
#   0x86477  稳定版 `push_global g977 ; push_i8 1` → 0f d1 03 0c 01
#            回跳版 `jmp <activate 块>`             → 06 xx xx xx xx
#   0x85E5D  稳定版 `call 0x862CE`                 → 02 ce 62 08 00
#            回跳版 `jmp <检测块>`                  → 06 xx xx xx xx
MARK_ACTIVATE = 0x86477
MARK_PERFRAME = 0x85E5D
STABLE_ACTIVATE = bytes.fromhex('0fd1030c01')
STABLE_PERFRAME = bytes.fromhex('02ce620800')


def classify(data):
    """'jump' / 'stable' / 'unknown'。"""
    if len(data) < MARK_PERFRAME + 5:
        return 'unknown'
    a = bytes(data[MARK_ACTIVATE:MARK_ACTIVATE + 5])
    p = bytes(data[MARK_PERFRAME:MARK_PERFRAME + 5])
    if a == STABLE_ACTIVATE and p == STABLE_PERFRAME:
        return 'stable'
    if a[0] == 0x06 and p[0] == 0x06:
        return 'jump'
    return 'unknown'


def other_hcb(game_dir):
    """游戏根目录里除目标之外还有没有 *.hcb（引擎取字典序第一个）。"""
    return sorted(n for n in os.listdir(game_dir)
                  if n.lower().endswith('.hcb') and n != TARGET)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--restore', action='store_true')
    a = ap.parse_args(argv)

    game = P.game_dir()
    dst = os.path.join(game, TARGET)
    if not os.path.isdir(game):
        print('[失败] 游戏目录不存在：%s' % game)
        return 1
    if not os.path.isfile(dst):
        print('[失败] %s 里没有 %s' % (game, TARGET))
        return 1

    cur = classify(open(dst, 'rb').read())

    if a.verify:
        print('当前 %s：%s' % (TARGET, cur))
        extra = other_hcb(game)
        if extra:
            print('注意：根目录还有其它 *.hcb —— 引擎取字典序第一个：%s'
                  % ', '.join(extra))
        return 0 if cur == 'jump' else 1

    src = STABLE if a.restore else JUMP
    if not os.path.isfile(src):
        print('[失败] 缺少 %s' % os.path.relpath(src, ROOT))
        if not a.restore:
            print('       先跑 python script/build_jump.py')
        return 1

    want = classify(open(src, 'rb').read())
    if want == 'unknown':
        print('[失败] %s 不是可识别的脚本（判据见本文件 MARK_*）'
              % os.path.relpath(src, ROOT))
        return 1

    # 只比「首字节形态」不够：同类型的旧构建也会被判成同一版。
    # 再比一次内容哈希，才是「当前装的就是这份产物」。
    src_hash = hashlib.sha256(open(src, 'rb').read()).digest()
    dst_hash = hashlib.sha256(open(dst, 'rb').read()).digest()
    if cur == want and src_hash == dst_hash:
        print('已经是 %s 版的这份产物，无需改动。' % want)
        return 0
    if cur == want:
        print('版本类型相同但内容不同（已装的是另一次构建），将覆盖。')

    shutil.copy2(src, dst)
    got = classify(open(dst, 'rb').read())
    print('已安装 %s 版 → %s' % (want, dst))
    print('  安装前：%s' % cur)
    print('  安装后：%s' % got)

    extra = other_hcb(game)
    if extra:
        print('[警告] 根目录还有其它 *.hcb，引擎取字典序第一个：%s'
              % ', '.join(extra))

    if got != want:
        print('[失败] 复制后判据不符，文件可能被占用或复制被拦截')
        return 1
    print('校验通过：引擎启动后读到的就是 %s 版。' % want)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
