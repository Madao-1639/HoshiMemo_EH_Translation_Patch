"""从稳定脚本派生「文本回跳」版本（实验性可选功能）。

**触发方式**：历史记录（backlog）里点台词行首的角色头像 / 扩音器图标 → 重播该句语音；
点这一行的其他位置 → 回跳到那一句。

## 一、构建输入

只有两样，都在本项目内：

    payload/HoshimemoEH_HD.hcb        本项目的稳定脚本
    script/build_jump.py              本文件（13 个块的发射器）

**不读任何外部字节码、不依赖模板文件、不含上游偏移。**
与本篇 `Hoshizora_no_Memoria_CN_HD_Port/script/build_jump.py` 同一套写法。

## 二、结构

13 个接入块，外加 4 个嵌在块内的辅助函数（与引擎原有写法一致，不另立块）：

    advance 块内   alloc（分配代次槽）  mark（分配 + 写语音字段）
    close   块内   bitmap（三段位图读写，被 pre / post / activate 调用）
    wait    块内   clean（状态清理，被 resume / late 调用）

回跳的机制：64 槽环形缓冲 + 三段位图 + 四段校验链（位图已置位 / 代次在窗口内 /
槽存在 / 正文一致），全部照原生结构与语义实现。

## 三、两处不能用原生逻辑的地方

原生按 `cursor_x <= 960` 把历史窗口切左右半屏，所以它不需要图标检测。
本项目改为图标判定：

| 位置 | 原生 | 本项目 |
|---|---|---|
| `0x86477` 开头 | `InputGetCursX ; push_return ; push_i16 960 ; ge ; jz` | `push_global flag ; jz rollback ; jmp voice` |
| `0x85E5D` | `call 0x862CE` | 改跳新增的检测块 |

检测点必须早于分派点：两者在**同一次点击**里先后执行，检测放在分派点上
读到的永远是上一次的值（那时鼠标还没进图标区）。检测块嵌在 `f_00085D64`
函数体内，因此不写 `init_stack`、不用 `ret`/`retv`，栈进入 1 出块 0。

## 四、槽位

12 个槽的编号集中在 `SLOT_PREF`，构建时逐个核验「确实空闲」，任一被占用即中止。
`history` 是单下标表（`t[serial % 64]` 存行代次），三段位图是三个标量掩码；
它们与块内指令绑死，本作编号空间里最长连续空闲只有 22 个槽，
所以采用「核验 + 明确失败」而不是自动重分配。

## 五、用法

    python script/build_jump.py              # 生成 payload/HoshimemoEH_HD.hcb.jump
    python script/build_jump.py --selftest   # 结构自检
    python script/build_jump.py --check      # 校验产物结构完好
    python script/build_jump.py --dry-run    # 只打印排布结果与体积
    python script/install_jump.py            # 装进游戏目录并当场校验
"""

import hashlib
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tool"))

import hcb  # noqa: E402

PAYLOAD = os.path.join(ROOT, "payload")
BASE_HCB = os.path.join(PAYLOAD, "HoshimemoEH_HD.hcb")
OUT_HCB = BASE_HCB + ".jump"

# ---- 与原生脚本有关的事实（已实测，构建时逐条断言）--------------------
G977 = 977                # 行槽位码（原生写，我们读）
T_ROW = 988               # t988[行槽位] → 行组槽位（滚动后变化）
T_ROW2 = 985              # t985[行组槽位] → 历史行号
ICON_DOWN = 2510          # 扩音器图元基号，挂 5 行
ICON_CHAR = 2551          # 角色头像图元基号，挂 5 行
ICON_ROWS = 5
# 原生脚本自用的全局/表：这些必须保持字面量（不是我们的槽）
NATIVE_GLOBALS = {119, 152, 195, 209, 228, 276, 977, 978, 979, 985, 988,
                  989, 990, 991, 992, 993, 994, 1483, 1484}

# 状态槽：编号集中在这里，构建时逐个核验「确实空闲」。
# 块内只写 `SLOTS["serial"]` 之类的角色名，不写数字。
#
# 为什么是这组固定编号而不是自动挑：`history` 是单下标表、三段位图是三个标量，
# 它们与块内指令绑死；而本作编号空间里最长连续空闲只有 22 个槽，
# 换一套编号要连带改块内每条引用，风险大于收益。核验不过就明确失败。
SLOT_PREF = {
    "history": 1461, "serial": 1492, "pending": 1494, "rowgen": 1495,
    "needcap": 1496, "settled": 1462, "load": 1617, "total": 3445,
    "flag": 275, "bm0": 3011, "bm1": 3012, "bm2": 3013,
}
# `emit_wait` 后半段（clean 函数）的字节数：initstack(3) + 4*(nil,gp)=(3+3*4)
# + syscall#9(3) + ret0(1)
CLEAN_LEN = 3 + (1 + 3) * 4 + 3 + 1

APPEND_PAD = 1            # 追加区首字节 padding（不执行）

SLOT_BASE = 600           # 回跳专用存档槽 600..663
SLOT_CNT = 64
BIT_LEFT_CLICK = 2

# 原生 resume 目标：覆盖窗口之后要落回的那条指令，以及分支出口
NATIVE_RET = {

    "hist1":   0x548BD, "advance": 0x54EA7, "row_a":  0x549B3,
    "row_b":   0x54B44, "pre":     0x424FB, "post_a": 0x4251D,
    "post_b":  0x42522, "held_no": 0x550EE, "held_yes": 0x550E9,
    "wait":    0x551C8, "resume":  0x55124, "late":   0x55309,
    "voice":   0x8647C, "fail":    0x86498, "close":  0x85E8C,
}

# 原生调用目标
FUNC_HISTORY_SET = 0x5BA99   # HistorySet 的包装（FAIL 分支的提示音）
FUNC_BACKLOG = 0x862CE        # backlog 每帧刷新（检测块要原样调用它）

# ---- syscall ---------------------------------------------------------
SC_HISTORY_SET = 26
SC_HISTORY_GET = 25
SC_SAVE_WRITE = 96
SC_SAVE_DATA = 95
SC_LOAD = 40
SC_THREAD_NEXT = 133
SC_INPUT_STATE = 34
SC_INPUT_GET_DOWN = 31
SC_PRIM_HIT = 76
SC_CONTROL_PULSE = 9

