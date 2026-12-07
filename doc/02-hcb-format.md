# 02 · `.hcb` 脚本容器格式

> 结论已用官方英文脚本、R18 英文脚本、现有中文脚本三份文件验证。
> 复跑：`python tool/hcb.py <文件>`

## 1. 整体布局

```
偏移 0                    : u32 code_size          // code 区结束位置，也是 header 起点
偏移 4 .. code_size       : code 区（指令流）
偏移 code_size ..         : header
[ header_end .. EOF ]     : 可选追加代码区
```

header 结构：

| 字段 | 类型 | 说明 |
|---|---|---|
| `entry_offset` | u32 | 程序入口在 code 区内的偏移 |
| `unknown6` | 6 字节 | 每份脚本取值不同，**必须原样保留** |
| `title` | pascal 串（1 字节长度） | 工程标题，**就是窗口标题**（末尾常带 `\0`） |
| `import_count` | u16 | 系统导入函数个数 |
| `imports[]` | × import_count，每条 `u8 kind + u8 len + SJIS 名字` | 系统调用名表 |
| `terminator` | u16 = 0x0000 | 结束标记 |

实测：

| 文件 | code_size | entry | unknown6 | imports | header_end | 追加区 |
|---|---|---|---|---|---|---|
| 官方英文 `HoshimemoEH_HD.hcb` | `0x253CA3` | `0x41638` | `50062d070e01` | 148 | `0x2544B8` | 0 |
| R18 英文 `HoshimemoEH_HD.hcb` | `0x2C93C6` | `0x41638` | `50062d070e01` | 148 | `0x2C9BDB` | 0 |
| 现有汉化 | `0x1B4F2B` | `0x417CB` | `4d062d070e00` | 148 | `0x1B573A` | **52,284 B** |

三份的 `imports` 表**逐项完全相同**（148 项），所以可以互相替换。

## 2. 指令编码（34 个 opcode）

每条指令 = 1 字节 opcode + 定长/变长参数。`pushstring` 是唯一的变长：

| opcode | 名字 | 参数 |
|---|---|---|
| `0x00` / `0x04` / `0x05` | nop / ret / ret2 | 无 |
| `0x01` | initstack | i8 i8 |
| `0x02` | call | u32（目标文件偏移） |
| `0x03` | syscall | u16（imports 下标） |
| `0x06` / `0x07` | jmp / jmpcond | u32（目标文件偏移） |
| `0x08` / `0x09` | push_nil / push_true | 无 |
| `0x0A` / `0x0B` / `0x0C` | pushint32 / pushint16 / pushint8 | 4 / 2 / 1 |
| `0x0D` | pushfloat | f32 |
| **`0x0E`** | **pushstring** | **u8 长度 + 内容（变长）** |
| `0x0F` / `0x15` | pushglobal / popglobal | u16 |
| `0x10` / `0x16` | pushstack / copystack | i8 |
| `0x19..0x27` | neg/add/sub/mul/div/mod/test/logand/logor/eq/neq/gt/le/lt/ge | 无 |

`tool/hcb.py:FIXED` 是定长参数表（33 项）；`0x0E pushstring` 是唯一的变长指令，
不在表里，由 `Hcb.walk()` 单独处理。合计 34 个 opcode。

## 3. 扫描必须容忍未知字节

指令流里存在**不被执行的残留字节**（外移字符串后原地留下的旧内容、对齐填充）。
`tool/hcb.py:Hcb.walk()` 遇到未知 opcode 时前进 1 字节并继续，这是刻意的：

| 文件 | 可识别指令数 | 未识别字节 |
|---|---:|---:|
| 官方英文 | 594,264 | 4,894 |
| 现有汉化 | 511,933 | 37,435 |

中文脚本缺少的 82,331 条指令，差额主要来自追加区外移的字符串：
它的 `code_size` 只有 0x1B4F2B，而官方是 0x253CA3。
`Hcb.appended_strings()` 用于扫描追加区。

**不要**试图把「未识别字节 = 0」当作格式正确的判据。

## 4. 修改策略

**只做等长替换**。`jmp` / `jmpcond` / `call` 的参数都是**绝对文件偏移**，
任何长度变化都要重定位，而重定位无法区分「偏移」与「恰好等于该值的整数」。

```python
h = Hcb.from_file(src)
h.replace_equal_length(off, old_bytes, new_bytes)   # 断言长度与原文一致
h.to_file(dst)
```

等长替换天然保持 `code_size` / `entry` / 所有跳转不变，**不需要重算任何偏移**。

## 5. 文本编码

脚本内字符串是**裸字节流**，没有编码声明：

| 文件 | 正文编码 | 资源名编码 |
|---|---|---|
| 官方英文 | ASCII 为主，少量 CP932 | SJIS 字节 |
| R18 英文 | 同官方 | SJIS 字节 |
| 现有汉化 | **GBK** | **仍是 SJIS 字节**（字形被重新解释但字节不变） |

⇒ 编码由**引擎的 ACP** 决定（见 `doc/03` §3）。脚本本身不自描述。

中文脚本的一个细节：`graph_bs/CHR_明日歩` 这类资源名在第三方汉化包里显示为 `graph_bs/CHR_柧擔曕`，但**字节完全相同**——只是把同样的字节按 GBK 解读而已。
引擎写文件是 `MultiByteToWideChar(CP932)`（`doc/03` §5），读的也是同一批字节，
所以在 ACP=936 的机器上两边一致。
