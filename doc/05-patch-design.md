# 05 · 补丁设计与验收

> 实测依据见 `03-engine-mechanics.md`，踩坑见 `04-lessons-learned.md`。

## 1. 交付物

**一个目录，复制即安装。** `payload/` 的内部结构与游戏目录同构：

```
payload/
├── HoshimemoEH_HD.hcb      GBK 简体中文脚本（覆盖官方英文脚本）
├── HoshimemoEH_HD.exe      官方引擎 + 3 处字体改动（4 字节）+ 内置插件宿主
└── graph/…                 167 个中文化素材（24.5 MB）
```

| 项 | 数值 |
|---|---|
| 文件数 | 172 |
| 合计体积 | **约 28.0 MB**（对比第三方汉化包 4.2 GB）|
| exe 改动 | 3 处字体补丁 / 4 字节 + `.h0st` 插件宿主节 |
| 新增文件 | **0 个** |
| 覆盖官方文件 | 172 个，**全部**可由 Steam「验证文件完整性」还原 |
| 依赖外部 | R18 官方补丁（用户自装）；系统 ANSI 代码页 = 936 |

## 2. 为什么是这个形态

### 2.1 没有第二级进程 ⇒ 必须改 exe 的常量

本作 `appinfo.vdf` 只有一条启动项，直接指向 `HoshimemoEH_HD.exe`。
本篇那套「触发器接管 `Memoria.exe`、挂起启动引擎、只改内存」的做法在这里没有落脚点。

### 2.2 可选的四条路线

| 形态 | 改动面 | 便利性 | 结论 |
|---|---|---|---|
| 纯数据（脚本+素材）| 0 处 exe | 差：要靠覆盖官方 `HoshimemoEH_HD.hcb`，英文原版脚本随之丢失 | **不做** |
| 改 exe 常量 + 内嵌宿主 + 复制 | 3 处字体 / 4 字节 + `.h0st` 节 | **全选复制即可**，无需 DLL | **采用** |
| DLL 注入 | 需自带注入器 DLL + 劫持入口 | 差，杀软风险高 | 不做：官方导入表里没有被劫持的入口，且必须随包分发注入器 DLL |
| 安装器 | 同「改 exe 常量 + 内嵌宿主」| 多一个工具 | **不提供**：172 个文件全部是官方路径替换，复制即等价、Steam 可还原，没有需要安装器才能做的事 |

「安装器」被否掉的具体理由：一次安装所需的全部信息都能被复制动作本身表达。
唯一无法靠复制完成的是「记住官方原字节」，而那 172 个覆盖目标的原字节 Steam 自己就记着（`depot_manifest` 的 `field 5`），跑一次「验证完整性」即可还原。
多写一个安装器只会多一份与复制不等价的代码。

`script/patch_ctl.py` 因此只做复制做不到的三件事：`--plan`（列出会覆盖什么）、
`--backup`（把**非**官方原件留底，比如已装 R18 补丁改过的文件）、
`--verify`（用 depot 哈希核对，并检查脚本选择是否被别的 `*.hcb` 顶掉）。
日常安装就是复制。

### 2.3 脚本不用改 exe，字体必须改

两件事分开看：

**脚本**：中文脚本用**官方文件名** `HoshimemoEH_HD.hcb`，
`FindFirstFileA("*.hcb")` 必然取到它 ⇒ **exe 不需要改模式串**。

**字体**：必须改 exe 的 3 处，共 4 字节。`CreateFontA` 的 charset 决定引擎
按哪套前导字节规则切分文本。保持 `0x80`（SHIFTJIS）时，GBK 汉字首字节里落在 `0xA1`–`0xDF` 的部分（SJIS 的半角片假名区）会被当成单字节，正文变成 `クス。ヤリス。ラ・ノケ` 这种片假名乱码。机制与实测见 `doc/03` §3.2。

> 曾误判「ACP=936 时字体补丁可省」，实机验证后推翻。
> 勘误过程见 `tmp/ERRATA_font_patches_are_required.md`。

