---
name: bilingual-sub
description: 给 YouTube 英语原声视频做简中和英文字幕，或接着校审、导出分轨、处理确认过的剪辑与硬字幕。已选候选要搬到 B 站时可准备投稿简报。只要文字稿或总结用 youtube-transcripts，已有成片只写投稿包用 bilibili-post。
---

# YouTube 中英双语字幕

默认交付原声 MP4、简体中文 SRT、英语 SRT。两份字幕是独立文件。只有用户明确要烧录、硬字幕或字幕常显，才另做烧录版。只要下载就限定在下载环节，不启动翻译或投稿。

## 从哪一步开始

| 已有材料或要求 | 下一步 |
| --- | --- |
| 已选候选或直接给出 URL | 核对原片和用户要的范围，带上已核实的背景生成工作稿。链接的 `t=` 只是播放起点，命令处理整条视频，不能当作节选 |
| 已有视频和双语工作稿 | 核对视频、工作稿和审查报告是否同一版本。接着审查或直接本地导出，不重新下载 |
| 已有剪辑版 | 核对实际保留区间与剪后工作稿，用 `--resume "<标题>_cut.mp4" --cut`。不能拿原片字幕或原片音频补剪辑版 |
| 只校对已有字幕 | 只执行要求的审查或修订。单独的英文 SRT 可用 `python ./translate_srt.py "<输入.srt>" -o "<新工作稿.srt>" --engine deepseek`。没有视频时不声称验过音轨 |
| 同时做 B 站投稿 | 字幕流程加 `--post`，用最终时间轴刷新简报后再交接。仅生成简报不会写投稿包或发布 |

## 首次生成

从本项目的 `bilingual-sub` 实体目录执行。Windows 的 `bash.exe` 可能指向 WSL。PowerShell 中按 Git 安装位置启动 Git Bash，参数分开传，URL 和含空格的路径各占一个参数。

```powershell
$gitBash = Join-Path (Split-Path (Split-Path (Get-Command git.exe).Source)) 'bin/bash.exe'
& $gitBash ./bilingual_sub.sh "<原始 YouTube URL>" --engine deepseek --context "<已核实的人物、节目、主题或术语>"
```

已在 Git Bash 时直接用 `./bilingual_sub.sh` 和相同参数。没有背景就省去 `--context`。素材根目录取本机 `.output-dir` 的首行，未配置时使用脚本上两级目录，可用 `--out-dir "<根目录>"` 改写。长任务等到进程退出，检查退出码和输出。

- 本机翻译偏好是显式传 `--engine deepseek`。未指定引擎且缺该 key 时可改用 `--engine google` 并告知用户。用户指定的引擎按原要求使用，失败时说明原因。另支持 `deepl`、`microsoft`、`yandex`、`claude`、`openai`。`--model` 和 `--context` 用于大模型。密钥由环境或本地 `.env` 提供，不回显。
- `Subs:` 优先人工英文，其次 `en-orig`。只拿到自动 `en` 等轨时可能有机翻，核对原声并保留警告。出现 `via youtube-transcript-api` 说明启用了补抓。人工轨默认关闭重分句，自动轨默认 `--reseg auto`，有标点的滚动字幕按句重分，无标点的裁开重叠。`on` 强制重分，`off` 做基础清理。
- 以 `Folder:` 和实际文件为准，核对 `.info.json` 的视频 ID 与链接。新稿在 `review/<标题>.en.bilingual.srt`，旧稿兼容根目录的 `.en.bilingual.srt` 或 `.en-orig.bilingual.srt`。修改工作稿，保留下载的英文轨和用户改稿。URL 重跑会复用已存在的工作稿，换引擎、背景或分句参数也不会重译。明确要求重译时另存新稿，核对后再替换。
- 翻译模型漏行、编号重复或返回空值时，脚本会带上相邻台词补译一次。仍缺失时按 `Translation failed` 的条号检查原文和模型响应。失败不会替换已有工作稿。
- `Selected audio:` 是下载时的选择。实际验收由 FFmpeg 的 Whisper 滤镜在开头和中段各抽查约 15 秒，首次需要约 78 MB 模型。URL 模式检出错轨会补取英文原声并复查。音轨失败、缺少对白或字幕不完整时，按具体错误定位，保留已有成果，不报成片通过。

