# 协作规约

用来和 Agent 一起完成多步工作。你决定要达成什么、有哪些限制。Agent 沿用已确认的决定，独立处理日常细节，拿需要你判断的取舍来讨论，最后让你看见实际成果。

## 日常怎么用

在已设为默认的环境中，直接说要做的事。临时使用时，可以说“按协作规约，帮我把这份手册改到新人能照着操作”。

例如，你说“这里给一段能直接运行的命令”。Agent 应改好这一段，同时检查手册里其他类似步骤。这项修改跟着本次手册走。你说“以后给我的现场手册都这样写”，Agent 就更新你的私有偏好；下一次编写现场手册时直接沿用。

长任务恢复时，Agent 读取任务留下的决定与未完成事项。完成时从读者真正打开的手册检查命令、输出与下一步，告诉你实际验证了什么。需要写文档、开发或测试时，才打开[对应的场景方法](skills/agent-collaboration-guide/SKILL.md)。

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

当前版本 **0.9.2**，以技能元数据为准。