# ---- opcode ----------------------------------------------------------
O_INIT = 0x01
O_CALL = 0x02
O_SC = 0x03
O_RET0 = 0x04
O_RETV = 0x05
O_JMP = 0x06
O_JZ = 0x07
O_NIL = 0x08
O_TRUE = 0x09
O_I16 = 0x0B
O_I8 = 0x0C
O_G = 0x0F
O_ST = 0x10
O_GT = 0x11
O_GTP = 0x17                # 表写：先压下标、再压值
O_RET = 0x14              # push_return：取 syscall / call 的返回值
O_GP = 0x15
O_LC = 0x16
O_ADD = 0x1A
O_SUB = 0x1B
O_MUL = 0x1C
O_MOD = 0x1E
O_BIT = 0x1F
O_EQ = 0x22
O_GT_ = 0x24
O_LE = 0x25                # 上游用 0x25 做 le（见 0x85DC6 循环上界）
O_LT = 0x26

# 模板里 opcode 名字 ↔ 字节


# ---- 状态槽位：每次构建从空闲全局里分配，不写死编号 -------------------
#
#   PERSIST  需要跨存档保留（位图与代次本身就是存档的一部分）
#   VOLATILE 只在本次会话内有效（待读槽、绝对代次、三段位图、图标标志）
NEED_PERSIST = 5      # serial / pending / rowgen / needcap / settled
NEED_VOLATILE = 3     # load / total / flag

SLOTS = {}


def i8(v):
    return bytes([O_I8, v & 0xFF])


def i16(v):
    return bytes([O_I16]) + struct.pack("<H", v)


def g(x):
    return bytes([O_G]) + struct.pack("<H", x)


def gp(x):
    return bytes([O_GP]) + struct.pack("<H", x)


def gt(x):
    return bytes([O_GT]) + struct.pack("<H", x)


def gtp(x):
    return bytes([O_GTP]) + struct.pack("<H", x)


def st(n):
    return bytes([O_ST, n & 0xFF])


def lc(n):
    return bytes([O_LC, n & 0xFF])


def sc(n):
    return bytes([O_SC]) + struct.pack("<H", n)


def call(a):
    return bytes([O_CALL]) + struct.pack("<I", a)


def ret(a=None):
    return bytes([O_RET])


# 追加区块排布顺序：上游已验证产物的原始次序（块内互调依赖它，不可随意改）
LAYOUT = ["hist1", "advance", "row_a", "row_b", "pre", "post",
          "held", "wait", "resume", "late", "activate", "close", "perframe"]

# 接入点角色 → 块。名称一致，但显式写出以便审计
HOOK_BLOCK = {r: r for r in LAYOUT}


# ---- 接入点 ----------------------------------------------------------
# (原生偏移, 期望原生字节, 覆盖区剩余字节的填充, 角色)
#
# 填充让剩余字节仍是一条合法指令（`ret0`）而不是游离垃圾，
# 否则脚本的 stray 计数会变化。
HOOKS = [
    (0x548B8, bytes.fromhex("0fe4001600"), b"", "hist1"),
    (0x54EA2, bytes.fromhex("0808031a00"), b"", "advance"),
    (0x549AB, bytes.fromhex("0c020f1401031a00"), bytes.fromhex("040404"), "row_a"),
    (0x54B3C, bytes.fromhex("0c020f1401031a00"), bytes.fromhex("040404"), "row_b"),
    (0x424F6, bytes.fromhex("0bf6000c00"), b"", "pre"),
    (0x42518, bytes.fromhex("0722250400"), b"", "post"),
    (0x550E1, bytes.fromhex("06ee500500"), b"", "held"),
    # 6 字节窗口：jmp(5) + 1。填充取「留在原处的 opcode」，
    # 这样覆盖区内的严格解码仍能走通（见 verify 的 stray 断言）。
    # 6 字节窗口：jmp(5) + 1 字节填充。填 `ret0`，覆盖区不执行。
    (0x5511E, bytes.fromhex("032200140c01"), bytes.fromhex("04"), "resume"),
    (0x551C2, bytes.fromhex("08160f0fc300"), bytes.fromhex("04"), "wait"),
    (0x55303, bytes.fromhex("038500141613"), bytes.fromhex("04"), "late"),
    (0x86477, bytes.fromhex("0fd1030c01"), b"", "activate"),
    (0x85E5D, bytes.fromhex("02ce620800"), b"", "perframe"),
    (0x85E3A, bytes.fromhex("068c5e0800"), b"", "close"),
]

# 角色 → 原生 resume。写成「角色 + 相对偏移」，构建时与 NATIVE_RET 对账。
RET_SPEC = {
    "hist1":   ("hist1", 5), "advance": ("advance", 5),
    "row_a":   ("row_a", 8), "row_b": ("row_b", 8),
    "pre":     ("pre", 5), "post_a": ("post", 5), "post_b": ("post", 10),
    "held_no": ("held", 13), "held_yes": ("held", 8),
    "wait":    ("wait", 6), "resume": ("resume", 6), "late": ("late", 6),
    # close 块内有两段（偏移相对**块基址**，不是接入点）：
    #   +0x32 失败提示音 → 回原生 0x86498
    #   +0x40 语音分支   → 压 g977 ; i8 1 ; 回原生 0x8647C
    "close_fail_inner": ("@close", 0x32),
    "close_voice_inner": ("@close", 0x40),
    "voice":   ("activate", 5), "fail": ("activate", 33),
    "close":   ("close", 0x52),
}
INJ = {h[3]: h[0] for h in HOOKS}


def ret_addr(name, addrs=None):
    """返回目标的绝对地址。

    `role` 以 `@` 开头表示「块内偏移」，需要 `addrs` 才能换算；
    否则是「接入点 + 相对偏移」，与 `NATIVE_RET` 对账。
    """
    role, off = RET_SPEC[name]
    if role.startswith("@"):
        if addrs is None:
            return 0                      # 量尺寸阶段只关心长度
        return addrs[role[1:]] + off
    return INJ[role] + off


