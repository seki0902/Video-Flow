# Auto Video Editing - 自动化视频剪辑工作流

将参考视频自动拆解为结构数据，从素材库匹配候选画面，生成配音和预览视频，最终输出可编辑的剪映草稿。

## 适用场景

- 电商带货视频批量生产
- 营销推广视频混剪
- 素材混剪 Vlog
- 需要快速出样的视频项目

## 不适用场景

- 需要精细镜头语言的原创视频
- 复杂转场和特效
- 细腻情绪表达的叙事类视频

## 六阶段工作流

| 阶段 | 名称 | 核心任务 |
|------|------|----------|
| 0 | 环境检查 | FFmpeg、Python、剪映、依赖包 |
| 1 | 项目初始化 | 创建目录结构、生成 AGENTS.md |
| 2 | 参考视频拆解 | 镜头检测、关键帧提取、生成 recipe.json |
| 3 | 素材匹配 | 多维度评分、匹配素材、生成 matches.json |
| 4 | 配音生成 | 分段配音、真实时长更新、异常检测 |
| 5 | 预览渲染 | 生成预览视频、字幕、检查报告 |
| 6 | 剪映草稿 | 生成可编辑草稿、验证 |

## 快速开始

### 方式一：逐步执行

按 Stage 0 → 1 → 2 → 3 → 4 → 5 → 6 顺序，每步完成后确认再进入下一步。

### 方式二：交给 Codex

将 `SKILL.md` 全文交给 Codex，让它根据你的电脑环境整理成可重复调用的 Skill。

## 目录结构

```
auto-video-editing/
├── SKILL.md                              # 主文件
├── references/
│   ├── prompts/                          # 各阶段 Prompt
│   │   ├── 00-env-check.md
│   │   ├── 01-project-setup.md
│   │   ├── 02-reference-decompose.md
│   │   ├── 03-material-match.md
│   │   ├── 04-voice-gen.md
│   │   ├── 05-preview-render.md
│   │   └── 06-jianying-draft.md
│   └── workflow/
│       └── directory-structure.md
└── scripts/
    ├── shot_detect.py                    # 镜头检测
    ├── extract_features.py              # 特征提取
    └── material_match.py                 # 素材匹配
```

## 环境要求

- FFmpeg
- Python 3.8+
- opencv-python、numpy、pillow
- 剪映专业版（可选，用于生成草稿）

## 核心原则

> 宁可明确缺素材，也不要用错误素材制造「自动化完成」的假象。

- 生成 ≠ 合格：审核和微调永远不能省
- 速度不是目的：稳定可复用才是
- 边界要清晰：什么能自动化，什么必须人来判断

## License

MIT
