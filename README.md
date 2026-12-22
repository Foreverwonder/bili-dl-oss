# bili-dl-oss（开源版 / Open-Source Edition）

> **B 站视频、字幕与弹幕下载命令行工具 ＋ AI Agent Skill**
>
> *Clean-room Python Bilibili downloader CLI & AI Agent Skill with `--json` output, `--audio-only`, AI/CC subtitle extraction, protobuf danmaku, chapters, and offline unit tests.*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%2B-green.svg)](pyproject.toml)
[![Agent Skill](https://img.shields.io/badge/Agent%20Skill-SKILL.md-orange.svg)](SKILL.md)

本仓库是脱敏整理后的**开源版（Open-Source Edition）**，参照 [lanyeeee/bilibili-video-downloader](https://github.com/lanyeeee/bilibili-video-downloader)（Tauri + Rust GUI）的公开行为做净室复刻：全部代码使用 Python 从零实现，未拷贝原项目代码。

---

## 核心能力

- **全品类支持**：普通视频（BV/av）、番剧（自动处理 DRM 降级）、课程（cheese）、UP 投稿、收藏夹、稍后再看、历史记录、追番列表
- **AI Agent 友好**：`--json` 输出机器可读产物路径；`--audio-only` 仅拉音频轨（配合 Whisper 转文案）；`subtitle-only` 秒级提取 AI/CC 字幕转 SRT＋带时间戳文稿
- **高性能下载引擎**：HTTP/2＋16 路 Range 分片并发、多任务并发、限速、断点续传、任务生命周期管理（`pause / resume / restart / delete`）
- **完整后处理**：弹幕三种格式（`xml / ass / json`，手写精简 protobuf 解码）、CC 字幕转 SRT、封面下载、NFO 刮削（poster/fanart）、视频章节与广告跳过段嵌入、命名模板渲染

## 安装

需要 Python 3.12+ 与 `ffmpeg`（在 `PATH` 中）：

```bash
git clone https://github.com/Foreverwonder/bili-dl-oss.git
cd bili-dl-oss
pip install -e .
```

首次运行 `bili-dl login` 扫码登录，凭证仅保存在本地 `config.json`（已 `.gitignore`）；若本机装有 lanyeeee 版下载器也会自动检测并导入配置。

## 常用命令

```bash
bili-dl download <BV/av/ep/ss 链接或短号>          # 默认最高画质
bili-dl download <URL> --audio-only               # 仅下载音频轨（省带宽，喂 Whisper）
bili-dl subtitle-only <URL> --json                # 只抓字幕不下载视频（AI/CC → srt + txt）
bili-dl info <URL>                                # 查看分 P 与可用清晰度
bili-dl whoami                                    # 校验登录态
bili-dl login                                     # 扫码登录
bili-dl tasks / pause / resume / restart / delete # 任务管理
bili-dl config show / set <key> <value>           # 查看与修改配置（隐藏 Cookie）
```

详细参数、工作流约定与已知边界见 [SKILL.md](SKILL.md)；协议分析与模块设计见 [docs/设计文档.md](docs/设计文档.md)。

## 接入 AI Agent

将本仓库复制到支持 Agent Skills 的目录（如 `~/.claude/skills/` 或 `~/.gemini/config/skills/`），AI 即可按 [SKILL.md](SKILL.md) 自动调用 `bili-dl` 完成字幕提取与音视频下载。

## 测试

全部测试离线运行（基于 `httpx.MockTransport` 模拟）：

```bash
python -m pytest tests/ -q
```

## 隐私与合规声明

- 登录凭证（`SESSDATA`）仅存于本机 `config.json`（已列入 `.gitignore`），任何日志与输出不打印 Cookie；扫码会话产物同样不入库。
- 本工具仅用于下载你有权访问的内容；DRM 加密内容不做破解，明确报不支持。

## English TL;DR

**`bili-dl-oss`** is an open-source, clean-room Python 3.12+ Bilibili downloader CLI and AI Agent Skill featuring HTTP/2 concurrent Range downloads, resumable tasks, `--json` machine-readable output, `--audio-only` extraction, `subtitle-only` (AI/CC → SRT + timestamped transcript), protobuf danmaku (`xml/ass/json`), chapter/skip-segment embedding, and offline pytest coverage.

**License**: MIT © 2026 Foreverwonder