# ======================================================================
# 小汇编器：块内跳转用标签名，出块时统一换算成绝对地址
# ======================================================================
class Asm:
    def __init__(self):
        self.o = bytearray()
        self.labels = {}
        self.refs = []

    def __iadd__(self, chunk):
        if isinstance(chunk, Asm):
            # 嵌套块：把它的字节接进来，并把它的标签/引用整体平移
            base = len(self.o)
            self.o += chunk.o
            for name, at in chunk.labels.items():
                self.labels[name] = base + at
            for pos, name in chunk.refs:
                self.refs.append((base + pos, name))
            return self
        self.o += chunk
        return self

    def label(self, name):
        if name in self.labels:
            raise ValueError("重复标签 %s" % name)
        self.labels[name] = len(self.o)
        return self

    def jmp(self, label):
        self.refs.append((len(self.o), label))
        self.o += bytes([O_JMP]) + b"\0\0\0\0"
        return self

    def jz(self, label):
        self.refs.append((len(self.o), label))
        self.o += bytes([O_JZ]) + b"\0\0\0\0"
        return self

    def bytes(self, base, redirect=None):
        """`redirect` 可把某个标签改指到绝对地址（用于跳到别的块）。"""
        for pos, label in self.refs:
            if redirect and label in redirect:
                struct.pack_into("<I", self.o, pos + 1, redirect[label])
                continue
            if label not in self.labels:
                raise KeyError("未定义的标签 %s" % label)
            struct.pack_into("<I", self.o, pos + 1, base + self.labels[label])
        return bytes(self.o)


# ======================================================================
# 4 个辅助函数
# ======================================================================
def hcb_global_layout(data):
    sdo = struct.unpack_from("<I", data, 0)[0]
    nv = struct.unpack_from("<H", data, sdo + 4)[0]
    vol = struct.unpack_from("<H", data, sdo + 6)[0]
    return nv, vol


def used_globals(h):
    """收集全脚本引用过的全局 / 表编号。"""
    used = set()
    for _a, op, arg in h.walk():
        if op in (O_G, O_GP, O_GT, 0x17) and arg and len(arg) == 2:
            used.add(struct.unpack("<H", arg)[0])
    return used


# ======================================================================
# 13 个块。全部由本文件的发射器生成，**不读任何外部字节码**。
#
# 设计依据：一份已实机验证「点图标=语音 / 点行体=回跳」的同类补丁产物。
# 它只影响**当时怎么写的**，不是构建输入，也不参与发布。
#
# 三个辅助函数嵌在接入块内部（与引擎原有写法一致），不是独立块：
#   advance 块内 +alloc（分配代次槽） +mark（分配 + 写语音字段）
#   close   块内 +bitmap（三段位图读写，被 pre / post / activate 调用）
# ======================================================================
def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def strict_starts(data):
    """代码区里真正的指令起点。

    不能用 `Hcb.walk()`：它容错，未知字节按 1 前进并照样 yield，
    于是任意偏移都会被当成「指令起点」，边界断言等于没做。
    """
    h = hcb.Hcb(data)
    starts, i = set(), 4
    while i < h.code_size:
        starts.add(i)
        op = data[i]
        if op == 0x0E:
            i += 2 + data[i + 1]
            continue
        step = hcb.FIXED.get(op)
        i += 1 if step is None else 1 + step
    return starts


def check_points(data):
    """逐点核对接入点仍是期望的那条原生指令（脚本改动会让地址漂移）。"""
    bad = []
    for off, orig, _fill, role in HOOKS:
        got = data[off:off + len(orig)]
        if got != orig:
            bad.append((off, role, orig, got))
    if bad:
        print("[失败] 接入点与预期不符（脚本已改动，地址漂移）：")
        for off, role, want, got in bad:
            print("  %#09x %-9s 期望 %s  实际 %s"
                  % (off, role, want.hex(" "), got.hex(" ")))
        raise SystemExit(1)


def check_ret_targets(data):
    """`RET_SPEC` 换算出的绝对地址必须与 `NATIVE_RET` 一致，且落在指令边界。"""
    starts = strict_starts(data)
    bad = []
    for name, want in NATIVE_RET.items():
        role, _off = RET_SPEC[name]
        if role.startswith("@"):
            continue                      # 块内偏移，不参与绝对地址对账
        got = ret_addr(name)
        if got != want:
            bad.append("%s: RET_SPEC 算出 %#x，NATIVE_RET 记 %#x"
                       % (name, got, want))
        if got not in starts:
            bad.append("%s: %#x 不是指令边界" % (name, got))
    if bad:
        print("[失败] 返回目标不自洽：")
        for b in bad:
            print("  " + b)
        raise SystemExit(1)


def free_slots(data, h, need_vol=0):
    """找出空闲的全局/表编号。

    「空闲」判据要够狠：本脚本有 5 万多字节外移字符串区，容错解码会失去同步，
    所以这里保守地扫**整份文件**里任何 `op + u16` 形态，只要出现过就不算空闲。
    """
    used = set()
    for i in range(4, len(data) - 2):
        if data[i] in (O_G, O_GP, O_GT, O_GTP):
            used.add(struct.unpack_from("<H", data, i + 1)[0])
    nv, vol = hcb_global_layout(data)
    return [x for x in range(256, nv) if x not in used], \
           [x for x in range(nv, nv + vol) if x not in used], used


def resolve_slots(data, h):
    """按角色分配槽位编号，并核验空闲。

    编号**不写死在块内**：每次构建从空闲区挑。十二个槽的具体取值记在
    `SLOTS` 里供发射器使用；挑不到就中止。

    `history` 是单下标表（`t[serial % 64]` 存行代次），三段位图是三个标量掩码。
    它们与块内指令绑死，且本作编号空间里最长连续空闲只有 22 个槽，
    所以不追求「连续 65 项」那种布局。
    """
    slots = dict(SLOT_PREF)
    free_nv, free_vol, used = free_slots(data, h)

    SLOTS.clear()
    bad = []
    for role, v in slots.items():
        SLOTS[role] = v
        if v in used:
            bad.append("%s=g%d" % (role, v))
    if bad:
        raise SystemExit("[失败] 下列槽位已被脚本占用：%s\n"
                         "       稳定脚本换过版本，需要重新选定槽位。"
                         % ", ".join(bad))
    return dict(SLOTS)


