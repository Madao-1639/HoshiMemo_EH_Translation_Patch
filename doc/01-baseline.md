# 01 · 基线：depot、启动项、文件差异

> 全部数字来自本机 Steam 的真实数据：`appmanifest_2138000.acf`、`depotcache/2138001_*.manifest`、
> 以及游戏目录逐文件 SHA-1。复跑见 `tool/depot_manifest.py`、`script/audit_game_dir.py`。

## 1. 安装信息

| 项 | 值 |
|---|---|
| appid | 2138000 |
| depot | 2138001（单一 depot，`5810464667` B / 1395 条目，含 2 个目录条目） |
| 安装目录名 | `Hoshizora no Memoria -Eternal Heart-` |
| 语言 | 官方只发 `english` |
| buildid | `10101817` |

### 启动项

`appinfo.vdf` 里本作只有**一个**启动入口：

```
config/launch/0  exe = "HoshimemoEH_HD.exe"  type = "default"  oslist = "windows"
```

⇒ 没有第二个 exe，也没有「启动器 → 引擎」两级进程。这一点与本篇不同：
本篇存在 `Memoria.exe` + `HoshiMemo_HD.exe` 两个入口，才使「触发器」方案成立；
本作只能直接改 `HoshimemoEH_HD.exe` 本身，或改变它加载的数据。

## 2. depot 内容

| 族 | 条目 | 字节 |
|---|---:|---:|
| `graph/` | 876 | 683,737,632 |
| `graph_bs/` | 503 | 542,866,325 |
| `graph_bg.bin` | 1 | 1,864,558,725 |
| `graph_vis.bin` | 1 | 745,289,994 |
| `graph_vis1.bin` | 1 | 406,730,089 |
| `graph_vis2.bin` | 1 | 95,760,877 |
| `bgm.bin` | 1 | 340,678,057 |
| `bgm2.bin` | 1 | 562,088,478 |
| `voice.bin` | 1 | 320,296,705 |
| `se.bin` / `se_env.bin` / `se_sys.bin` | 3 | 130,398,123 |
| `movie/01.wmv` | 1 | 114,659,482 |
| `HoshimemoEH_HD.exe` | 1 | 626,176 |
| `HoshimemoEH_HD.hcb` | 1 | 2,442,424 |
| `cursor1.ani` / `cursor2.ani` | 2 | 31,580 |
| **合计** | **1395** | **5,810,464,667** |

**解析 depot manifest 的坑**：条目里有两个 SHA-1 字段。
`field 4` 是**分块清单哈希**，`field 5` 才是文件本身的 SHA-1（Steam「验证完整性」比的是它）。
拿 `field 4` 去比对会让 1392 个未改动文件全部报「已修改」。见 `doc/04` §1。

## 3. 官方 R18 补丁做了什么

`<R18 补丁>` 是 Inno Setup 包装（`hoshieh.exe` + 3 个 `idska32` 卷，共约 2.3 GB）。
安装后留下两个目录，正好互为对照：

| 目录 | 内容 | 用途 |
|---|---|---|
| `resall/` | **11 个文件**：R18 覆盖前先备份的原件 | 安装器的回滚源。**不是 depot 原件**（见 `doc/04` §5）|
| `res18/` | **19 个文件**：R18 版本身 | 覆盖来源 |

覆盖规则：`res18/` 里有、`resall/` 里也有的 11 个 → **替换**；
只在 `res18/` 里有的 8 个（`graph/a_mem_*`）→ **新增**。

| 文件 | 官方 depot | 安装 R18 后 | 性质 |
|---|---:|---:|---|
| `HoshimemoEH_HD.hcb` | 2,442,424 | 2,923,483 | 脚本多了 R18 剧情分支 |
| `graph_vis.bin` | 745,289,994 | 1,878,978,689 | 归档 118 → 319 条目 |
| `graph_vis1.bin` | 406,730,089 | 458,351,187 | 同上 |
| `voice.bin` | 320,296,705 | 412,911,799 | 多 R18 语音 |
| `graph/a_cg_cp1/2/3`、`a_mas_p`、`a_mas_p1`、`a_top_p1`、`opt_parts` | 已有 | 替换 | R18 重绘版 |
| `graph/a_mem_cp1..cp7`、`a_mem_p2`、`a_mem_s1` | 不存在 | 新增 | R18 事件 CG |

⇒ **打完 R18 补丁后，游戏目录相对官方 depot 有 11 个文件被改动、9 个是新增**（`graph/a_mem_*` 共 9 个）。其余 1381 个文件与 depot 逐字节相同。

注意 `graph_bs/` 与 `graph_bg.bin` **不在 R18 补丁的作用域内**——它们始终是官方原生 HD，与本补丁的目标一致。

复跑：`python script/audit_game_dir.py`


## 4. 第三方汉化包（`<第三方汉化包>`）

| 项 | 内容 |
|---|---|
| `HoshimemoEH_HD.exe` | 605,184 B（**比官方小 20,992 B**，`.rsrc` 从 0x19863 缩到 0x1460f）|
| `HoshimemoEH_HD.hcb` | 1,844,086 B，标题 `星空的记忆 Eternal Heart HD 中文化Plus` |
| `graph/` + `graph_bs/` | 1384 个文件的散装素材 |
| `graph_bg.bin` / `graph_vis.bin` / `voice.bin` | 归档 |

### 4.1 第三方汉化包的素材相对官方几乎全是副本

逐字节比对（名字按 GBK→SJIS 重映射后对齐）：

| 族 | 第三方汉化包条目 | 与官方 depot 逐字节相同 | 官方没有的额外素材 |
|---|---:|---:|---:|
| `graph_bs/` | 502 | **502（100%）** | 0 |
| `graph/` | 882 | 711 | 167 |
| `graph_bg.bin` | 1 | 1（1,864,558,725 B 完全相同） | 0 |

⇒ `graph_bs/` 那 542.9 MB 是**纯副本，零增益**。
`graph/` 的 167 项额外素材合计 25.4 MB（其中 3 项的下载后版本与 R18 版不同：`a_mas_p1`/`a_top_p1`/`opt_parts`）。

### 4.2 中文脚本与官方脚本的接口完全兼容

| 项 | 官方英文 | R18 英文 | 汉化 |
|---|---:|---:|---:|
| sysimport 项数 | 148 | 148 | 148 |
| 逐项相同 | — | 是 | 是 |
| `code_size` | 0x253CA3 | 0x2C93C6 | 0x1B4F2B |
| 追加代码区 | 0 | 0 | 52,284 B |

⇒ 三者**可直接互换**，engine 侧不需要任何适配。中文脚本的正文是 GBK，
资源名仍是 SJIS 字节（`graph_bs/CHR_` 系列 19 个角色前缀全部保留原字节）。

## 5. 备份与还原

- **官方原件**：`backup/depot/`（由 `script/fetch_depot_baseline.py` 从游戏目录当前状态 +
  depot manifest 记录，只保存**被改动过**的文件的原件，或依赖 Steam「验证完整性」重下）
- **素材层备份**：装机时覆盖前自动留底到 `backup/asset_restore/`
- **没有任何哈希写死在脚本或文档里**：官方文件的期望 SHA-1 全部来自
  `resource/baseline/depot_2138001.json`，由 `tool/depot_manifest.py` 从本机 Steam 生成。
