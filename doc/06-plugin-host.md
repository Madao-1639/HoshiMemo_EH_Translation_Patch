# 06 · 插件宿主与 HoshiPlugin v1 接口

> 本文约定 Steam《星空的记忆 -Eternal Heart- HD-》补丁的插件宿主接口。核心只交付改写后的 `HoshimemoEH_HD.exe` 和普通中文脚本，不携带任何插件 DLL。文本回跳等扩展功能由独立插件提供。

## 1. 宿主形态

本作只有唯一入口 `HoshimemoEH_HD.exe`，Steam 直接拉起该进程，没有本篇的触发器入口。宿主因此直接嵌入改写后的 EXE：

| 项 | 约定 |
|---|---|
| 新增节 | `.h0st`（RWE，32 位位置无关 stub；不携带 DLL/CRT） |
| 入口 | PE `AddressOfEntryPoint` 指向 `.h0st!host_boot_entry`，引导完成后跳回原入口 RVA `0x491E6` |
| API 解析 | 通过原 EXE 的 kernel32 IAT 取 `GetModuleHandleA` / `GetProcAddress`，再解析宿主所需 Win32 API |
| 插件扫描 | `<游戏目录>\plugin\*.plugin.dll`，不递归子目录，按文件名大小写不敏感排序，按完整路径去重 |
| 加载方式 | `LoadLibraryExW(path, NULL, LOAD_WITH_ALTERED_SEARCH_PATH)`；不调用 `SetDllDirectoryW` |
| 加载线程 | 启动时在独立线程依次加载插件并调用 `Init`；不阻塞游戏启动 |
| 脚本路径 | 在 `<游戏目录>` 中用与引擎一致的 `FindFirstFile` 规则选第一个 `*.hcb`，结果写入 `scn_path` |
| PostInit 触发 | 构建时把 RVA `0x3F795` 的 `call rel32` 指向 `.h0st!render_hook`；首次进入后先恢复原 4 字节位移（原目标 RVA `0x38D20`），再在主线程依次调用成功插件的 `PostInit`，随后尾调原渲染函数 |
| 无插件 | 不创建 `hoshi_plugin.log`；引导阶段恢复原 `call` 位移并直接跳回原入口，行为与无插件版本一致 |
| 卸载 | 不提供 `FreeLibrary` / `Shutdown`；插件与游戏同进程，只从信任来源安装 |

## 2. 接口

头文件：`include/hoshi_plugin.h`；当前 `HOSHI_PLUGIN_ABI_VERSION = 1`，32 位 x86 DLL，导出均为 `cdecl`：

```c
int  HoshiPlugin_Init(const HoshiHostApi *api);
void HoshiPlugin_PostInit(void);
```

`HoshiHostApi`（x86 下 `struct_size = 28`）：

| 字段 | FD 端取值 |
|---|---|
| `abi_version`、`struct_size` | `1`、`sizeof(HoshiHostApi)` |
| `game_dir` | 游戏目录 UTF-8 绝对路径 |
| `exe_path` | 当前运行的 `HoshimemoEH_HD.exe` UTF-8 绝对路径 |
| `scn_path` | 引擎实际选中的第一个 `*.hcb` 的 UTF-8 绝对路径 |
| `exe_base` | 当前 EXE 模块基址（固定 ImageBase `0x400000`） |
| `log` | `void (*)(int level, const char *utf8_msg)`，运行期间任意线程可调用 |

### 时序

1. `Init` 在独立加载线程执行；只做 ABI/配置/脚本/文件校验、哈希、日志、启动自有线程。禁止触碰引擎状态、创建窗口、安装 hook 或依赖线程局部状态持续。
2. 全部插件的 `Init` 返回后，宿主才允许触发 `PostInit`。`Init` 返回非 0 时记录原因并跳过该插件的 `PostInit`，其他插件与游戏继续。
3. `PostInit` 在游戏主线程触发一次；所有引擎 hook、窗口、输入注册放在这里。
4. 当前实现没有 `FreeLibrary` / 进程句柄 / hook 辅助 / 冲突协调；插件自行负责目标 EXE/HCB 校验、hook 冲突、存储、线程与崩溃后果。

## 3. 日志

- 路径：`<游戏目录>/hoshi_plugin.log`，仅在发现至少一个 `.plugin.dll` 时创建/截断。
- UTF-8 无 BOM，逐行写入，带时间戳、级别、插件名与线程号（`tid=`）。
- 宿主记录插件枚举、加载/导出查找、`Init`/`PostInit` 结果及错误；插件通过 `api->log` 写入的内容同样带插件名。
- 日志打不开时静默放弃；失败不中断核心游戏启动。

## 4. 插件责任与示例

- 插件必须自行校验 `exe_path`、`scn_path` 与目标版本的摘要/布局；宿主不传哈希，`METADATA.json` 不安装到游戏目录。
- `METADATA.json` 的 `target.patched_sha256`、`script.sha256` 和 `host` 字段可用于发行核对；插件发布时将对应宿主/脚本指纹 pin 到自身代码或读取实际文件校验。
- 最小示例：`examples/plugin-hello/`；构建产物放入 `<游戏目录>/plugin/`，文件名必须以 `.plugin.dll` 结尾。
- 旧的脚本层实验回跳（`HoshimemoEH_HD.hcb.jump`、`可选功能-文本回跳/`）已撤回；插件版回跳使用普通中文 `HoshimemoEH_HD.hcb`。

## 5. 构建与校验

```text
python script/build_payload.py            # 应用字节补丁 + 编译/嵌入 .h0st 宿主 + 刷新 METADATA
python script/build_payload.py --check    # 重新构建并与 METADATA 核对
python script/selftest.py                 # 全部静态断言
```

`METADATA.json` 的 `host` 记录 `.h0st` 节位置/大小、入口 RVA、PostInit 调用点与目标；`selftest.py` 断言字节补丁、可反向还原、`.h0st` 节入口/跳转与 PE 校验和。