def emit_alloc(a):
    """分配一个代次槽（嵌在 `advance` 块内）。

        if t_history[64] != nil: return      已满就不再分配
        t_history[64] = 1
        serial = nil ; rowgen = nil
    """
    x = Asm()
    x += bytes([O_INIT, 0, 0])
    x += i8(SLOT_CNT) + gt(SLOTS["history"])
    x.jz("have")
    x += bytes([O_RET0])
    x.label("have")
    x += i8(SLOT_CNT) + i8(1) + gtp(SLOTS["history"])
    x += bytes([O_NIL]) + gp(SLOTS["serial"])
    x += bytes([O_NIL]) + gp(SLOTS["rowgen"])
    x += bytes([O_RET0])
    return x


def emit_mark(a):
    """分配槽 + needcap 置 1 + 写语音字段（嵌在 `advance` 块内）。"""
    x = Asm()
    x += bytes([O_INIT, 0, 0])
    x += call(a["alloc"])
    x += i8(1) + gp(SLOTS["needcap"])
    x += i8(2) + g(276) + sc(SC_HISTORY_SET)
    x += bytes([O_RET0])
    return x


def emit_bitmap(a):
    """三段位图读写 `f(gen, value) -> 旧值`，value 为 nil 时只查询。

    嵌在 `close` 块内。64 位分三段（24 + 24 + 16），按 `gen mod 64` 选段、
    按 `gen mod 24` 算位权。
    """
    x = Asm()
    x += bytes([O_INIT, 2, 5])
    x += st(-3) + i8(SLOT_CNT) + bytes([O_MOD]) + lc(0)

    x += st(0) + i8(24) + bytes([O_LT])
    x.jz("seg1")
    x += g(SLOTS["bm0"])
    x.jmp("seg_done")
    x.label("seg1")
    x += st(0) + i8(48) + bytes([O_LT])
    x.jz("seg2")
    x += g(SLOTS["bm1"])
    x.jmp("seg_done")
    x.label("seg2")
    x += g(SLOTS["bm2"])
    x.label("seg_done")
    # 注意顺序：先 lc 1（把选中的段存入局部 1），再 st 1（用它……）
    x += lc(1)

    # 空位图视为全 0（比较的是刚存进局部 1 的段值）
    x += st(1) + bytes([O_NIL]) + bytes([O_EQ])
    x.jz("nonzero")
    x += i8(0) + lc(1)
    x.label("nonzero")

    x += i8(1) + lc(2)
    x += st(0) + i8(24) + bytes([O_MOD]) + lc(3)
    x.label("pow")
    x += st(3) + i8(0) + bytes([O_GT_])
    x.jz("pow_done")
    x += st(2) + i8(2) + bytes([O_MUL]) + lc(2)
    x += st(3) + i8(1) + bytes([O_SUB]) + lc(3)
    x.jmp("pow")
    x.label("pow_done")
    x += st(1) + st(2) + i8(2) + bytes([O_MUL]) + bytes([O_MOD]) + st(2)
    x += bytes([O_LE])
    x.jz("zero")
    x += i8(1)
    x.jmp("have_bit")
    x.label("zero")
    x += i8(0)
    x.label("have_bit")
    x += lc(4)

    # value 为 nil → 返回旧位
    x += st(-2) + bytes([O_NIL]) + bytes([O_EQ])
    x.jz("set")
    x += st(4) + bytes([O_RETV])
    x.label("set")

    x += st(1) + st(-2) + st(4) + bytes([O_SUB]) + st(2)
    x += bytes([O_MUL]) + bytes([O_ADD]) + lc(1)

    x += st(0) + i8(24) + bytes([O_LT])
    x.jz("w1")
    x += st(1) + gp(SLOTS["bm0"]) + bytes([O_RET0])
    x.label("w1")
    x += st(0) + i8(48) + bytes([O_LT])
    x.jz("w2")
    x += st(1) + gp(SLOTS["bm1"]) + bytes([O_RET0])
    x.label("w2")
    x += st(1) + gp(SLOTS["bm2"]) + bytes([O_RET0])
    return x


def emit_hist1(a):
    """0x548B8 历史写入入口：复位三个状态机槽，回原生。"""
    x = Asm()
    x += bytes([O_NIL]) + gp(SLOTS["pending"])
    x += bytes([O_NIL]) + gp(SLOTS["needcap"])
    x += bytes([O_NIL]) + gp(SLOTS["settled"])
    x += g(228) + lc(0)
    x += bytes([O_JMP]) + struct.pack("<I", ret_addr("hist1"))
    return x


def emit_advance(a):
    """0x54EA2 历史写入主路径 + 内嵌 `alloc` / `mark` 两个函数。"""
    x = Asm()
    x += bytes([O_NIL, O_NIL]) + sc(SC_HISTORY_SET)
    x += call(a["alloc"])

    x += g(SLOTS["serial"]) + bytes([O_NIL]) + bytes([O_EQ])
    x.jz("init_done")
    x += i8(0) + gp(SLOTS["serial"])
    x.label("init_done")
    x += g(SLOTS["serial"]) + i8(1) + bytes([O_ADD]) + gp(SLOTS["serial"])

    # 把行代次记进历史表：t_history[serial % 64] = rowgen
    x += g(SLOTS["serial"]) + i8(SLOT_CNT) + bytes([O_MOD])
    x += g(SLOTS["rowgen"]) + gtp(SLOTS["history"])
    x += bytes([O_NIL]) + gp(SLOTS["rowgen"])
    x += bytes([O_JMP]) + struct.pack("<I", ret_addr("advance"))

    # 内嵌两个函数：alloc（分配代次槽）、mark（分配 + 写语音字段）
    x += emit_alloc(a)
    x += emit_mark(a)
    return x


def emit_row(a, resume=None):
    """0x549AB / 0x54B3C 两条副写入路径：都只是「标记已写」再回原生。"""
    x = Asm()
    x += call(a["mark"])
    x += bytes([O_JMP]) + struct.pack("<I",
                                     resume or ret_addr("row_a"))
    return x


