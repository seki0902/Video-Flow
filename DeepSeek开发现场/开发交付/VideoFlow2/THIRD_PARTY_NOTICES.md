# Third-party notices / 第三方源码与许可证

本项目遵循 Apache License 2.0（完整文本见 `THIRD_PARTY_LICENSES/Apache-2.0.txt`）。
以下上游源码仅通过其公开仓库/固定提交复用，**`技术参考/` 目录不是运行时依赖**，交付物中也未 import 该目录。

## 1. rea-video（主分析器）
- 上游：https://github.com/JuneYaooo/rea-video
- 固定提交：`951275620a906f2aa16bd071af1c50aecc89be0d`（LICENSE 第 190 行 Copyright 2026 JuneYaooo，Apache-2.0）
- 使用方式：作为固定版本的 Python 包安装（`requirements.txt` 中直接指向该提交的 GitHub archive），运行时由 `rea_bridge.py` 通过 `python -m rea_video decompose` 真实调用；读取它生成的 `breakdown.json` 的 `packaging.text_cues`、`style`、`anim_in/out`、`shots[].motion` 等实际字段。
- 改动/适配：未修改上游源码；`rea_bridge.py` 增加子进程调用、版本/提交校验、归一化框/秒/样式/运动字段校验和诊断；禁用 VLM/ASR/分轨等联网或重模型阶段。`local_pipeline.py` 复用其分类/样式/动画标签作为输入，但轨迹曲线来自本项目自己的逐帧跟踪。
- 声明：上游 LICENSE 保留在 `THIRD_PARTY_LICENSES/Apache-2.0.txt`，并在此列出。

## 2. video-subtitle-remover (VSR)
- 上游：https://github.com/YaoFANGUK/video-subtitle-remover
- 固定提交：`66241f64c1be5ea6673bb33d10862324258e97ad`（Apache-2.0）
- 使用方式：优先通过子进程调用用户本地配置的 VSR 源码目录（`conversion.vsr_root` / `VF2_VSR_ROOT`，`backend/main.py`）；未配置时使用本项目 `local_inpaint.py` 的 OpenCV Telea 本地补底。
- 复用/借鉴概念：其 `SubtitleDetect` 的采样帧率/AB 区间/连续区域掩码思路、`SubtitleRemover` 的帧级去字后再合并原音流程；未复制其模型权重，未把 `技术参考/` 当依赖。本地补底为独立实现。
- 声明：上游 LICENSE 为 Apache-2.0，完整文本保留在本目录。

## 3. capcut-mate / pyJianYingDraft
- capcut-mate：https://github.com/Hommy-master/capcut-mate 提交 `c2557cad9f8899f9be5e508b1881841a9494ab1f`（Apache-2.0），仅参考其文字/关键帧/坐标/裁剪封装约定；实际草稿写入使用本机 `pyJianYingDraft==0.3.1`。
- pyJianYingDraft：https://github.com/GuanYixuan/pyJianYingDraft 标签 `0.3.1`（提交 `1e228479dda361e312e85f6037002346cf6dca9a`），作为必需依赖由 pip 安装；通过 `DraftFolder` / `TrackType` / `TextStyle` / `TextBorder` / `TextBackground` / `TextSegment` / `KeyframeProperty` / `TextIntro` / `TextOutro` 写入独立文字轨、多段样式与关键帧。
- 改动：本项目 `draft.py` 在其输出的 `draft_content.json` 上写入真实多段样式（字体颜色、描边、字号、基础文字背景）和位置/缩放/旋转关键帧；未修改该库源码。

## 4. 其它参考
- auto-video-editing：仅参考其镜头阈值思路，未复制其提示词/说明文本，也未纳入运行时。
- video_subtitle_ocr：仅参考 ROI→全帧坐标回填概念（Apache-2.0）；未复制其代码，未用于混排字体验证。

## 5. 非第三方依赖的系统工具
- ffmpeg：通过 `imageio-ffmpeg` 或系统 ffmpeg 调用，用于视频编码、音轨提取/封装；许可证按其分发版本。
- RapidOCR / ONNX Runtime / OpenCV / numpy / Pillow 等由 `requirements.txt` 安装，遵循各自许可证。
