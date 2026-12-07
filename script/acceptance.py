"""End-to-end acceptance: build a throwaway game dir, install, launch, assert.

Purpose: verify the payload on a machine whose real game directory must not be
touched, and make that verification repeatable rather than a one-off transcript.

How the sandbox is built: every file is hard-linked from the game dir (zero extra
bytes on disk) except `HoshimemoEH_HD.exe`, which is copied from `payload/` so the
installed engine is the patched one. Hard links are replaced by rename-aside when
a stale process still maps the original.

Refuses to run while any `HoshimemoEH_HD.exe` process exists: the engine holds a
single-instance mutex whose name is computed at run time, so it is global to the
machine and unrelated to the exe path. A leftover process -- even a zombie that
already exited -- makes the new instance exit 0 without a window.

  python script/acceptance.py --sandbox E:/_hm_sandbox
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import tool.paths as P                                    # noqa: E402

EXE = 'HoshimemoEH_HD.exe'
PAYLOAD = os.path.join(ROOT, 'payload')
META = os.path.join(PAYLOAD, 'METADATA.json')
SUBDIRS = ('graph', 'graph_bs', 'movie')
u32 = ctypes.windll.user32


class RECT(ctypes.Structure):
    _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long),
                ('right', ctypes.c_long), ('bottom', ctypes.c_long)]


def engine_processes():
    out = subprocess.run(
        ['powershell', '-NoProfile', '-Command',
         "(Get-CimInstance Win32_Process -Filter \"Name='HoshimemoEH_HD.exe'\""
         " | Measure-Object).Count"], capture_output=True, text=True).stdout.strip()
    try:
        return int(out)
    except ValueError:
        return 0


def replace_locked(dst, src):
    """Write `src` over `dst`, tolerating a file that is still mapped."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        try:
            os.remove(dst)
        except PermissionError:
            aside = dst + '.locked'
            if os.path.exists(aside):
                os.remove(aside)
            os.rename(dst, aside)
    shutil.copy2(src, dst)


def build_sandbox(sb):
    game = P.game_dir()
    shutil.rmtree(sb, ignore_errors=True)
    os.makedirs(sb, exist_ok=True)

    def link_or_copy(src, dst):
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)

    for name in os.listdir(game):
        if name == EXE:
            continue
        src = os.path.join(game, name)
        if os.path.isdir(src):
            continue
        link_or_copy(src, os.path.join(sb, name))
    for sub in SUBDIRS:
        s = os.path.join(game, sub)
        if not os.path.isdir(s):
            continue
        d = os.path.join(sb, sub)
        os.makedirs(d, exist_ok=True)
        for f in os.listdir(s):
            link_or_copy(os.path.join(s, f), os.path.join(d, f))

    meta = json.load(open(META, encoding='utf-8'))
    for row in meta['payload']:
        rel = row['path']
        replace_locked(os.path.join(sb, rel.replace('/', os.sep)),
                       os.path.join(PAYLOAD, rel.replace('/', os.sep)))
    for dp, _, fns in os.walk(sb):
        for f in fns:
            if f.endswith('.locked'):
                try:
                    os.remove(os.path.join(dp, f))
                except OSError:
                    pass
    return len(meta['payload'])


def window_of(pid):
    found = []

    def cb(hwnd, _lp):
        owner = wt.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid:
            return True
        name = ctypes.create_string_buffer(256)
        u32.GetClassNameA(hwnd, name, 256)
        if name.value == b'HS_MAIN_WINDOW_CLASS00':
            found.append(hwnd)
            return False
        return True

    u32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_int, wt.HWND, wt.LPARAM)(cb), 0)
    return found[0] if found else 0


def launch_and_read(sb, splash_wait):
    proc = subprocess.Popen([os.path.join(sb, EXE)], cwd=sb)
    deadline = time.time() + 60
    hwnd = 0
    while time.time() < deadline:
        hwnd = window_of(proc.pid)
        if hwnd:
            break
        if proc.poll() is not None:
            proc.wait()
            return {'ok': False, 'reason': 'engine exited rc=%s before creating a window'
                                           % proc.returncode}
        time.sleep(0.4)
    if not hwnd:
        proc.kill()
        return {'ok': False, 'reason': 'no window within 60s'}

    try:
        time.sleep(splash_wait)
        buf = ctypes.create_unicode_buffer(512)
        u32.GetWindowTextW(hwnd, buf, 512)
        r = RECT()
        u32.GetClientRect(hwnd, ctypes.byref(r))
        return {'ok': True, 'title': buf.value,
                'client': (r.right - r.left, r.bottom - r.top)}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sandbox', default=r'E:\_hm_sandbox')
    ap.add_argument('--splash-wait', type=float, default=28.0)
    ap.add_argument('--keep', action='store_true')
    args = ap.parse_args()

    n = engine_processes()
    if n:
        raise SystemExit(
            '机器上有 %d 个 HoshimemoEH_HD.exe 进程（含僵尸）。\n'
            '引擎用运行时拼名字的单实例互斥体，与 exe 路径无关，'
            '新实例会立刻退出、无法验证。\n'
            '请先结束这些进程或重启。' % n)

    print('1/3 建立沙盒 %s …' % args.sandbox)
    installed = build_sandbox(args.sandbox)
    print('   安装 %d 个载荷文件' % installed)

    print('2/3 启动并读取窗口事实 …')
    res = launch_and_read(args.sandbox, args.splash_wait)
    if not res['ok']:
        raise SystemExit('   失败：' + res['reason'])

    print('3/3 断言')
    title = res['title']
    client = res['client']
    checks = [
        ('窗口标题是中文', title.startswith('星空的记忆'), title),
        ('客户区 1920x1080', client == (1920, 1080), client),
    ]
    bad = 0
    for label, ok, got in checks:
        print('   %-18s %s   (实测 %r)' % (label, 'OK  ' if ok else 'FAIL', got))
        bad += 0 if ok else 1

    if not args.keep:
        shutil.rmtree(args.sandbox, ignore_errors=True)
        print('   沙盒已清理')
    print('\n结果:', 'PASS' if bad == 0 else '%d 项失败' % bad)
    return 0 if bad == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
