# 星空的记忆 -Eternal Heart- 简体中文补丁 · 工程约定

## 项目目的

让 Steam 版《Hoshizora no Memoria -Eternal Heart- HD》（appid 2138000）显示简体中文：
**正文中文可读、UI 中文化、配置菜单可选字体**，并且**不重发官方已提供的大体积素材**。

本作是本篇《Wish upon a Shooting Star》的 FD，同一套 FVP 引擎，但形态与本篇补丁不同：

- **只有一个 exe**：Steam 启动项 `default` 直接指向 `HoshimemoEH_HD.exe`，没有「触发器 → 引擎」两级进程，也没有第二个入口文件可用。
- **官方 depot 只有英文**：不存在「简中 depot 灌 SD 素材」那种混合态。官方发的是原生 HD。
- **素材有三种体积来源**：官方 depot（5.81 GB，免费）、R18 官方补丁（≈2.3 GB，免费下载）、现有第三方汉化包 `<第三方汉化包>`（≈4.2 GB）。

交付形态见 `doc/05-patch-design.md`。核心在改写后的 `HoshimemoEH_HD.exe` 中内嵌可选插件宿主（`.h0st` 节，原生 32 位 stub，不携带 DLL）；文本回跳等扩展功能由 `plugin/*.plugin.dll` 插件提供，脚本层实验回跳已撤回。

**不在范围**：剧情译文质量（沿用现有汉化译文）、CG/立绘重绘、非简中语种。

## 本工作区已知事实（全部实测）

### 1. 引擎

| 项 | 结论 |
|---|---|
| 架构 | i386 / PE32，`ImageBase 0x400000`，4 节 `.text`/`.rdata`/`.data`/`.rsrc` |
| 文件偏移 ↔ RVA | 与官方 exe 一致：`.text` 0x400/0x1000、`.rdata` 0x5ba00/0x5d000 ⇒ **`rva = file + 0xC00`**（仅限 .text/.rdata） |
| 目录扫描 | `FindFirstFileA("*.hcb")` 取**字典序第一个**，无 `FindNextFileA`；模式串在 `.rdata` RVA `0x5DBB4`（文件 `0x5C5B4`，`"*.hcb\0\0\0"`，8 字节可用） |
| 字体枚举 | `EnumFontFamiliesExA` `lfCharSet` 在 RVA `0x44364`（文件 `0x43764`，`push 0x80`）；回调比较串在 RVA `0x43B39`（文件 `0x42F39`，`mov ecx, 0x45E560` → `日本語`） |
| 字体渲染 | `CreateFontA` charset 在 RVA `0x2D22E`（文件 `0x2C62E`，`push 0x80`） |
| 代码页 | **FD 已把 `getSystemCP` 的 `-3` 分支换成 `call [GetACP]`**（RVA `0x4D0DE`，`ff 15 88 d1 45 00`）。本篇是硬编码 `mov eax,0x3a4`。⇒ **不需要改代码页常量** |
| 文件名代码页 | RVA `0x5C54C` 仍是 `push 0x3a4`（932）。脚本资源名是 SJIS 字节，**必须保持 932** |
| `.rdata` 空区 | RVA `0x7E568`（文件 `0x7CF68`）有 152 字节全零，无引用，可放新串 |
| 插件宿主 | PE 入口点改到新增 `.h0st` 节 `host_boot_entry`，完成后跳回原入口 RVA `0x491E6`；RVA `0x3F795` 的 `call rel32` 指向 `.h0st!render_hook`，首次进入先恢复原 4 字节（原目标 RVA `0x38D20`）再调用插件 `PostInit`；无插件时恢复原调用点、不写日志 |

### 2. 脚本 `.hcb`

| 项 | 结论 |
|---|---|
| 格式 | 与 `doc/02-hcb-format.md` 完全一致（u32 code_size + code + header） |
| sysimport | FD 的英文脚本、`resall` 全年龄脚本、现有中文脚本**都是 148 项且逐项相同** ⇒ 三者可直接互换 |
| 标题 | header 里的 `title` 就是窗口标题，中文脚本已改成中文 |
| 编码 | 中文脚本正文是 GBK；资源名仍是 SJIS 字节。`.hcb` 不自描述编码，由引擎的 ACP 决定 |

