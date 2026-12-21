# 06 · FD 文本回跳与 HoshiPlugin v1 接入约定（提案）

**本篇的 HoshiPlugin ABI v1 已能传递 FD 回跳所需的信息。** 宿主负责加载插件、传入实际路径并在正确的线程和时机调用插件。回跳插件负责识别引擎和脚本、接管历史窗口、管理快照与存档关联。无需给宿主增加游戏 ID、VM 指针或存档读写接口。

本文供开发联调使用。EH 0.1.1 仍采用[可选 HCB 回跳](05-patch-design.md)，尚未提供插件宿主。本篇的回跳 DLL 也只接受本篇文件。两边完成适配后，插件版回跳使用 **普通中文 HCB**，与可选回跳 HCB 二选一。

## 1. FD 宿主需要提供什么

FD 由 Steam 直接启动 `HoshimemoEH_HD.exe`，没有本篇的 `Memoria.exe` 启动阶段。宿主需要在这条启动链中提供可选的插件入口。具体加载方式由 FD 端选择，插件只依赖以下约定。

沿用本篇 v0.2.0-beta.2 的 [hoshi_plugin.h](https://github.com/Madao-1639/Hoshizora_no_Memoria_CN_HD_Port/blob/v0.2.0-beta.2/include/hoshi_plugin.h) 和[宿主接口文档](https://github.com/Madao-1639/Hoshizora_no_Memoria_CN_HD_Port/blob/v0.2.0-beta.2/doc/06-plugin-host.md)。插件为 x86 DLL，两个导出函数均使用 `cdecl`。

| `HoshiHostApi` 字段 | FD 端传值 |
|---|---|
| `abi_version`、`struct_size` | `1`、`sizeof(HoshiHostApi)`（x86 下为 28 字节） |
| `game_dir`、`exe_path` | 游戏目录和当前运行的 `HoshimemoEH_HD.exe` 的 UTF-8 绝对路径 |
| `scn_path` | 当前生效脚本的 UTF-8 绝对路径。普通中文版文件名为 `HoshimemoEH_HD.hcb` |
| `exe_base` | 当前引擎模块的实际加载基址 |
| `log` | 游戏运行期间可从任意线程调用的 UTF-8 日志回调 |

**脚本选择要与引擎一致。** FD 通过 [`FindFirstFileA("*.hcb")` 选择脚本](03-engine-mechanics.md)。即使预期文件存在，也可能先选中另一份 HCB。传给 `Init` 的路径应与实际选择一致。无法确认时应记录原因并跳过回跳，避免校验了 A 却在 B 上启用。

### 初始化顺序

1. 在游戏目录的 `plugin/` 下按本篇规则枚举 `*.plugin.dll`，不递归。目录不存在或没有插件时，保持原启动行为。
2. 在加载线程依次调用 `HoshiPlugin_Init(const HoshiHostApi *api)`。插件在此核对 ABI、路径和文件。缺少导出或返回非零时记录原因，跳过该插件，继续处理其余插件。
3. 等所有 `Init` 返回、当前脚本已确定、VM 完成系统调用注册后，在**游戏主线程**对每个初始化成功的插件调用一次 `HoshiPlugin_PostInit(void)`。如果沿用本篇的一次性渲染回调，先恢复原调用，再分派 `PostInit`。
4. 保持已加载插件和日志回调有效，沿用 `hoshi_plugin.log` 记录插件名、阶段、线程 ID 和返回值。初始化失败时让游戏正常继续运行。

联调遇到 `E11` 时先检查 VM 是否已就绪、历史回调是否仍为原值。遇到 `E12` 时先检查宿主是否已归还临时占用的调用点，以及其他插件是否还在使用它。

## 2. 回跳插件负责什么

- 依据对应版本的发行清单核对中文 EXE 和实际 HCB。英文版、可选回跳脚本或未知版本不启用回跳。FD 端沿用自己的脚本名与编码检查，无需模拟本篇的 `scn.hcb`。
- 用 Steam EH 的脚本元数据校验对白、历史窗口和系统调用，动态定位五行、头像、喇叭及正文点击位置。插件自行校验引擎回调，宿主无需提供偏移表。
- 从 `<文档>/FAVORITE/Hoshizora no Memoria Eternal Heart HD/save/` 识别普通存档。关联历史按 AppID `2138000`、语言和脚本指纹隔离，避免读入本篇 `715580` 的记录。

## 3. 分两步联调

**先单测宿主。** 按本篇 [plugin-hello 示例](https://github.com/Madao-1639/Hoshizora_no_Memoria_CN_HD_Port/tree/v0.2.0-beta.2/examples/plugin-hello) 构建并放入独立测试副本。对照游戏主线程 ID 和日志核对调用顺序。示例只验证接口调用，VM 是否就绪还要由回跳插件验证。

| 测试条件 | 预期结果 |
|---|---|
| 无插件 | Steam 启动、中文显示与字体选择保持原行为 |
| 仅加载示例插件 | 日志中 `Init`、`PostInit` 各一次，后者在游戏主线程 |
| 示例插件与一个 `Init` 返回非零的测试插件并存 | 全部 `Init` 先结束，只有示例插件收到 `PostInit`，游戏继续启动 |

**再联调回跳。** 请提供宿主版本或提交号、对应构建的 `METADATA.json` 和初始化日志片段。可参照 [0.1.1 清单](../release/version/0.1.1/METADATA.json) 中的 `target.patched_sha256`、`script.sha256` 和 `optional.text_jump.sha256`。若宿主改变了落盘 EXE，使用新构建的摘要。无需提供游戏文件或个人存档。

| 测试条件 | 预期结果 |
|---|---|
| 普通中文 HCB，直接移入头像或喇叭后点击 | 只重播对应语音，滚动后仍命中正确行 |
| 点击正文、用 F7 翻页选择、普通槽保存后重启读档 | 回到所选台词，读档恢复该槽关联的历史 |
| 英文、可选回跳 HCB、实际选中另一份未识别的 HCB | 回跳插件停用并记录原因，不影响游戏及其他插件 |