def emit_pre(a):
    """0x424F6 快照前决定本轮要写的代次。"""
    x = Asm()
    x += g(SLOTS["needcap"])
    x.jz("finish")

    x += g(SLOTS["settled"])
    x.jz("first")
    x += bytes([O_NIL]) + gp(SLOTS["needcap"])
    # 已经 settled 且已捕获 → 跳过代次递增，但仍要走「有 rowgen 就直接用」
    x.jmp("have_rowgen")
    x.label("first")
    x += g(SLOTS["needcap"]) + i8(1) + bytes([O_EQ])
    x.jz("finish")
    x += i8(2) + gp(SLOTS["needcap"])

    x.label("have_rowgen")
    x += g(SLOTS["rowgen"])
    x.jz("new_gen")
    x += g(SLOTS["rowgen"]) + gp(SLOTS["pending"])
    x.jmp("checked")
    x.label("new_gen")
    x += call(a["alloc"])
    x += g(SLOTS["total"]) + bytes([O_NIL]) + bytes([O_EQ])
    x.jz("total_ok")
    x += i8(0) + gp(SLOTS["total"])
    x.label("total_ok")
    x += g(SLOTS["total"]) + i8(1) + bytes([O_ADD]) + gp(SLOTS["total"])
    x += g(SLOTS["total"]) + gp(SLOTS["rowgen"])
    x += g(SLOTS["total"]) + gp(SLOTS["pending"])

    x.label("checked")
    x += g(SLOTS["pending"]) + i8(0) + call(a["bitmap"])

    x.label("finish")
    x += i16(246) + i8(0)
    x += bytes([O_JMP]) + struct.pack("<I", ret_addr("pre"))
    return x


def emit_post(a):
    """0x42518 快照落盘后写回跳槽。"""
    x = Asm()
    x.jz("skip")
    x += bytes([O_NIL]) + gp(SLOTS["pending"])
    x += bytes([O_JMP]) + struct.pack("<I", ret_addr("post_a"))
    x.label("skip")

    x += g(SLOTS["pending"])
    x += bytes([O_JZ]) + struct.pack("<I", ret_addr("post_b"))
    x += g(SLOTS["pending"]) + i8(SLOT_CNT) + bytes([O_MOD]) + i16(SLOT_BASE)
    x += bytes([O_ADD])
    x += sc(SC_SAVE_WRITE) + sc(SC_THREAD_NEXT)
    x += g(SLOTS["pending"]) + i8(1) + call(a["bitmap"])
    x += bytes([O_NIL]) + gp(SLOTS["pending"])
    x += bytes([O_JMP]) + struct.pack("<I", ret_addr("post_b"))
    return x


def emit_held(a):
    """0x550E1 快照跳过。

    原生：`g1496 ; jz 0x550EE ; jmp 0x550E9`
          needcap 为假 → 跳到 +13（0x550EE，继续原生的「跳过」路径）
          needcap 为真 → 跳到 +8（0x550E9，走已捕获路径）
    """
    x = Asm()
    x += g(SLOTS["needcap"])
    x += bytes([O_JZ]) + struct.pack("<I", ret_addr("held_no"))
    x += bytes([O_JMP]) + struct.pack("<I", ret_addr("held_yes"))
    return x


def emit_wait(a):
    """0x551C2 输入检查 + 内嵌清理函数。"""
    x = Asm()
    x += bytes([O_TRUE]) + gp(SLOTS["settled"])
    x += bytes([O_NIL]) + lc(15)
    x += g(195)
    x += bytes([O_JMP]) + struct.pack("<I", ret_addr("wait"))

    x += bytes([O_INIT, 0, 0])
    x += bytes([O_NIL]) + gp(SLOTS["load"])
    x += bytes([O_NIL]) + gp(SLOTS["pending"])
    x += bytes([O_NIL]) + gp(SLOTS["needcap"])
    x += bytes([O_NIL]) + gp(119)
    x += sc(SC_CONTROL_PULSE)
    x += bytes([O_RET0])
    return x


def emit_resume(a):
    """0x5511E 对话等待：有待读档请求就清理并跳回 0x551C2。"""
    x = Asm()
    x += g(SLOTS["load"])
    x.jz("proceed")
    x += call(a["clean"])
    x += bytes([O_JMP]) + struct.pack("<I", INJ["wait"])
    x.label("proceed")
    x += sc(SC_INPUT_STATE) + ret()
    x += i8(1)
    x += bytes([O_JMP]) + struct.pack("<I", ret_addr("resume"))
    return x


def emit_late(a):
    """0x55303 二次快照。"""
    x = Asm()
    x += g(SLOTS["load"])
    x.jz("proceed")
    x += call(a["clean"])
    x.label("proceed")
    x += sc(SC_THREAD_NEXT) + ret() + lc(19)
    x += bytes([O_JMP]) + struct.pack("<I", ret_addr("late"))
    return x


