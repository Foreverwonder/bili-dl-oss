---
name: bilibili-video-download
description: B站视频与字幕下载 Skill。把 B 站链接（BV/av/ep/ss/收藏夹）发给 AI 即可用 bili-dl：下载视频、番剧、课程（画质/编码选择、弹幕封面NFO、audio-only、断点续传）；subtitle-only 只下载字幕不下载视频——抓 AI/CC 字幕转 srt + 带时间戳文稿，无字幕自动转本地 Whisper 转写。当用户要下载/提取/抓取 B 站视频的字幕、问视频有没有 AI 字幕、要把字幕转文稿，或要下载 B 站视频本体时使用。触发词：下载字幕、字幕下载、把这个视频的字幕下载下来、下载视频字幕、下载它的字幕、提取字幕、扒字幕、抓字幕、只要字幕、给我字幕、这个视频有没有AI字幕、B站字幕转文稿、字幕转文字、下载B站视频、帮我下这个视频、把这个BV下了、B站下载。
agent_created: true
---

# bilibili-video-download

## 用途

通过命令行工具 `bili-dl` 下载 B 站视频 / 番剧 / 课程，行为复刻自
lanyeeee/bilibili-video-downloader：DASH 音视频分离下载 → ffmpeg 合并 →
章节/广告跳过段/弹幕/字幕/封面/NFO 后处理。配置（画质、命名模板、下载目录、
Cookie）首次运行时自动从已装的 exe 配置导入，与用户平时用 exe 的习惯完全一致。

## 前置条件

- Python 3.12+（安装依赖：`pip install -e .` 或 `pip install "httpx[http2]"`）
- ffmpeg 必须在 PATH 中（合并与元数据嵌入依赖它）
- 配置文件 `config.json` 位于当前工作目录 / 包根目录；若本机曾使用 `lanyeeee/bilibili-video-downloader` 可自动导入
- 统一调用方式：

```bash
bili-dl <命令> ...
# 或：
python -m bili_dl <命令> ...
```

## 子命令速查

| 命令 | 说明 |
|---|---|
| `whoami` | 校验登录凭证 |
| `login` | 扫码登录：终端直接渲染二维码（过期自动刷新），凭证写回本地 config.json |
| `info <url>` | 查看视频/番剧/课程的分 P、画质、编码清单 |
| `search-user <uid>` | UP 主投稿列表 |
| `favs [uid]` | 收藏夹列表（默认本人） |
| `fav <fid>` | 收藏夹内容 |
| `watchlater [page]` | 稍后再看列表 |
| `history --keyword <词>` | 观看历史 |
| `bangumi-follow <uid>` | 追番列表 |
| `download <url>...` | 下载主命令（见下） |
| `subtitle-only <url>...` | 只抓字幕不下载视频（AI/CC 字幕 → srt + 带时间戳文稿，无字幕自动转本地转录） |
| `tasks` | 列出下载任务 |
| `pause <id>` / `resume <id>` / `resume --all` / `restart <id>` / `delete <id>` | 任务生命周期管理 |
| `config show` / `config set <key> <value>` | 查看/修改配置（sessdata 已隐藏，禁止 set） |

### download 常用参数

- `--quality 720P --codec AVC`：覆盖画质/编码优先级（置顶）
- `--audio-only`：仅下载音频流存为 m4a（转文案场景，带宽省一个量级）
- `--no-merge`：不合并音视频
- `--danmaku xml|ass|json|none`；`--subtitle/--no-subtitle`；`--cover`；`--nfo`
- `--embed-chapter/--no-embed-chapter`；`--embed-skip/--no-embed-skip`
- `--dir <目录>` 覆盖下载目录；`--limit 5M` 限速
- `--json`：输出机器可读结果（task_id、episode_dir、filename、产物路径表、耗时）
- 多 URL 批量：`download <url1> <url2>`；列表全量：`download <收藏夹URL> --all`

## subtitle-only：只抓字幕不下载视频

长视频/直播回放转文案的首选——不请求 playurl，秒级完成：

```
python -m bili_dl subtitle-only <url>... [--lang ai-zh] [--dir <输出目录>] [--json]
```

- 每个分 P 产出两个文件：`<标题>.<轨道>.srt` + `<标题>_文稿.txt`（`[HH:MM:SS] 内容` 每行一条）
- `--lang` 优先轨道，默认 ai-zh（B 站 AI 中文字幕），没有则回退第一条；CC 字幕（zh-CN 等）同样支持
- `--dir` 默认 `<下载目录>/字幕/`
- 无字幕轨道时**自动兜底**：下载音频（64K m4a）→ 若本地已配置 Whisper 转录脚本，可产出
  `<标题>.local-whisper.srt` + `<标题>_文稿.txt`；m4a 保留供断点续传复用
- `--no-fallback-transcribe` 关闭兜底；本地转录环境缺失时自动跳过兜底并提示

### 已知边界（2026-12-10 实测）

- 字幕轨道接口 `x/player/wbi/v2` 必须带登录态 + 完整签名请求：裸请求/未登录一律返回空，
  **不要用裸脚本探测字幕有无，以 bili_dl client 的结果为准**
- AI 字幕的有无是动态的：老视频可能后来被补挂（实测 10 月无字幕、12 月有），直播回放
  可能始终没有——兜底转录就是为这种情况准备的
- AI 字幕需要登录态；Cookie 失效（-101）时先 `bili-dl login` 重新扫码

## AI 工作流约定

1. 收到 B 站链接，用户要字幕/文案/总结 → 运行
   `python -m bili_dl subtitle-only <url> --json`（秒级，优先于下载）
2. 用户要视频文件本身 → 运行
   `python -m bili_dl download <url> --json`
3. 检查退出码：0 成功；非 0 失败（stderr 有中文错误信息）
4. 解析 `--json` 输出，向用户报告产物路径（`srt` / `transcript` 或 `final_path`）
5. 若报 Cookie 失效（-101），引导用户运行 `bili-dl login` 扫码重新登录
6. 若与长视频转文案 Skill（如 `livestream-to-markdown-skill`）串联，直接加 `--audio-only` 下载 m4a
7. 番剧报 -10403 → 提示开代理；课程报 -403 → 提示未购买；DRM 内容 → 明确告知不支持

## 隐私红线（必须遵守）

- 登录凭证（SESSDATA）只保存在本地 `config.json`，不得上传、外传或写入任何日志
- 任何输出/回复中不得打印 sessdata 内容；`config show` 已自动隐藏
- 不得通过 `config set` 修改凭证，改凭证只能走 `login` 扫码
- 测试与演示只用公开视频，不得下载用户私有收藏内容后外发
