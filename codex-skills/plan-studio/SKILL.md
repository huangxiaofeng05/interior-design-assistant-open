---
name: plan-studio
description: 在任意本机 Codex 项目对话中使用「室内设计助理」。适用于把当前工作区的底图和需求交给现有 Agent、查看或修改其方案、生成草图，以及下载经 AutoCAD 复核的 DWG。
---

# 室内设计助理

当前工作区根目录有《室内设计助理知识库.md》时，先按其中的项目执行约定核对入口、版本和确认范围；涉及尺寸时连同课程条目的单位、测量基准和待核说明一起使用。

调用本机工作台的项目 API。使用此技能目录下的 `scripts/studio.py`，通过当前 Windows 用户的 Codex 配套 Python 执行。保留当前工作目录，使用户提到的相对文件名始终属于当前工作区。

```powershell
$py = "$env:USERPROFILE\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
$client = "$env:USERPROFILE\.codex\skills\plan-studio\scripts\studio.py"
& $py -X utf8 -B $client status
```

服务未运行时，使用本机现有启动器 `D:\ChatGPT\Agent\启动绘图工作台.cmd`，再检查 status。首次用 `login` 打开独立的 Edge 窗口，让用户自己登录或注册工作台账号；密码不进对话。这个登录在同一 Windows 用户的项目会话之间复用。若另一个会话正使用此客户端，等待其完成后再试。

根据用户当前需求选择命令，具体参数见 `--help`。

- `projects` 列出该账号的项目。仅延续用户指定的项目，不根据另一场对话的历史猜测目标。要新建时用 `create "项目名称" --brief "设计需求"`。
- `show ID` 获取当前数据与 rev；`upload ID REV base|reference|sketch 文件路径` 将明确指定的文件传给该项目，并返回新版本。
- `action ID REV recognize|auto_zone|plan|revise|select|sketch|approve_sketch|check|cad` 运行对应阶段。revise 加 `--feedback "意见"`，select 加 `--selection 方案ID`。每步使用刚读回的版本；异步提交后用 show 取状态，任务仍运行时等待，不重复提交。模型处理会使用已上传的项目资料。
- 向用户展示候选方案或草图，依据实际选择提交 select、approve_sketch 和 cad。自动分区建议、尺寸校准、精细圈画和需要逐项核对的删除操作，可打开 `http://127.0.0.1:8765/#project=ID` 在网页确认，然后再取当前版本。浏览器和技能使用同一工作台账号才能看到同一项目。
- `download ID sketch|cad|bundle 输出路径` 取回当前版本成果；将其写到用户指定的工作区位置。未生成、未核验或只完成概念草图时，应报告实际阶段。
