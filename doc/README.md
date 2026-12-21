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
| 补丁形态、字节改动、可选功能「文本回跳」、验收、已知限制 | [05-patch-design.md](05-patch-design.md) |
| 评估 FD 回跳插件接口、安排宿主联调 | [06-plugin-host.md](06-plugin-host.md) |
| 踩坑与返工教训 | [04-lessons-learned.md](04-lessons-learned.md) |

---

## 文档清单

| 文档 | 写什么（不写什么） |
|---|---|
| [01-baseline.md](01-baseline.md) | 安装信息、唯一启动项、depot 逐族体积、R18 补丁改了什么、第三方汉化包相对官方有多少是真增量。*不写*引擎运行时行为 |
| [02-hcb-format.md](02-hcb-format.md) | **静态格式**：整体布局、header 字段、28 个 opcode 的编码、扫描容错、等长修改策略。*不写*引擎如何选脚本 |
| [03-engine-mechanics.md](03-engine-mechanics.md) | **引擎运行时行为**：`FindFirstFileA` 选脚本的规则与三种可选方案、ACP 与字符切分、字体三处常量与枚举回调、资源查找、backlog 的图元布局与点击判定、文本回跳的实现。*不写*素材数据、补丁方针 |
| [04-lessons-learned.md](04-lessons-learned.md) | 踩坑：每条给「当初的错判 → 正确的验证手段」。*允许写过程* |
| [05-patch-design.md](05-patch-design.md) | 交付物构成、形态取舍（为何不装安装器 / 不做注入）、字节补丁表与分级、素材判定规则与 R18 冲突、可选功能「文本回跳」的形态与断言、验收、已知限制。*不写*引擎行为推导 |
| [06-plugin-host.md](06-plugin-host.md) | HoshiPlugin v1 接入提案、宿主与回跳插件的分工、分阶段联调步骤。 |

---

## 一句话结论

本补丁是 **27.8 MB 的一个目录，复制即安装**：官方 exe 改 3 处 / 4 字节（全部必需）、
一份 GBK 中文脚本、170 个中文化素材。R18 素材与官方 HD 素材都由用户自己的 Steam 游戏目录
与 R18 补丁提供，补丁包不重复分发。

另有一个**默认不启用**的实验功能「文本回跳」，作为独立子目录随包发布：
用它覆盖游戏目录里的脚本即可，点历史台词回到那一句。
