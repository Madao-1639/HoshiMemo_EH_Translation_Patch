# 文档索引

本目录是《星空的记忆 -Eternal Heart-》简体中文补丁的技术文档。

**原则**：只写**当前成立的最新结论**与可复跑步骤；不写过程叙述、不保留废弃方案、不保留截图。
过程证据放 `tmp/`（不提交），唯一例外是 `04-lessons-learned.md`。

---

## 阅读路径

| 目的 | 先读 |
|---|---|
| 了解官方 depot 内容、启动项、第三方汉化包构成 | [01-baseline.md](01-baseline.md) |
| 了解 `.hcb` 脚本容器格式 | [02-hcb-format.md](02-hcb-format.md) |
| 引擎行为（脚本选择、编码、字体、资源查找、backlog 点击）| [03-engine-mechanics.md](03-engine-mechanics.md) |
| 补丁形态、字节改动、插件宿主、验收、已知限制 | [05-patch-design.md](05-patch-design.md) |
| 插件宿主与 HoshiPlugin v1 接口 | [06-plugin-host.md](06-plugin-host.md) |
| 踩坑与返工教训 | [04-lessons-learned.md](04-lessons-learned.md) |

---

## 文档清单

| 文档 | 写什么（不写什么） |
|---|---|
| [01-baseline.md](01-baseline.md) | 安装信息、唯一启动项、depot 逐族体积、R18 补丁改了什么、第三方汉化包相对官方有多少是真增量。*不写*引擎运行时行为 |
| [02-hcb-format.md](02-hcb-format.md) | **静态格式**：整体布局、header 字段、28 个 opcode 的编码、扫描容错、等长修改策略。*不写*引擎如何选脚本 |
| [03-engine-mechanics.md](03-engine-mechanics.md) | **引擎运行时行为**：`FindFirstFileA` 选脚本的规则与三种可选方案、ACP 与字符切分、字体三处常量与枚举回调、资源查找、backlog 与插件扩展入口。*不写*素材数据、补丁方针 |
| [04-lessons-learned.md](04-lessons-learned.md) | 踩坑：每条给「当初的错判 → 正确的验证手段」。*允许写过程* |
| [05-patch-design.md](05-patch-design.md) | 交付物构成、形态取舍、字节补丁表、素材判定规则与 R18 冲突、内置插件宿主、验收、已知限制。*不写*引擎行为推导 |
| [06-plugin-host.md](06-plugin-host.md) | 直接改 EXE 的插件宿主形态、HoshiPlugin v1 接口、线程/时序、日志与示例。 |

---

## 一句话结论

本补丁是 **约 28 MB 的一个目录，复制即安装**：官方 exe 改 3 处字体常量 / 4 字节并内嵌可选插件宿主（`.h0st` 节）、一份 GBK 中文脚本、170 个中文化素材。R18 素材与官方 HD 素材都由用户自己的 Steam 游戏目录与 R18 补丁提供，补丁包不重复分发。

文本回跳等扩展功能改由 `plugin/*.plugin.dll` 插件提供，宿主接口见 `06-plugin-host.md`；旧脚本层实验回跳已撤回。
