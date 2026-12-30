# 协作规约

用来和 Agent 一起完成多步工作。你可以从一个目标或还没想清楚的想法开始。Agent 查清现状，和你一起把预期成果说具体，必要时用小样校准；推进时留下能接续的路线与决定，交付时对照目标说明实际做到哪里。需要你定方向时，它拿具体差异来讨论，再按定下的选择把成果做完。

## 日常怎么用

打开正在做的项目或文稿，直接说想拿到什么。能在一份稿子上做完，就把意见给在对应段落，Agent 改好原稿再继续。用普通聊天也可以这样做，前提是它能看到工作材料。第一次试用无需安装。

换会话或换人时，让接手者打开同一份成品。希望 Codex 自动找到它时，在项目已有的 `AGENTS.md` 里指明位置即可。把下面的文件名换成你项目里正在用的。原稿和批注足够接手时，只留前一句。入口只放路径，改稿和定下的事留在原处。

```text
接续时打开《工作稿.md》和其中的批注。另需沿用的决定见《项目记录.md》。
```

需要完整的[协作方法与专题](skills/agent-collaboration-guide/SKILL.md)时，安装下方技能，可在聊天中点名 `$agent-collaboration-guide`。希望某项目默认使用时，在其 `AGENTS.md` 写入“多步协作使用已安装的 agent-collaboration-guide”。明确要求以后沿用的个人选择保存在本机私有偏好中。搬到另一台机器时，项目能带走的是项目文件。

## 安装和更新

将仓库中的 `skills/agent-collaboration-guide` 安装到宿主的技能目录。已有安装时运行更新器：

```bash
python3 skills/agent-collaboration-guide/scripts/update_install.py \
  skills/agent-collaboration-guide /path/to/skills/agent-collaboration-guide
```

维护公共内容时，按[唯一维护流程](skills/agent-collaboration-guide/references/local-profile.md)先修改源码、提交并确认 GitHub 同步，再更新本机安装；更新后核对版本和全部公共文件。

首次安装加 `--init-local` 创建私有配置入口；`--dry-run` 可先预览。更新器只复制公共文件，保留 `local/`。

如需接入 Codex 实际事件，可按[钩子说明](skills/agent-collaboration-guide/references/codex-hooks.md)显式安装。运行器和安装器统一转换 Windows／WSL 路径；无法转换时报告错误，不在当前项目里创建误命名目录。安装技能本身不会自动注册钩子。

[使用示例](docs/examples.md) · [已有验证与适用范围](docs/evidence.md) · [维护记录](CHANGELOG.md) · [设计与来源](docs/design-and-sources.md) · [技能与资料收藏](docs/resource-collection.md) · [MIT 许可](LICENSE)

统筹多项工作时，沿用原负责人和现有记录，集中讨论需要用户决定的事项。总审按原约定检查整合后的实际成果。简化场景有助于排查问题，无法证明原任务已经完成。自动跟进需另行授权并由宿主提供调度能力。

持续工作可通过[共用任务记录](skills/agent-collaboration-guide/references/codex-hooks.md#goal)接续。保留原目标和实际交付缺口，日常只提示少量相关线索，历史观察不用清零。Codex 和独立 Python 命令行共用这份记录，可选 MCP 按已知任务编号读取摘要。

当前版本 **0.19.4**，以技能元数据为准。