| 补丁 | 字节 | 不做会怎样 |
|---|---:|---|
| `CreateFontA` charset `0x80`→`0x86` | 1 | **正文乱码**（满屏片假名）|
| `EnumFontFamiliesExA` charset `0x80`→`0x86` | 1 | 候选集 38 族，且配合下一条才有效 |
| 枚举回调 `test eax,eax`→`xor eax,eax` | 2 | 字体名表为 0 条，选择器无条目 |

⇒ **exe 是必需的交付物**，不是可选优化。仅复制 `.hcb` + `graph/` 会得到乱码。

## 3. 字节补丁表

全部**等长替换**，不改指令长度，因此不需要修正重定位表。
RVA 由 `tool/pe.py` 从节表换算，不手算。

| # | RVA | 文件偏移 | 原值 → 新值 | 作用 |
|---|---|---|---|---|---|
| 1 | `0x2D22E` | `0x2C62E` | `80` → `86` | `CreateFontA` charset |
| 2 | `0x44364` | `0x43764` | `80` → `86` | `EnumFontFamiliesExA` lfCharSet |
| 3 | `0x43B68` | `0x42F68` | `85c0` → `33c0` | 字体枚举过滤恒放行 |

三处字体补丁全部必需；另有 PE 校验和字段随内容与新增节重算。

`0x5C54C`（文件名转换代码页 `push 0x3a4`）**刻意不改**：脚本资源名是 SJIS 字节，
改成 936 会拼出不存在的文件名。

补丁点与哈希不写死在任何脚本里：`tool/byte_patches.py` 只有「RVA + 原值 + 新值」，
期望的源文件哈希在 `payload/METADATA.json`，构建时逐点校验原值，不符即中止。

## 4. 素材层

### 4.1 判定规则：只带「官方没有的」

带进补丁包的素材必须同时满足：

1. 与官方 depot 原件**不同** → 否则用户本来就有，带上是纯浪费；
2. **不在 R18 补丁的作用域内** → 那些文件属于 R18 补丁。

判定用 Steam 自己的 manifest（`field 5` 是文件 SHA-1），不是文件大小。

逐类实测（第三方汉化包 882 个 `graph/` 文件）：

| 分类 | 数量 | 处理 |
|---|---:|---|
| 与官方 depot 逐字节相同 | 711 | 不带 |
| 与官方不同（**真正的中文化增量**）| 167 | **带** |
| 与 R18 补丁作用域冲突 | 4 | 不带（见 §4.2）|

第三方汉化包的 `graph_bs/`（502 个立绘，542.9 MB）与官方 depot **逐字节完全相同（502/502）**，
零增量，全部不带。它的 `graph_bg.bin` 也与官方完全相同（1,864,558,725 B）。

### 4.2 与 R18 补丁作用域重叠的文件

R18 补丁改写的文件清单在 `resource/baseline/r18_scope.json`（16 个 `graph/` 文件
+ `HoshimemoEH_HD.hcb` / `graph_vis.bin` / `voice.bin`）。本补丁默认不覆盖它们，
**但内嵌界面文字的三张图例外**，规则在 `asset_rules.json` 的 `language_overrides_r18`。

判据是**语言轴优先于 R18 作用域**：这三张图内嵌的字幕/按钮文字，
R18 版是英文或日文、汉化版是中文，中文补丁当然用中文那份。
它们不含 R18 专属剧情内容，覆盖不损失 R18 内容。

| 文件 | 官方 depot | 第三方汉化包 = 包内 | 处理 |
|---|---|---|---|
| `opt_parts` | `3dfe877a…` | `185d48b4…` | **带**（语言优先）|
| `a_mas_p1` | `ac5cbbe1…` | `330268bc…` | **带**（语言优先）|
| `a_top_p1` | `687afa88…` | `3969c3e7…` | **带**（语言优先）|
| `a_cg_cp1/2/3` | 有 | 与 R18 装好后字节相同 | 不带（纯重复，零增量）|

`opt_parts` 是其中影响最直接的一张：汉化版多出整行**「字体选择」按钮与上下箭头**，
R18 版该处为空。不覆盖它，设置面板的字体选择器就只有首项、无列表可展开。