### 3. 素材的真实来源（**关键**）

官方 depot 清单（`appmanifest` → `depotcache/2138001_*.manifest`）是判定「什么被改过」的唯一依据。
manifest 里 `field 5` 才是 Steam 校验用的文件 SHA-1（`field 4` 是分块清单哈希，别拿它比对）。

| 类别 | 实测 |
|---|---|
| 官方 depot | `HoshimemoEH_HD.exe` 626176 B、`HoshimemoEH_HD.hcb` 2442424 B、`graph/` 876 项、`graph_bs/` 503 项、`graph_bg.bin` 1.86 GB、`graph_vis.bin` **745 MB**、`graph_vis1.bin` 407 MB、`graph_vis2.bin` 96 MB、`voice.bin` 320 MB、`bgm*.bin`、`se*.bin`、`movie/01.wmv` |
| R18 官方补丁 `<R18 补丁>` | Inno Setup 包装：`hoshieh.exe` + 3 个 `idska32` 卷。安装后落 `res18/` 并把 `HoshimemoEH_HD.hcb`、`graph_vis.bin`、`graph_vis1.bin`、`voice.bin`、`graph/a_*` 换成 R18 版，原版备份到 `resall/` |
| 第三方汉化包 `<第三方汉化包>` | `graph_bs/` **502 项与官方 depot 逐字节相同**（542.9 MB，零增益）；`graph/` 里 **167 项**是官方 depot 没有的额外素材，**3 项**与已装 R18 版不同；`graph_vis.bin` 1832 MB（R18 的有 319 条目，第三方汉化包 313 条） |

⇒ **`<第三方汉化包>` 的绝大部分体积是官方素材的副本。真正的增量只有脚本 + 约 170 个 `graph/` 素材（25.4 MB）。**

### 4. 本机环境

| 项 | 结论 |
|---|---|
| ACP | 936（GBK）。中文脚本的正文与资源名因此都能被正确解释（`lstrcmp*` 走 ACP） |
| 字体候选 | `lfCharSet=0x80` → 38 族 / script `日本語`；`lfCharSet=0x86` → 61 族 / script `CHINESE_GB2312`（与系统 locale 无关，已用 `SetThreadLocale` 三种取值验证） |
| 存档 | `<文档>/FAVORITE/Hoshizora no Memoria Eternal Heart HD/save/`（`SHGetFolderPathA(CSIDL_PERSONAL)`） |

## 工程约定

### 1. 文档同步

| 改动 | 必须更新 |
|---|---|
| depot / 启动项 / 文件级差异 | `doc/01-baseline.md` |
| `.hcb` 容器格式 | `doc/02-hcb-format.md` |
| 引擎行为（脚本选择、编码、字体、资源查找） | `doc/03-engine-mechanics.md` |
| 踩坑与返工 | `doc/04-lessons-learned.md` |
| 补丁形态、字节改动表、验收 | `doc/05-patch-design.md` |
| 插件宿主形态、接口与时序 | `doc/06-plugin-host.md` |

**文档写法**：只写**当前成立的最新结论**与可复跑步骤；不写过程叙述，不保留废弃方案。
过程证据放 `tmp/`（不提交），唯一例外是 `doc/04-lessons-learned.md`。
**不保留截图证据**：客观断言用可复跑命令（`GetClientRect`、`GetWindowTextW`、哈希比对、hzc1 头部字段），不用人眼判读的图片。

### 2. 目录与脚本组织

