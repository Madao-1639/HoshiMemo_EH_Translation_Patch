"""Byte patches applied to `HoshimemoEH_HD.exe`.

三处全部**必需**。缺任何一处都会让中文显示失败：

  * `CreateFontA` 的 charset 决定引擎按哪套前导字节规则切分文本。
    保持 SHIFTJIS 时，GBK 汉字首字节里落在 0xA1-0xDF 的部分被当成
    单字节半角片假名，正文变成 `クス。ヤリス。ラ・ノケ` 这样的乱码。
  * `EnumFontFamiliesExA` 的 charset 决定字体候选集（SJIS 38 族 / GB2312 61 族）。
  * 枚举回调里按 `elfScript == "日本語"` 的过滤在非日文系统上恒不成立，
    不放行则字体名表为空、选择器没有条目。

脚本侧不需要改 exe：中文脚本直接覆盖官方 `HoshimemoEH_HD.hcb`，
`FindFirstFileA("*.hcb")` 必然取到它。

全部等长替换，RVA 与文件偏移差 0xC00（由节表换算，不手算）。
推导与勘误见 doc/03 §3-§4 与 tmp/ERRATA_font_patches_are_required.md。
"""

# (id, rva, old, new, required, note)
PATCHES = [
    (
        'createfont_charset',
        0x2D22E,
        b'\x80',
        b'\x86',
        True,
        'CreateFontA 的 lfCharSet: SHIFTJIS -> GB2312。决定文本按 GBK 前导字节切分；'
        '不改则 0xA1-0xDF 区间的汉字首字节被当成单字节半角片假名，正文乱码',
    ),
    (
        'enumfont_charset',
        0x44364,
        b'\x80',
        b'\x86',
        True,
        'EnumFontFamiliesExA 的 lfCharSet: SHIFTJIS -> GB2312（候选集 38 -> 61 族）',
    ),
    (
        'enumfilter_accept_all',
        0x43B68,
        b'\x85\xc0',          # test eax, eax
        b'\x33\xc0',          # xor  eax, eax  -> jne 永不跳
        True,
        '字体枚举回调的 elfScript 过滤：恒放行。原版比较 CP932「日本語」，'
        '中文系统 GDI 报 GBK「日语」，逐字节不等 -> 过滤恒失败、名表为空。'
        '比改比较串省 17 字节，且不依赖宿主报什么字符串',
    ),
]

# 补丁的必要性说明，供文档与 METADATA 引用。
WHY_REQUIRED = (
    '三处都在 exe 上，缺一不可：charset 决定文本切分规则与字体候选集，'
    '过滤回调决定字体名表是否有条目。脚本侧不需要改 exe。'
)

def required():
    return [p for p in PATCHES if p[4]]


def optional():
    return [p for p in PATCHES if not p[4]]


def total_bytes(only_required=False):
    return sum(len(p[3]) for p in (required() if only_required else PATCHES))


def by_id(pid):
    for p in PATCHES:
        if p[0] == pid:
            return p
    raise KeyError(pid)