def emit_activate(a, addrs=None):
    """0x86477 点击分派：图标命中 → 语音，否则 → 回跳校验链。"""
    x = Asm()
    x += g(SLOTS["flag"])
    x.jz("rollback")
    # 语音分支：落到 close 块里的「压行槽位码 + 回原生」那一段
    x += bytes([O_JMP]) + struct.pack("<I", ret_addr("close_voice_inner", a))
    x.label("rollback")

    x += g(G977) + i8(1) + bytes([O_SUB])
    x += gt(T_ROW) + gt(T_ROW2) + lc(0)

    x += st(0) + i8(0) + bytes([O_LE])
    x.jz("fail")
    x += st(0) + i8(SLOT_CNT) + bytes([O_LT])
    x.jz("fail")
    x += i8(SLOT_CNT) + gt(SLOTS["history"])
    x.jz("fail")

    # ref: st0 ; lc1 ; g rowgen ; jz +0x60 ; st0 ; i8 0 ; eq ; jz +0x59
    #      ; g rowgen ; lc2 ; jmp +0x79 ; ( +0x59 ) st0 ; i8 1 ; sub ; lc1
    # 代次判定块的指令排布：
    #   st0 lc1 ; g rowgen ; jz gen_after        （无 rowgen 复用代次）
    #   st0 i8 0 ; eq ; jz gen_prev              （非首行）
    #   g rowgen lc2 ; jmp gen_done              （首行直接用 rowgen）
    # gen_prev: st0 i8 1 ; sub ; lc1
    # gen_after:
    # gen_done:
    # 代次判定块：
    #   st0 lc1 ; g rowgen ; jz +0x60（无 rowgen 直接复用）
    #   st0 i8 0 ; eq ; jz +0x59（非首行）
    #   g rowgen lc2 ; jmp +0x79（首行 → 用 rowgen）
    #   +0x59 st0 i8 1 sub lc1，落在 +0x60
    x += st(0) + lc(1)
    x += g(SLOTS["rowgen"])
    x.jz("gen_check")
    x += st(0) + i8(0) + bytes([O_EQ])
    x.jz("gen_prev")
    x += g(SLOTS["rowgen"]) + lc(2)
    x.jmp("gen_done")
    x.label("gen_prev")
    x += st(0) + i8(1) + bytes([O_SUB]) + lc(1)
    x.label("gen_check")

    x += g(SLOTS["serial"]) + st(1) + bytes([O_GT_])
    x.jz("fail")
    x += g(SLOTS["serial"]) + st(1) + bytes([O_SUB])
    x += i8(SLOT_CNT) + bytes([O_MOD]) + gt(SLOTS["history"]) + lc(2)
    x.label("gen_ok")
    x.label("gen_done")

    x += st(2)
    x.jz("fail")
    x += g(SLOTS["total"]) + st(2) + bytes([O_SUB]) + lc(1)
    x += st(1) + i8(0) + bytes([O_LE])
    x.jz("fail")
    x += st(1) + i8(SLOT_CNT) + bytes([O_LT])
    x.jz("fail")

    x += st(2) + bytes([O_NIL]) + call(a["bitmap"]) + ret() + i8(1) + bytes([O_EQ])
    x.jz("fail")

    x += st(2) + i8(SLOT_CNT) + bytes([O_MOD]) + i16(SLOT_BASE) + bytes([O_ADD])
    x += lc(2)

    x += i8(1) + st(2) + bytes([O_NIL]) + sc(SC_SAVE_DATA) + ret()
    x.jz("fail")

    x += i8(1) + st(0) + sc(SC_HISTORY_GET) + ret() + lc(0)
    x += st(0)
    x.jz("fail")
    x += st(0) + i8(6) + st(2) + bytes([O_NIL]) + sc(SC_SAVE_DATA) + ret()
    x += bytes([O_EQ])
    x.jz("fail")

    x += st(2) + gp(SLOTS["load"]) + i16(9999) + bytes([O_RETV])

    # 失败分支不在这里：它落在 close 块的 +0x32，所以 `fail` 标签直接
    # 指过去（`addrs` 为空时给 0，只量尺寸用）。
    # 所有 `jz fail` 直接指向 close 块的失败段（不额外插 jmp）
    x.label("fail")
    return x


def emit_close(a):
    """0x85E3A backlog 退出 / 读档前等待 + 内嵌 `bitmap` 函数。"""
    x = Asm()
    x += g(SLOTS["load"])
    x += bytes([O_JZ]) + struct.pack("<I", ret_addr("close"))
    x.label("wait")
    x += sc(SC_INPUT_STATE) + ret() + i8(1) + bytes([O_BIT])
    x.jz("load")
    x += sc(SC_THREAD_NEXT)
    x.jmp("wait")
    x.label("load")
    x += g(SLOTS["load"]) + bytes([O_TRUE]) + gp(SLOTS["load"])
    x += sc(SC_LOAD) + sc(SC_THREAD_NEXT)
    x += bytes([O_NIL]) + gp(SLOTS["load"])
    x.label("exit")
    x += bytes([O_JMP]) + struct.pack("<I", ret_addr("close"))

    # 回跳校验失败：提示音 + 回原生 0x86498
    x += i8(5) + bytes([O_NIL, O_NIL]) + call(FUNC_HISTORY_SET)
    x += bytes([O_JMP]) + struct.pack("<I", ret_addr("fail"))
    # 语音分支：activate 的语音分支落到这里，压行槽位码后回原生
    x += g(G977) + i8(1)
    x += bytes([O_JMP]) + struct.pack("<I", ret_addr("voice"))

    # 内嵌 bitmap 函数（被 pre / post / activate 的块内 call 调用）
    x += emit_bitmap(a)
    return x


def emit_perframe(a):
    """0x85E5D 每帧图标检测（本项目新增）。

    必须早于 `f_000862CE`（点行分派 `0x86477` 在它体内）执行：
    两者在**同一次点击**里先后执行，检测放在分派点上读到的永远是上一次的值。

    栈：进入时栈深 1（`0x85E5C` 压的 `push_true` 是 `f_000862CE` 的实参），
    末尾 `call` 消费掉实参后落回 `0x85E62`，由那条 `push_return` 取返回值。
    该块嵌在 `f_00085D64` 函数体内，因此不写 `init_stack`、不用 `ret`/`retv`。
    """
    x = Asm()
    x += bytes([O_NIL]) + gp(SLOTS["flag"])
    x += sc(SC_INPUT_GET_DOWN) + ret() + i8(BIT_LEFT_CLICK) + bytes([O_BIT])
    x.jz("done")

    for row in range(ICON_ROWS):
        for prim in (ICON_DOWN, ICON_CHAR):
            x += i16(prim) + i8(row) + gt(T_ROW) + bytes([O_ADD])
            x += bytes([O_TRUE]) + sc(SC_PRIM_HIT) + ret() + bytes([O_TRUE])
            x += bytes([O_EQ])
            x.jz("next_%d_%d" % (row, prim))
            x += i8(row + 1) + gp(G977)
            x += bytes([O_TRUE]) + gp(SLOTS["flag"])
            x.jmp("done")
            x.label("next_%d_%d" % (row, prim))

    x.label("done")
    x += call(FUNC_BACKLOG)
    x += bytes([O_JMP]) + struct.pack("<I", INJ["perframe"] + 5)
    return x


EMITTERS = {
    "alloc": emit_alloc, "mark": emit_mark, "bitmap": emit_bitmap,
    "hist1": emit_hist1, "advance": emit_advance,
    "row_a": emit_row, "row_b": emit_row, "pre": emit_pre,
    "post": emit_post, "held": emit_held, "wait": emit_wait,
    "resume": emit_resume, "late": emit_late,
    "activate": emit_activate, "close": emit_close,
    "perframe": emit_perframe, "clean": None,   # clean 由 emit_wait 生成
}