`a_mem_p2` 不属于这一类：它在官方 depot 里不存在，只出现在 R18 补丁与第三方汉化包里，
属于 R18 作用域，不带。

构建时这三张靠 `never_override_r18 -= language_overrides_r18` 进包
（`script/build_payload.py:plan_assets`）；`payload/METADATA.json` 的
`assets.skipped_r18_conflicts` 应当只列出 `a_cg_cp1/2/3`，若多出别的说明规则没生效。

### 4.3 构建期 UI 与脚本修正

`script/build_payload.py` 在从本地第三方源件生成 `payload/` 时自动施加两处确定性修正（不改动 `resource/` 下的原始副本）：

- **`graph/opt_011`**：原图首行「效果音音量」漏画最后一个「量」字；构建时从同组 `graph/opt_012` 拷贝「量」字像素补齐（保持 `445×47` 及原 `hzc1/NVSG` 头结构）。
- **`HoshimemoEH_HD.hcb`**：设置页 P2「角色文本颜色设置」R / G / B 三个滑条（`0x0445FC` / `0x04463C` / `0x04467C`）将 HELP 图错写成 `opt_102`（角色语音音量设置）；构建时等长替换为 `opt_101`（`0x32`→`0x31`），语音音量处 `0x044721` 保持 `opt_102`。

## 5. 插件宿主（可选）

本作只有唯一入口 `HoshimemoEH_HD.exe`，没有本篇的触发器入口。宿主直接嵌入改写后的 EXE，核心交付仍不携带任何插件 DLL。

### 5.1 形态

- 新增 PE 节 `.h0st`（RWE，32 位位置无关 freestanding stub，无 CRT / DLL 依赖）
- PE 入口点改为 `.h0st!host_boot_entry`；引导完成后跳回原入口 RVA `0x491E6`
- 启动时通过原 EXE 已有 kernel32 IAT 解析 API，扫描 `<游戏目录>\plugin\*.plugin.dll`（不递归、按文件名大小写不敏感排序、按完整路径去重）
- 在独立加载线程执行各插件 `Init`；`scn_path` 用与引擎一致的 `FindFirstFile` 规则取实际第一个 `*.hcb`
- 构建时把 RVA `0x3F795` 的 `call rel32` 指向 `.h0st!render_hook`；首帧到达时先恢复原 4 字节位移（原目标 `0x38D20`），再在游戏主线程调用成功插件的 `PostInit`，随后调用原渲染函数
- 无插件时不创建 `hoshi_plugin.log`，引导阶段恢复原 `call` 位移并直接跳回原入口，游戏行为与无插件版本一致
- 不提供 `FreeLibrary` / `Shutdown`；插件与游戏同进程，只放信任来源

### 5.2 构建产物与元数据

- 宿主源码：`tool/plugin_host.c` + `tool/plugin_host.h` + `tool/plugin_host.ld`；构建器 `tool/plugin_host.py` 负责编译、链接、套用 HIGHLOW 重定位并追加节
- `script/build_payload.py` 先应用 3 处字体补丁，再嵌入宿主并重算 PE 校验和
- `payload/METADATA.json` 的 `host` 字段记录 `.h0st` 节位置/大小、入口 RVA、PostInit 调用点与目标、接口 ABI
- 旧实验脚本回跳 `script/build_jump.py`、`script/install_jump.py`、`payload/HoshimemoEH_HD.hcb.jump` 与包内 `可选功能-文本回跳/` 已撤回；`HoshimemoEH_HD.hcb` 保持稳定普通中文脚本
- 插件接口、线程约定、责任划分与示例见 `doc/06-plugin-host.md`

## 6. 验收

客观断言，不靠人眼：

```powershell
# 构建期与静态校验，rc=0 即全绿
python script/selftest.py

# 分项
python script/build_payload.py --check   # 产物哈希 + 由官方 exe 重建后逐字节比对
python script/verify_assets.py           # 170 个素材都是合法 hzc1
python script/patch_ctl.py --plan        # 列出将覆盖什么、是否可还原
python script/patch_ctl.py --verify      # 安装后校验

# 实机窗口/字体（需要游戏可启动）
python script/acceptance.py --sandbox <沙盒目录>
```

