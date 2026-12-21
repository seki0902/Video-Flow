结论：我实际做了 18 次工具调用，其中网页搜索和 GitHub API 都成功了。这些 GitHub 查询没有凭证，但都成功返回，所以没有改用替代方法。最后一次仓库查询触发了限流（403），此前都没有问题。我没有登录、付费或上传，也没有下载任何演示工程。

核心发现：**在查到的其他产品里，没有任何一款核实到能从一条压平的中文 MP4 直接还原出国内的剪映专业版草稿，并保留字体、位置关键帧，同时去掉底片旧字。** 最接近的是 shuut（它输出的不是剪映草稿），其余都是“先拆解或先克隆、再按描述重新生成”的方案，而且多数是脚本生成类，不是成片逆向。

| 名字 | URL | 输入与输出 | 样例或主要缺口 |
|---|---|---|---|
| shuut Reverse Video | [shuut-mcp](https://mcprepository.com/shuut-ai/shuut-mcp) | 一条视频（文件或 TikTok、YouTube 链接）→ 可编辑的 shuut 分层工程，文字和颜色可改 | 第三方测试[自报](https://github.com/songshikang0111/awesome-REA-cases/blob/main/cases/shuut-reverse-video-hyperframes-clip-ssim-comparison.md) 4 分钟完成、SSIM 0.993；输出不是剪映草稿，没查到中文剪映样例 |
| rea-video | [github.com/JuneYaooo/rea-video](https://github.com/JuneYaooo/rea-video)，[cli.md](https://github.com/juneyaooo/rea-video/blob/951275620a906f2aa16bd071af1c50aecc89be0d/docs/cli.md) | 成片 → 逐镜头拆解报告和 VIDEO.md；另可配合 capsule-cinema 生成复刻计划 | 有 `capsule-draft` 命令，加 `--overlays` 可把字幕花字叠回；没查到它输出剪映草稿，**属于线索** |
| CapCut Mate 生态（hypit 协作） | [capcut-mate](https://github.com/hommy-master/capcut-mate)；[笔记](https://github.com/mcncarl/jianying-headless/blob/main/docs/HYPIT-COLLABORATION.md) | Hypit 成片加独立素材 → 剪映多轨草稿（文字可编辑） | 仓库文档写明：不是无损转换，也不是任意工程都能一键转换。有 50 秒案例，但验证情况只是自述，**属于线索** |
| Hypit | [github.com/hypit-ai/hypit](https://github.com/hypit-ai/hypit) | 参考视频 → 把画面、字幕、特效锚定在词上的可复用工作流 → 渲染变体 | 本质上是克隆式再创作，和“保留原文字的逆向工程”不同；网页文章[自称](https://www.uisdc.com/editing-ai-skills)有 31.8k 星，我没核实 |
| 鬼手剪辑 | [pconline 介绍](https://www.pconline.com.cn/ai/product/3363.html) | 视频 → 生成解说，并可导出剪映工程 | 是解说类用途，不是还原原稿；官网没查，**属于线索** |
| Jianying draft-toolkit | [github.com/BARK21021/jianying-draft-toolkit](https://github.com/BARK21021/jianying-draft-toolkit) | 加密草稿 → 解密出时间线；成片按台词间隙切片并做字幕对位校验 | 方向相反：输入是草稿，不是成片；规模很小，1 星 |

我没核实、只列作候选的：HyperFrames、OpenChatCut（见[优设文](https://www.uisdc.com/editing-ai-skills)），以及 EditAST（[Pranav-Conova-video-reverse-engineer](https://github.com/flaviomartil/Pranav-Conova-video-reverse-engineer)）。EditAST 的 README 自己写明只会重新渲染 MP4，不生成 CapCut 工程文件。