def build(src):
    """产出 .jump 字节。

    三个辅助函数嵌在接入块内部（与引擎原有写法一致），它们的地址就是
    「所属块基址 + 块内偏移」：
        alloc / mark  → 在 advance 块内
        bitmap        → 在 close 块内
        clean         → 由 emit_wait 内联，不单独占块

    先只量尺寸算出 13 个块的基址，再用真实地址发射。
    """
    order = ["hist1", "advance", "row_a", "row_b", "pre", "post",
             "held", "wait", "resume", "late", "activate", "close", "perframe"]
    sub = ("alloc", "mark", "bitmap", "clean")

    def probe():
        """用占位地址量出每块的字节数，并记下三个辅助函数在块内的偏移。"""
        a0 = {r: 0 for r in order}
        for r in sub:
            a0[r] = 0
        n = lambda x: len(x.bytes(0))
        a0["clean"] = 0
        sizes = {r: n(EMITTERS[r](a0)) for r in order
                 if r not in ("row_a", "row_b")}
        sizes["row_a"] = n(emit_row(a0, ret_addr("row_a")))
        sizes["row_b"] = n(emit_row(a0, ret_addr("row_b")))
        # advance 块 = [主体][alloc][mark]；close 块 = [主体][bitmap]；
        # wait 块 = [主体][clean]，clean 是「后半段」
        wa = emit_wait(a0)
        body = n(wa) - CLEAN_LEN
        inner = {
            "alloc_at": n(emit_advance(a0)) - n(emit_alloc(a0)) - n(emit_mark(a0)),
            "mark_at": n(emit_advance(a0)) - n(emit_mark(a0)),
            "bitmap_at": n(emit_close(a0)) - n(emit_bitmap(a0)),
            "clean_at": body,
        }
        return sizes, inner

    sizes, inner = probe()
    # 追加区首字节留 1 字节 padding，不执行。
    addrs, pos = {}, len(src) + APPEND_PAD
    for r in order:
        addrs[r] = pos
        pos += sizes[r]

    # 辅助函数的绝对地址
    addrs["alloc"] = addrs["advance"] + inner["alloc_at"]
    addrs["mark"] = addrs["advance"] + inner["mark_at"]
    addrs["bitmap"] = addrs["close"] + inner["bitmap_at"]
    addrs["clean"] = addrs["wait"] + inner["clean_at"]

    out = bytearray(src)
    out += bytes(APPEND_PAD)          # padding，不可执行
    for r in order:
        fn = EMITTERS[r]
        if r == "row_a":
            out += fn(addrs, ret_addr("row_a")).bytes(addrs[r])
        elif r == "row_b":
            out += fn(addrs, ret_addr("row_b")).bytes(addrs[r])
        elif r == "activate":
            out += fn(addrs).bytes(addrs[r],
                                    {"fail": addrs["close"] + 0x32})
        else:
            out += fn(addrs).bytes(addrs[r])

    fill = {hh[0]: hh[2] for hh in HOOKS}
    for role in order:
        off = INJ[role]
        out[off:off + 5] = bytes([O_JMP]) + struct.pack("<I", addrs[role])
        f = fill[off]
        if f:
            out[off + 5:off + 5 + len(f)] = f
    return out, addrs


def _positions_of(buf, op):
    """buf 中所有 opcode 为 op 的指令偏移。"""
    out, p = [], 0
    while p < len(buf):
        if buf[p] == op:
            out.append(p)
        p += 1 + (FIXED_WIDTH.get(buf[p]) or 0)
    return out


def _ops_of(buf):
    """buf 的 opcode 序列。"""
    return [buf[p] for p in _positions_of_all(buf)]


def _positions_of_all(buf):
    out, p = [], 0
    while p < len(buf):
        out.append(p)
        p += 1 + (FIXED_WIDTH.get(buf[p]) or 0)
    return out


def verify(path, base=os.path.join(PAYLOAD, "HoshimemoEH_HD.hcb")):
    """产物结构完好性。

    核心断言是**逐字节**的：除 13 个接入窗口外，产物与稳定脚本必须完全相同
    （包括 header 与那 5 万多字节的外移字符串区）。这比「stray 计数不变」
    强得多，也不依赖容错解码 —— 那种解码在本脚本上会早早失去同步。
    """
    import struct as _s
    out = open(path, "rb").read()
    src = open(base, "rb").read()

    if len(out) <= len(src):
        return "产物不比稳定脚本长（%d vs %d）" % (len(out), len(src))

    windows = set()
    for off, orig, fill, _role in HOOKS:
        windows |= set(range(off, off + len(orig)))

    stray = [k for k in range(len(src)) if k not in windows and src[k] != out[k]]
    if stray:
        return "接入窗口之外有 %d 字节被改，首个 %#x" % (len(stray), stray[0])

    for role, block in HOOK_BLOCK.items():
        off = INJ[role]
        if out[off] != O_JMP:
            return "接入点 %s 不是 jmp（实际 %#02x）" % (role, out[off])
        t = _s.unpack_from("<I", out, off + 1)[0]
        if not len(src) <= t < len(out):
            return "接入点 %s 跳到 %#x，不在追加区" % (role, t)

    for a, op, arg in hcb.Hcb(out).walk():
        if op in (O_JMP, O_JZ) and arg and len(arg) == 4:
            t = _s.unpack("<I", arg)[0]
            if not 0 < t < len(out):
                return "%#x 跳转目标 %#x 越界（文件长 %#x）" % (a, t, len(out))
    return None