```
include/     插件宿主公开头文件 hoshi_plugin.h
examples/    插件示例（只放源码与构建命令，不放二进制）
tool/        长期复用的库（hcb 读写、hzc1 图像容器、PE、反汇编、路径、depot manifest）
             以及 plugin_host.c / plugin_host.h / plugin_host.ld / plugin_host.py（宿主 stub 与构建器）
script/      项目流程脚本（抓取来源 / 构建 / 安装 / 校验）
payload/     补丁构建输出（由脚本从 resource/ + backup/ 重建，不进版本控制）
resource/    baseline/ 入库（depot 清单、素材规则）；source/ 与 assets/ 是本机副本
backup/      official/ 游戏原生原件；asset_restore/ 被本补丁覆盖的原生文件（不进版本控制）
doc/         自包含技术文档
tmp/         一次性脚本、实验产物（不进版本控制）
VERSION      分发版本号，唯一来源
```

**两层来源分离**，构建只读本项目内的副本，不读游戏安装目录之外的任何东西：

| 层 | 内容 | 入库 | 重建方式 |
|---|---|---|---|
| `resource/baseline/` | depot 清单、素材取舍规则、R18 作用域清单 | 是 | 部分由 `fetch_sources.py` 首次生成 |
| `resource/source/`、`resource/assets/` | 第三方来源（脚本与素材）| 否 | `python script/fetch_sources.py` |
| `backup/official/`、`backup/asset_restore/` | 游戏原生原件 | 否 | 同上 |

- 路径统一走 `tool/paths.py`，不硬编码盘符。解析顺序：环境变量 → 工程根 `paths.local.json` → 报错；该文件只供 `fetch_sources.py` 定位外部来源
- Python 用 `python`（禁止 `python3`），不写 shebang
- 一次性/探测脚本用后移入 `tmp/`

### 3. 校验和来源

**不在脚本或文档里硬编码哈希。** `payload/METADATA.json` 由构建脚本生成，记录：目标 exe 期望哈希、每处补丁的 RVA/文件偏移/原值/新值、payload 内每个文件的大小与 SHA-256。安装与校验脚本一律从它读取。

depot 基线（官方文件应有的 SHA-1）来自 `resource/baseline/depot_2138001.json`，由 `tool/depot_manifest.py` 从本机 Steam `depotcache` 生成，可复跑。

### 4. 本机配置不入库

受控文件里凡涉及本机取值一律用占位符：`<游戏目录>` / `<R18 补丁>` / `<第三方汉化包>` / `<环境名>`。
实际取值只记在**不入库**的 `AGENTS.local.md` 与 `paths.local.json`（`*.local.*` 已 gitignore）。
项目外的参考资产只读引用，不纳入版本控制，也不复制进来。

### 5. 实验安全规则

1. 动手前确认要改的文件在 depot 基线里有记录（`resource/baseline/depot_2138001.json`）
2. **每次实验都从 depot 原件重新拷贝再改**，不在上次产物上叠加
3. 覆盖被占用文件前先 `taskkill` 对应进程（引擎有单实例锁，残留进程会让新进程秒退）
4. 实验后立即还原，并逐个比对 SHA-1
5. 临时投放的文件必须显式删除并复查目录
6. 素材覆盖必须与备份同源：装机脚本在覆盖前自动留底到 `backup/asset_restore/`，**不要手工 `cp` 覆盖松散素材**

### 6. 改字节的规则

- 改立即数前先打印目标位置前后 16 字节，确认指令边界
- `push imm32` / `mov reg, imm32` 的立即数在**操作码后一字节**
- 改动只用**等长替换**（`jmp`/`call` 参数是绝对文件偏移，长度变化无法安全重定位）
- 反汇编确认是指令还是数据，再决定能否改/清
- 往节尾空白区写数据必须同时确认该区无引用、且已落在 `VirtualSize` 内

## 技术栈

- **语言**：Python（构建/校验）+ C（32 位 freestanding 插件宿主 stub；工具链见 `paths.local.json` 的 `i686_gcc`）
- **编码**：Shift-JIS（脚本内资源名）、GBK（中文脚本正文）、UTF-8（文档）
- **脚本容器**：`.hcb`，格式见 `doc/02-hcb-format.md`
- **图像容器**：`hzc1`，头部字段与解压口径见 `tool/hzc1.py` 的 docstring（改格式先改它，文档只引用不复述）
