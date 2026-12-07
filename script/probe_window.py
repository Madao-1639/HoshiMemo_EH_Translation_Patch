"""Launch the patched engine and read back the facts that prove CJK rendering.

No screenshots: every assertion is a Win32 call or a GDI query.

  * window title        -> GetWindowTextW          (header `title` reached the UI)
  * client rect         -> GetClientRect           (HD resolution preserved)
  * font pool at 0x86   -> EnumFontFamiliesExA     (charset patch has candidates)

Exits non-zero if the title is not the Chinese one, so this doubles as a smoke
test after installing.
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import tool.paths as P                                    # noqa: E402

u32 = ctypes.windll.user32
g32 = ctypes.windll.gdi32

CLASS = b'HS_MAIN_WINDOW_CLASS00'
EXPECT_TITLE_PREFIX = '星空的记忆'


class RECT(ctypes.Structure):
    _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long),
                ('right', ctypes.c_long), ('bottom', ctypes.c_long)]


class LOGFONTA(ctypes.Structure):
    _fields_ = [('lfHeight', ctypes.c_long), ('lfWidth', ctypes.c_long),
                ('lfEscapement', ctypes.c_long), ('lfOrientation', ctypes.c_long),
                ('lfWeight', ctypes.c_long), ('lfItalic', ctypes.c_byte),
                ('lfUnderline', ctypes.c_byte), ('lfStrikeOut', ctypes.c_byte),
                ('lfCharSet', ctypes.c_byte), ('lfOutPrecision', ctypes.c_byte),
                ('lfClipPrecision', ctypes.c_byte), ('lfQuality', ctypes.c_byte),
                ('lfPitchAndFamily', ctypes.c_byte), ('lfFaceName', ctypes.c_char * 32)]


class ENUMLOGFONTEXA(ctypes.Structure):
    _fields_ = [('elfLogFont', LOGFONTA), ('elfFullName', ctypes.c_byte * 64),
                ('elfStyle', ctypes.c_byte * 32), ('elfScript', ctypes.c_byte * 32)]


def stale_instances():
    """Count processes named like the engine, dead or alive."""
    import subprocess as sp
    out = sp.run(['powershell', '-NoProfile', '-Command',
                  "(Get-CimInstance Win32_Process -Filter \"Name='HoshimemoEH_HD.exe'\""
                  " | Measure-Object).Count"],
                 capture_output=True, text=True).stdout.strip()
    try:
        return int(out)
    except ValueError:
        return 0


def find_window_of(pid):
    """First visible top-level window of class CLASS owned by `pid`.

    FindWindowA matches the first such window on the whole desktop, so with more
    than one instance alive it happily returns somebody else's window -- which
    makes the title assertion meaningless. Filter by process id instead.
    """
    found = []

    def cb(hwnd, _lp):
        owner = wt.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid:
            return True
        name = ctypes.create_string_buffer(256)
        u32.GetClassNameA(hwnd, name, 256)
        if name.value == CLASS:
            found.append(hwnd)
            return False
        return True

    u32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_int, wt.HWND, wt.LPARAM)(cb), 0)
    return found[0] if found else 0


def font_pool(charset):
    lf = LOGFONTA()
    lf.lfCharSet = charset
    names = []

    def cb(lpelfe, _ntme, ftype, _p):
        if ftype & 4:                                # TRUETYPE_FONTTYPE
            e = ENUMLOGFONTEXA.from_address(lpelfe)
            face = bytes(e.elfLogFont.lfFaceName).split(b'\0')[0]
            if not face.startswith(b'@'):
                names.append(face.decode('gbk', 'replace'))
        return 1

    hdc = u32.GetDC(None)
    g32.EnumFontFamiliesExA(hdc, ctypes.byref(lf), ctypes.WINFUNCTYPE(
        ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
        ctypes.c_void_p)(cb), 0, 0)
    u32.ReleaseDC(None, hdc)
    return names


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--timeout', type=float, default=60.0)
    ap.add_argument('--game-dir', default=None)
    args = ap.parse_args()

    game = args.game_dir or P.game_dir()
    exe = os.path.join(game, 'HoshimemoEH_HD.exe')
    if not os.path.exists(exe):
        raise SystemExit('找不到 %s' % exe)

    proc = subprocess.Popen([exe], cwd=game)
    try:
        deadline = time.time() + args.timeout
        hwnd = 0
        while time.time() < deadline:
            hwnd = find_window_of(proc.pid)
            if hwnd:
                break
            if proc.poll() is not None:
                stale = stale_instances()
                hint = ('\n  游戏目录下已有 %d 个 HoshimemoEH_HD.exe 进程（含已退出的僵尸）。\n'
                        '  引擎有单实例互斥体，它们会让新进程立刻退出。\n'
                        '  请结束这些进程或重启后再跑本脚本。' % stale) if stale else ''
                raise SystemExit('引擎提前退出，返回码 %s%s' % (proc.returncode, hint))
            time.sleep(0.4)
        if not hwnd:
            raise SystemExit('%gs 内没找到窗口（类名 %s）' % (args.timeout, CLASS.decode()))

        time.sleep(3.5)                              # let the splash settle
        buf = ctypes.create_unicode_buffer(512)
        u32.GetWindowTextW(hwnd, buf, 512)
        title = buf.value
        r = RECT()
        u32.GetClientRect(hwnd, ctypes.byref(r))
        client = (r.right - r.left, r.bottom - r.top)

        print('窗口标题 : %r' % title)
        print('客户区   : %dx%d' % client)
        for cs, label in ((0x80, 'SHIFTJIS 0x80'), (0x86, 'GB2312 0x86')):
            pool = font_pool(cs)
            print('字体族%s : %d' % (label, len(pool)))

        ok = title.startswith(EXPECT_TITLE_PREFIX) and client == (1920, 1080)
        print('\n结果:', 'OK' if ok else '不符合预期')
        return 0 if ok else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == '__main__':
    sys.exit(main())