`selftest.py` 的断言：

| 组 | 断言 |
|---|---|
| 1 | payload 里 172 个文件的 SHA-256 与 `METADATA` 一致；由官方 exe 重建补丁版后逐字节相同 |
| 2 | 170 个素材的 magic / zlib / 通道数 / 解压长度全部合法 |
| 3 | 3 处字体补丁生效；反向移除 `.h0st` 与补丁后与官方原件逐字节一致 |
| 4 | 原 4 节保持不变；新增 `.h0st` 节；入口点/PostInit 跳转落在 `.h0st` 内；PE 校验和正确 |
| 5 | `HoshimemoEH_HD.hcb` 可解析，且 `import[22/113/114/117/123]` 仍是 `GraphLoad/TextFont/TextFontCount/TextFontSet/TextPrint` |
| 6 | 安装计划里没有「会被覆盖且无法还原」的文件 |
| 7 | 发布物与 `VERSION` 一致，`make_release.py --check` 通过 |

`patch_ctl.py --verify` 的三条断言：

1. `HoshimemoEH_HD.exe` 的 SHA-256 等于 `METADATA.target.patched_sha256`，且 PE 校验和自洽；
2. `HoshimemoEH_HD.hcb` 是游戏目录里**字典序第一个** `*.hcb`，且内容哈希等于 `METADATA.script.sha256`；
3. 载荷里 172 个文件都存在且大小正确。

运行时断言（`script/acceptance.py`，需要单实例互斥体空闲）：

| 项 | 期望 |
|---|---|
| 窗口标题（`GetWindowTextW`）| `星空的记忆 Eternal Heart HD 中文化Plus` |
| 客户区（`GetClientRect`）| `1920×1080` |

插件宿主联调：把 `examples/plugin-hello` 编译到 `<游戏目录>/plugin/plugin-hello.plugin.dll`，日志应出现 `Init` / `PostInit` 各一次且 `PostInit` 的 `tid` 与主窗口线程一致；无插件插件目录时不产生 `hoshi_plugin.log`。

## 7. 已知限制

| 项 | 说明 |
|---|---|
| **依赖系统 ANSI 代码页 = 936** | 中文脚本的资源名是 SJIS 字节，而随包的素材文件名是同一批字节按 GBK 解读后存的。ACP≠936 时资源名拼不出磁盘文件名。非中文系统需额外提供 SJIS 命名的素材副本（尚未实现）。|
| **依赖已装 R18 补丁** | R18 剧情素材只存在于 R18 补丁替换后的 `graph_vis.bin` / `voice.bin`。未装 R18 时这些分支缺图缺音，正文仍正常。补丁包**不携带**这两个归档（1.9 GB + 413 MB）。|
| **字体选择器只对非 936 系统有意义** | ACP=936 时官方 charset 已能正常渲染（§2.3），选择器是额外功能，不是必需。|
| **单实例锁** | 引擎有单实例互斥体。残留进程（含已退出但映射未释放的僵尸）会让 exe 无法覆盖；此时其余 171 个文件仍可复制，exe 需等进程消失或重启后再复制。|
| **Steam 验证完整性** | 172 个文件全部在 depot 内，验证会把它们**逐个**还原成原版——中文脚本、中文素材、字体改动与插件宿主一起失效。需重新复制一次；装过 R18 的还要重装 R18。详见 `tmp/RISK_override_official_script.md` |
| **不提供中英切换** | 中文脚本占用了官方文件名，装补丁后只能玩中文。要玩英文须还原（Steam 验证完整性）。exe 的字体改动作用于同一进程，本来也无法按语言切换字体候选集。|
| **插件扩展** | 插件与游戏同进程运行，只应安装信任来源的 `plugin/*.plugin.dll`；核心不携带、不校验、不审核插件。无插件时行为与无插件版本一致。 |
