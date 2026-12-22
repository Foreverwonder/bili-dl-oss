<p align="center">
  <img src="docs/banner.svg" width="100%" alt="bili-dl-oss banner"/>
</p>

# bili-dl-oss（开源版 / Open-Source Edition）

> **专为 AI Agent 与命令行工作流打造的 B 站视频、AI/CC 字幕与弹幕下载 CLI（净室 Python 实现，194 例离线测试全绿）**
>
> *Clean-room Python 3.12+ Bilibili downloader CLI & AI Agent Skill featuring `--json` machine-readable contracts, seconds-fast `subtitle-only` (AI/CC → SRT + timestamped transcript), `--audio-only` extraction for Whisper pipelines, HTTP/2 16-way Range downloads, zero-dependency protobuf danmaku decoding, and 194 passing offline tests.*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%2B-green.svg?style=flat-square)](pyproject.toml)
[![Tests](https://img.shields.io/badge/pytest-194%20passed-brightgreen.svg?style=flat-square)](tests/)
[![Agent Skill](https://img.shields.io/badge/Agent%20Skill-SKILL.md-orange.svg?style=flat-square)](SKILL.md)

<p align="center">
  <img src="docs/preview.svg" width="100%" alt="bili-dl-oss CLI preview"/>
</p>

本仓库是脱敏整理后的**开源版（Open-Source Edition）**，参照 [lanyeeee/bilibili-video-downloader](https://github.com/lanyeeee/bilibili-video-downloader)（Tauri + Rust GUI）的公开行为做净室复刻：全部 Python 代码从零编写，未拷贝原项目源码。

---

## 写给普通人：爱看长视频学习的人，怎么靠它省下大半时间？

在 B 站刷到一个 **2 小时的深度访谈、教程或公开课**，想做笔记却没空慢慢倍速听？传统做法是四处找下载器、下几个 G 的视频、再手动转文字——折腾半小时还没开始看内容。

**这个工具把整件事压成一句话**：把视频链接发给你的 AI，它会优先**秒级抓回 AI/CC 字幕并整理成带时间戳的完整文稿**（连视频本体都不用下，省流量也省时间）。原本要看 2 小时的内容，3 分钟扫完核心脉络，还能直接追问 AI「帮我把第 40 分钟讲的实操步骤列出来」。

> **不懂代码怎么用？直接把这句话复制发给你的 AI 助手：**
>
> `请参考 https://github.com/Foreverwonder/bili-dl-oss 帮我安装并调用 bili-dl，把这个 B 站链接的字幕提取成带时间戳的中文文稿，再帮我总结核心要点：[粘贴你的 B 站链接]`

---

## 为什么和普通下载脚本 / GUI 工具不一样？

| 维度 | 普通脚本 / 纯 GUI 下载器 | `bili-dl-oss`（本仓库的工程实现） |
| :--- | :--- | :--- |
| **给 AI Agent 用** | 要人工点按钮，或吐一堆无法解析的进度条文本 | 原生 **`--json` 结构化输出**（路径/任务 ID/状态/耗时）+ 清晰退出码 |
| **只想拿文案/总结** | 被迫下载几百 MB 视频再手动抽音轨 | **`subtitle-only` 秒级直抓 AI/CC 字幕**（不请求 playurl），直接产出 `.srt` + `[HH:MM:SS]` 文稿；无字幕时支持环境变量开启本地 Whisper 兜底 |
| **协议覆盖与可靠性** | 裸请求探测字幕返回空、WBI 签名缺失报风控、无续传 | 完整登录态 + WBI 签名；HTTP/2＋16 路 Range 并发＋206 校验＋指数退避＋任务级断点续传 |
| **弹幕与后处理** | 依赖臃肿的 `protobuf` 全家桶 | 手写精简 protobuf 解码器（`xml / ass / json`）、章节＋广告跳过段 FFMETADATA1 嵌入、NFO/poster/fanart 刮削 |
| **可验证性** | 全靠在线试跑，一改就崩 | **194 例离线单元测试全绿**（`httpx.MockTransport` 模拟，0.7s 跑完） |

---

## 给 AI Agent 的能力说明书（For AI Agents）

1. **用户要字幕 / 总结 / 文稿** → 优先走秒级通道：
   ```bash
   python -m bili_dl subtitle-only <BV/av/ep/ss> --json
   ```
   产出 `<标题>.<轨道>.srt` + `<标题>_文稿.txt`。*已知边界：字幕接口 `x/player/wbi/v2` 必须带登录态与完整签名，切勿用裸 `curl` 探测有无字幕。*
2. **用户要下游 Whisper 精转**（如串联 [`livestream-to-markdown-skill`](https://github.com/Foreverwonder/livestream-to-markdown-skill)）：
   ```bash
   python -m bili_dl download <URL> --audio-only --json
   ```
3. **用户要视频本体 / 批量归档**：
   ```bash
   python -m bili_dl download <URL> --quality 1080P --codec AVC --danmaku ass --subtitle --cover --nfo --embed-chapter --json
   ```
4. **错误语义与合规边界**：
   - Cookie 失效（`-101`）→ 提示用户运行 `bili-dl login` 扫码
   - 番剧地区限制（`-10403`）→ 提示检查网络环境
   - 课程未购买（`-403`）或 DRM 加密 → **不做破解**，明确报告不支持

---

## 安装与全命令速查

需要 Python 3.12+ 与 `ffmpeg`（位于 `PATH` 中）：

```bash
git clone https://github.com/Foreverwonder/bili-dl-oss.git
cd bili-dl-oss
pip install -e .
```

| 子命令 | 说明 |
| :--- | :--- |
| `bili-dl login` / `whoami` | 扫码登录（凭证仅存本地 `config.json`，已 `.gitignore`）/ 校验登录态 |
| `bili-dl info <url>` | 查看分 P、可用画质、编码与音频流 |
| `bili-dl subtitle-only <url>...` | 只抓 AI/CC 字幕，输出 SRT ＋ 带时间戳文稿（`--lang ai-zh`） |
| `bili-dl download <url>...` | 支持 `--audio-only`、`--quality`、`--codec`、`--danmaku`、`--limit`、`--all`、`--json` |
| `bili-dl search-user <uid>` / `favs` / `fav <fid>` | UP 主投稿、收藏夹列表与批量拉取 |
| `bili-dl watchlater` / `history` / `bangumi-follow` | 稍后再看、历史记录关键词检索、追番列表 |
| `bili-dl tasks` / `pause` / `resume` / `restart` / `delete` | 持久化下载任务生命周期管理 |
| `bili-dl config show` / `set <k> <v>` | 查看与修改配置（自动隐藏 `sessdata`） |

可选环境变量：`BILI_DL_WHISPER_PY`、`BILI_DL_WHISPER_SCRIPT`（开启无字幕时的本地 Whisper 兜底）；`BILI_DL_FFMPEG_FALLBACK`（自定义 ffmpeg 路径）。

完整协议映射与模块设计见 [`docs/设计文档.md`](docs/设计文档.md)；Agent 工作流规范见 [`SKILL.md`](SKILL.md)。

---

## 验证与测试

```bash
python -m pytest tests/ -q
# 194 passed in 0.70s（全部离线 MockTransport 测试，无需联网或登录）
```

---

## 相关开源矩阵（Foreverwonder AI Agent Open-Source Suite）

| 仓库 | 解决的核心痛点 |
| :--- | :--- |
| [`liuyao-dualring-skills`](https://github.com/Foreverwonder/liuyao-dualring-skills) | 多流派六爻与四派合参 Agent 技能套件 ＋ 零依赖交互双环 SVG 看板 |
| **`bili-dl-oss`**（本仓库） | Python 净室复刻 B 站视频与字幕下载 CLI ＋ Agent Skill（194 例离线测试） |
| [`ai-finance-digest-skill`](https://github.com/Foreverwonder/ai-finance-digest-skill) | 零 API Key 全球财经与 AI 要闻抓取、双语客观标注与卡片式 HTML 摘要 Skill |
| [`livestream-to-markdown-skill`](https://github.com/Foreverwonder/livestream-to-markdown-skill) | 2–6 小时多人直播/播客转逐人结构化 Markdown Skill ＋ Whisper 漏窗补转工具 |
| [`style-distill-kit`](https://github.com/Foreverwonder/style-distill-kit) | 改稿对照风格蒸馏、L3 零编造槽位、可配置 Linter 与零泄漏 A/B 双盲评测框架 |
| [`akshare-quant-oss`](https://github.com/Foreverwonder/akshare-quant-oss) | AKShare A 股量化选股、回测、风控与模拟盘框架 ＋ Agent Skill |

---

## 隐私合规 & English TL;DR

凭证（`SESSDATA`）仅存本机 `config.json`（已 `.gitignore`），任何日志不打印 Cookie；仅下载你有权访问的内容，DRM 内容明确拒破。

**English TL;DR**: **`bili-dl-oss`** is a clean-room Python 3.12+ Bilibili downloader CLI & AI Agent Skill modeled on the public behavior of `lanyeeee/bilibili-video-downloader`. Built for automation with `--json` output, seconds-fast `subtitle-only` (AI/CC → SRT + timestamped transcript with optional Whisper env fallback), `--audio-only`, HTTP/2 16-way concurrent Range downloads, resumable tasks, hand-written protobuf danmaku decoding (`xml/ass/json`), FFMETADATA1 chapter/skip-segment embedding, and **194 offline pytest tests passing**.

**License**: MIT © 2026 Foreverwonder