## 审查、修订与剪辑

1. 每次制作字幕都做[字幕审查](reviewers/subtitle-review.md)。烧录或投稿时同时做[广告审查](reviewers/ad-review.md)。各派一个独立、无主对话历史的子代理，用文件中「任务」以下的内容替换路径和标题，提供真实文件路径，不带预设结论。两者只出报告。无法委派时按相同规程分开复核并标明实际覆盖。校审后的导出不用重复启动同一轮审查。
2. 按 `review/字幕审查.md` 的条号、时间和依据复核。修完有据的必改项，建议按上下文取舍，存疑处保留并说明。逐条保持首行英文、后续行中文。改后运行 `python ./autocaps.py "<双语工作稿.srt>" --check --bilingual`。输出的每类问题都要核查，纯专名等误报可说明理由。未解决的漏译、错位或必改项会阻止烧录。
3. 按 `review/广告审查.md` 列出必剪、建议剪的原片区间与依据。两类都由用户决定。已有明确决定就按其范围执行。无须剪辑时跳过剪辑命令，有待决定的片段时先交付已完成的分轨与清单，暂缓相关剪辑和烧录。
4. 剪前用下列第一条命令预览 `Keeping:`。VP9、AV1 支持智能剪，H.264、HEVC 等会退到关键帧复制，可能多删正片。若超出同意范围，先解决切点差异。确认后才运行第二条，对原片执行一次合并后的清单。检查接缝、末尾和剪后工作稿，避免跨切点字幕残留。

```powershell
python ./cut.py "<原片.mp4>" --remove "<起点-终点, 起点-终点>" --dry-run
python ./cut.py "<原片.mp4>" --remove "<用户确认的清单>"
```

## 本地导出与验收

修订后、剪后或追加烧录时，按时间轴选一条命令。用户要烧录才加 `--burn`，要投稿才加 `--post`。这两步可以合并到同一次导出。

```powershell
& $gitBash ./bilingual_sub.sh --resume "<视频文件夹>/<标题>.mp4"
& $gitBash ./bilingual_sub.sh --resume "<视频文件夹>/<标题>_cut.mp4" --cut
```

`--resume` 只用指定视频、对应工作稿和本地缓存的模型，复查音轨后重新导出单语文件，不联网、不重译。缺工作稿、模型或音轨不符时中止。原片标题恰好以 `_cut` 结尾也按原片处理，剪辑版必须显式传 `--cut`。

| 时间轴 | 视频 | 双语工作稿后缀 | 中文、英文上传轨后缀 | 另加烧录 |
| --- | --- | --- | --- | --- |
| 原片 | `.mp4` | `.en.bilingual.srt` | `.zh-Hans.srt`、`.en.cleaned.srt` | `_burned.mp4` |
| 剪后 | `_cut.mp4` | `.en.bilingual.cut.srt` | `.zh-Hans.cut.srt`、`.en.cleaned.cut.srt` | `_cut_burned.mp4` |

- 核对 `Done:`、`Chinese SRT:`、`English SRT:` 对应的实际文件，确认分轨条数和时间码一致，烧录版再看画面可读性。汇报视频和分轨路径、实际字幕来源与分句结果、音轨抽查、修改数、存疑项、广告决定及警告。复用旧稿时不虚构本轮没有的 `reseg:` 或下载日志。
- `Done:` 在简报步骤之前。要求投稿时另查 `brief:`、`transcript:` 与 `bili/brief.md`、`bili/transcript.txt` 的视频、时间轴和字幕。若 `Done:` 后报简报失败并退出 2，保留已验收视频，仅重跑 `python -X utf8 ../bilibili-post/scripts/bili_brief.py "<对应视频.mp4>"`，剪后加 `--cut`。用户只要简报时到此为止。
- 把实际视频目录、对应视频和两份 SRT、报告及剪辑决定交给[投稿流程](../bilibili-post/SKILL.md)。按该流程先读账号定位和认可样本，剪后按成片重算章节文本和 `bili/章节.txt`，不把审查记录或时间轴放进简介。沿用投稿交付顺序，字幕审查摘要附在最后。