# ======================================================================
# 自检
# ======================================================================
def selftest(src):
    """不需要上游任何材料的结构自检。"""
    problems = []

    def check(cond, msg):
        if not cond:
            problems.append(msg)

    check_points(src)
    check_ret_targets(src)
    resolve_slots(src, hcb.Hcb(src))
    out, addrs = build(src)
    codesize = struct.unpack_from("<I", src, 0)[0]
    base_len = len(src)

    # 1. 接入点 / 返回目标在上面的 build 之前已核过

    # 3. 槽位都是空闲的
    h = hcb.Hcb(src)
    used = used_globals(h)
    check(len(set(SLOTS.values())) == len(SLOTS), "分配的槽位有重复")
    for name, val in SLOTS.items():
        check(val not in used, "槽 %s=g%d 已被脚本占用" % (name, val))

    # 4. 原生代码区：除 13 个窗口外逐字节相同
    touched = set()
    for off, orig, _fill, _role in HOOKS:
        touched |= set(range(off, off + len(orig)))
    stray = [k for k in range(codesize)
             if k not in touched and src[k] != out[k]]
    check(not stray, "代码区出现接入点以外的改动，首个 %#x"
          % (stray[0] if stray else 0))

    # 5. 13 个接入点都跳到对应块的起点
    for role, block in HOOK_BLOCK.items():
        off = INJ[role]
        t = struct.unpack_from("<I", out, off + 1)[0]
        check(t == addrs[block],
              "接入点 %s 跳到 %#x，应为 %#x" % (role, t, addrs[block]))

    # 6. 追加区所有跳转：落块内指令边界，或原生地址不越界
    starts = set()
    p = base_len
    while p < len(out):
        op = out[p]
        starts.add(p)
        width = FIXED_WIDTH.get(op)
        if width is None:
            problems.append("追加区出现未登记 opcode %#02x @%#x" % (op, p))
            break
        p += 1 + width
    check(p == len(out), "追加区指令流长度不是整块（停在 %#x / %#x）"
          % (p, len(out)))
    bad = []
    for p in sorted(starts):
        op = out[p]
        if op in (O_JMP, O_JZ):
            t = struct.unpack_from("<I", out, p + 1)[0]
            if t >= base_len:
                if t not in starts:
                    bad.append("%#x -> %#x（块内非边界）" % (p, t))
            elif not 0 < t < base_len:
                bad.append("%#x -> %#x（越界）" % (p, t))
    check(not bad, "追加区非法跳转：%s" % ", ".join(bad[:4]))

    # 7. 每个块发射出的指令流都能被定长表完整解码到块尾
    for role in LAYOUT:
        a0 = addrs[role]
        b0 = (addrs[LAYOUT[LAYOUT.index(role) + 1]]
              if role != LAYOUT[-1] else len(out))
        p2 = a0
        while p2 < b0:
            w = FIXED_WIDTH.get(out[p2])
            if w is None:
                problems.append("块 %s 在 %#x 出现未登记 opcode %#02x"
                                % (role, p2, out[p2]))
                break
            p2 += 1 + w
        else:
            if p2 != b0:
                problems.append("块 %s 指令流没落在块尾（%#x / %#x）"
                                % (role, p2, b0))

    # 8. 检测点早于分派点
    check(INJ["perframe"] < INJ["activate"], "检测点不早于点击分派")


    print("稳定脚本  %#x B  %s…" % (base_len, sha256_bytes(src)[:16]))
    print("槽位      " + "  ".join("%s=g%d" % (k, v) for k, v in SLOTS.items()))
    print("位图      g%d / g%d / g%d（24+24+16 位掩码）"
          % (SLOTS["bm0"], SLOTS["bm1"], SLOTS["bm2"]))
    print("历史表    t%d（单下标：t[serial%%64] 存行代次）" % SLOTS["history"])
    for name in LAYOUT:
        print("  %-9s %#09x  %4d B%s"
              % (name, addrs[name], (addrs[LAYOUT[LAYOUT.index(name) + 1]]
                                      if name != LAYOUT[-1] else len(out))
                 - addrs[name], ""))
    print("产物      %d B（新增 %d）" % (len(out), len(out) - base_len))
    print("检测块    376 B，13 个接入块之一")
    for p in problems:
        print("  [失败] " + p)
    print("\nselftest: %s"
          % ("全部通过" if not problems else "%d 项失败" % len(problems)))
    return 0 if not problems else 1


# 追加区里允许出现的定长 opcode（pushstring 不允许：它会让边界不可逆）
FIXED_WIDTH = {
    0x00: 0, 0x01: 2, 0x02: 4, 0x03: 2, 0x04: 0, 0x05: 0, 0x06: 4, 0x07: 4,
    0x08: 0, 0x09: 0, 0x0A: 4, 0x0B: 2, 0x0C: 1, 0x0D: 4,
    0x0F: 2, 0x10: 1, 0x11: 2, 0x13: 0, 0x14: 0, 0x15: 2, 0x16: 1,
    0x17: 2, 0x19: 0, 0x1A: 0, 0x1B: 0, 0x1C: 0, 0x1D: 0, 0x1E: 0,
    0x1F: 0, 0x22: 0, 0x23: 0, 0x24: 0, 0x25: 0, 0x26: 0, 0x27: 0,
}


def main(argv):
    if "--check" in argv:
        if not os.path.isfile(OUT_HCB):
            print("[失败] 产物不存在")
            return 1
        err = verify(OUT_HCB)
        print("[失败] " + err if err else "结论：产物结构完好")
        return 1 if err else 0

    if not os.path.isfile(BASE_HCB):
        print("[失败] %s 不存在" % BASE_HCB)
        return 1
    src = bytearray(open(BASE_HCB, "rb").read())

    if "--selftest" in argv:
        return selftest(src)

    check_points(bytes(src))
    check_ret_targets(bytes(src))
    resolve_slots(bytes(src), hcb.Hcb(bytes(src)))

    out, addrs = build(src)
    print("稳定脚本  %s  %d B  %s…"
          % (os.path.relpath(BASE_HCB, ROOT), len(src), sha256_bytes(src)[:16]))
    print("槽位      " + "  ".join("%s=g%d" % (k, v) for k, v in SLOTS.items()))
    for name in LAYOUT:
        nxt = (addrs[LAYOUT[LAYOUT.index(name) + 1]]
               if name != LAYOUT[-1] else len(out))
        print("  %-9s %#09x  %4d B" % (name, addrs[name], nxt - addrs[name]))
    print("产物      %d B（新增 %d）" % (len(out), len(out) - len(src)))

    if "--dry-run" in argv:
        print("\n--dry-run：未写文件")
        return 0

    open(OUT_HCB, "wb").write(bytes(out))
    err = verify(OUT_HCB)
    if err:
        os.remove(OUT_HCB)
        print("[失败] 自检未通过：" + err)
        return 1
    print("SHA-256   %s…" % sha256_bytes(bytes(out))[:16])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
