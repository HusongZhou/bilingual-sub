# bilingual-sub

**中文** | [English](README.en.md)

输入一个 YouTube 链接，自动生成一条原声 MP4，以及独立的纯中文 SRT 和纯英文 SRT。

## 效果

每条字幕上面英文、下面中文：

```
i worked my ass off
我拼了老命
```

## 特点

- **一条命令跑完**：下载视频和封面 → 翻译 → 验收音轨 → 输出两份 SRT
- **可选大模型翻译**：DeepSeek、Claude，或任何兼容 OpenAI 接口的模型（通义、Kimi、本地 Ollama 等）。每 40 句一批翻译，模型能看到上下文，口语、俚语、梗翻得更自然；可用 `--context` 告诉模型视频在讲什么
- **也支持机器翻译**：Google（免 key）、DeepL、微软、Yandex
- **处理自动字幕** 优先选人工英文字幕，其次选原声识别轨 `en-orig`。只能用可能含机翻的自动英文轨时会提示。滚动字幕有标点时按句重分，无标点时裁开重叠
- **可选烧录**：加 `--burn` 时额外生成硬字幕版
- **音轨验收**：本地识别开头和中段，与对应英文字幕比对。检出错轨时补取英文原声并复查。

## 依赖

- [yt-dlp](https://github.com/yt-dlp/yt-dlp)
- [FFmpeg](https://ffmpeg.org/) 和 ffprobe。音轨验收需要 `whisper` 滤镜，首次运行会缓存约 78 MB 模型。烧录需要 `subtitles` 滤镜
- Python 3.9+
- bash（Windows 上用 Git Bash）

```bash
pip install -r requirements.txt
```

## 配置 API key

```bash
cp .env.example .env
```

然后在 `.env` 里填上你要用的引擎的 key（只填用得到的即可）。`.env` 已被 git 忽略，不会提交。

读取顺序：命令行 `--api-key` > 系统环境变量 > `.env`。

## 用法

```bash
./bilingual_sub.sh "https://www.youtube.com/watch?v=xxxx" --engine deepseek
```

输出在以视频标题命名的文件夹里。可在脚本旁的本机文件 `.output-dir` 首行填写素材库的 Bash 绝对路径，含空格时也不用引号。未配置时默认使用脚本上两级目录。命令行的 `--out-dir` 优先。迁移时请单独配置本机路径。

```
<out-dir>/<视频标题>/
├── <标题>.mp4                  原视频
├── <标题>.jpg                  视频封面
├── <标题>.info.json            原视频信息（频道、发布日期、播放量、简介、标签）
├── <标题>.en.srt / .en-orig.srt  英文字幕（yt-dlp 每次运行会覆盖）
├── <标题>.en-orig.reseg.srt    按句整理后的英文（自动字幕被整理时）
├── <标题>.zh-Hans.srt         纯中文字幕
├── <标题>.en.cleaned.srt      纯英文字幕
├── review/<标题>.en.bilingual.srt  字幕校审工作稿
└── <标题>_burned.mp4           字幕烧进画面的版本（加 --burn 时生成）
```

### 常用参数

| 参数 | 说明 |
|---|---|
| `--engine` | `google`（默认）\| `deepl` \| `microsoft` \| `yandex` \| `claude` \| `deepseek` \| `openai` |
| `--model` | 模型名。deepseek 默认 `deepseek-flash`，claude 默认 `claude-opus-5-5` |
| `--context "..."` | 视频背景，帮助大模型翻准人名和梗 |
| `--out-dir DIR` | 输出根目录 |
| `--reseg auto\|on\|off` | 自动字幕整理：默认 `auto`（有标点的按句分组，人工字幕不动）；`on` 强制分组；`off` 只裁重叠 |
| `--burn` | 把字幕烧进画面，另存为 `_burned.mp4`。中英两行共用一块几乎不透明的黑底（微软雅黑），压在会议字条之类的画面文字上也看得清；样式在脚本的 `SUB_STYLE`。有 NVIDIA 显卡时自动用显卡编码，否则用 CPU（较慢） |
| `--post` | 顺带生成 B 站投稿简报，交给 [bilibili-post](../bilibili-post) 写标题、简介、标签 |
| `--api-key KEY` | 临时指定 key，覆盖 `.env` |

### 例子

```bash
# DeepSeek，附上视频背景
./bilingual_sub.sh "URL" --engine deepseek --context "Ted Lasso S2 character analysis"

# Claude
./bilingual_sub.sh "URL" --engine claude

# 其他 OpenAI 兼容接口（在 .env 里配好 OPENAI_BASE_URL / OPENAI_MODEL）
./bilingual_sub.sh "URL" --engine openai

# 审校后从本地工作稿重新导出两份单语字幕
./bilingual_sub.sh --resume "<标题>.mp4"

# 需要硬字幕时，使用已审校的工作稿
./bilingual_sub.sh --resume "<标题>.mp4" --burn

# 下完顺手备好 B 站投稿简报（标题、简介、标签接着让 bilibili-post 写）
./bilingual_sub.sh "URL" --engine deepseek --post
```

### 只翻译一个 srt 文件

```bash
python translate_srt.py input.en.srt --engine deepseek            # 默认 --reseg auto
python translate_srt.py input.en.srt --engine deepseek --reseg off

# 只检查字幕（重叠、空条、跨句、超长；双语文件还查漏翻）
python autocaps.py input.en.bilingual.srt --check --bilingual
```

### 剪掉片段（智能剪）

```bash
python cut.py "<标题>.mp4" --remove "0:20-1:00, 10:00-12:30" --dry-run
# 确认实际保留区间后剪辑
python cut.py "<标题>.mp4" --remove "0:20-1:00, 10:00-12:30"
# 用剪后工作稿复查音轨、刷新分轨及投稿简报
./bilingual_sub.sh --resume "<标题>_cut.mp4" --cut --post
```

生成 `_cut.mp4`，切点就落在你给的时间上。不重编码时切点只能落在关键帧上，所以每个删除段之后只把到下一个关键帧为止的几秒重新编码，其余部分原样复制，画质和码率与原视频一致；音频按帧边界裁切后重编码为 AAC，接缝处音画对齐。同目录的双语字幕会平移成 `.en.bilingual.cut.srt`；输入带软字幕轨（`_bilingual.mp4`）时，平移后的字幕会重新封装进去。

智能剪支持 VP9 和 AV1。H.264 / HEVC 会退回 `--copy-only`，每个保留段的开始对齐到下一关键帧，可能多删内容。`--dry-run` 只显示实际保留区间，不写视频或字幕。

`--resume` 只用本地模型、视频和工作稿，不重下视频或音频，不重新翻译。剪后须加 `--cut`，匹配 `review/<标题>.en.bilingual.cut.srt` 或旧目录的同版稿，导出 `.zh-Hans.cut.srt` 和 `.en.cleaned.cut.srt`。选加 `--burn` 输出 `_cut_burned.mp4`，选加 `--post` 刷新剪后简报。缺模型、对应稿或音轨不符时停止。

### 提交前检查与 CI

视频、字幕、封面、校对表和投稿稿件保存在仓库外的素材目录。仓库默认只收录工具、通用说明、测试和 CI 配置。新增脚本时一并核对 `.gitignore` 的允许路径。不要强制添加忽略的文件。

推送前检查暂存内容与本地提交历史。已经进入历史的文件不会因修改 `.gitignore` 而消失。发现单期素材时先停止推送，确认整段待推送历史都不包含这些文件。

```bash
git diff --cached --stat
git log --oneline --name-only origin/main..HEAD
python -X utf8 -m unittest discover -s tests -v
```

面向 `main` 的 PR 和推送会自动运行 GitHub Actions。CI 使用 Python 3.12、Git、Bash 和 `pysrt`，检查跟踪范围、审查说明、脚本语法及离线测试。测试只使用临时样本，无需真实视频、模型或 API 密钥。GitHub 在收到提交后才执行 CI，公开前的文件检查必须在本地完成。

## 注意

- 视频需要有英文字幕（人工或自动生成都可以）
- 某条字幕轨下载失败（如 HTTP 429 限流）不会中止整个流程，其余字幕轨和视频照常下载；如果一条英文字幕都没拿到，会自动改用 youtube-transcript-api 补抓（需 `uv tool install youtube-transcript-api`），`Subs:` 行会注明 `via youtube-transcript-api`。`--test-subs-fallback` 可以故意跳过 yt-dlp 的字幕来测试这条路径
- 重跑会复用已有双语工作稿。需要重译时用 `translate_srt.py -o` 另存新稿，保留人工校订
- 要手改字幕就改 `.en.bilingual.srt`，别改 `.en.srt`：yt-dlp 每次运行都会重新下载英文字幕
- 下载时优先原声标记，再按语言、分辨率和码率选流（`-S lang,res,tbr`）
- 视频可能是 VP9 或 AV1 编码，Windows 自带播放器可能需要装对应扩展；VLC、PotPlayer 可直接播放
- 请仅用于个人学习，遵守 YouTube 服务条款和视频版权

## License

[MIT](LICENSE)。本许可只针对本仓库的代码，不涉及你用它下载的视频内容。
