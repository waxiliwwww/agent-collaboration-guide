# Codex 实际对话钩子

用户明确要求安装时才采用。脚本、配置注册器归公开技能；个人偏好、项目资源策略、会话状态和信任记录留本机。不是只在提示词中列出“该检查什么”，而是在 Codex 的相应事件运行 `scripts/codex_hooks.py`。

## 何时运行

| 事件 | 实际动作 |
| --- | --- |
| SessionStart | 读取配置指定的已确认选择，以及当前目录或本会话登记的任务记录；恢复和压缩后也重新带入 |
| UserPromptSubmit | 首次补读全部来源，后续只带入有变化的偏好文件或任务记录。技能入口或关注的专题变化时提示按需重读 |
| PreToolUse | 对文件工具明确给出的源、目标路径核对本会话登记目录、实际仓库身份和分支；不匹配时拒绝该次文件操作 |
| PostToolUse | 检查当前任务 outputs 下新生成或改变的文件，以及文件工具明确生成的交付文件；HTML／Markdown检查可识别的本机引用，外部资源只说明离线使用未知 |
| Stop | 检查最后回复中的本机文件／目录链接，对本会话登记的相关项目运行已有资源检查；具体缺失交付或本任务明确标记的未交代资源可请求一次补做 |

Stop 同一轮最多请求补做一次；`stop_hook_active` 已为真时不再追加。检查故障和其他任务的资源只报告未确认，不假装通过，不靠待办勾选决定完成，不自动删除或运行全量测试。脚本不调用模型服务；补做本身仍占正常 Codex 用量。不能收回已显示的最终回复。

## 本机配置与注册

先确认宿主支持这些事件。配置示意：

```json
{
  "contextFiles": ["/private/path/preferences.md"],
  "watchFiles": ["/private/path/project-preferences.md"],
  "stateDir": "/private/path/hook-state",
  "wslDistribution": "configured-distribution",
  "resourceChecks": [
    {
      "repository": "/path/to/repository",
      "gitCommonDir": "/path/to/repository/.git",
      "command": ["python3", "/installed-skill/scripts/check_git_cleanup.py", "--repo", "/path/to/repository", "--policy", "/private/path/project-resources.json"],
      "timeoutSeconds": 10
    }
  ]
}
```

资源检查命令为参数数组，不拼接成 shell 命令。只配置已采用资源清单的项目，不能让无关任务的遗留项阻断当前任务。Windows 执行 WSL 项目检查时可配置 `wsl.exe` 参数数组；脚本查询该仓库身份时按 UNC 中的发行版调用 WSL Git，不使用 Windows Git猜测 Linux 元数据。

```sh
python scripts/install_codex_hooks.py --codex-home /path/to/codex-home \
  --skill /path/to/installed-skill --policy /private/path/hook-policy.json --dry-run
```

核对命令、读取的私有文件、检查范围后，去掉 `--dry-run` 注册。注册器保留其他钩子，重复运行不重复添加同一命令；不替用户修改原有通知、模型或权限配置。按宿主正常的钩子审阅与信任流程，只信任这次安装的准确命令定义，不绕过信任检查，也不把用户钩子伪装为系统策略。安装前备份配置，升级后核对命令身份与信任状态。

修改任务目录之外前，在已确认任务范围内登记实际目录。SessionStart 会提供带本会话编号的确切命令：

```sh
python scripts/codex_hooks.py --policy /private/path/hook-policy.json bind \
  --session SESSION_ID --root /actual/task-worktree --task-record /existing/current-task.md
```

登记从现场读取仓库与分支；普通提交不会使登记过期，切换分支或更换仓库后必须先核对再更新登记。仅本任务创建的临时资源才可加 `--owned`。登记不扩大用户授权，不证明目录内所有改动属于本任务，也不替代已有取舍确认。

任务记录优先使用 `--task-record` 指定的现行文件，位置和文件名可沿用项目原约定。重登同一目录会保留已登记的记录。未登记时，只检查当前目录 `work/` 下的 `task.md`、`task-state.md`、`task-record.md` 和 `task-notes.md`，解析链接后的实际路径仍须位于当前工作目录内。只有一份时自动回读，多份时列出路径，由 Agent 核对现行依据后登记。外部文档须显式登记。已登记文件缺失时报告原位置，不选另一份替代。

偏好按文件检测变化，任务记录独立检测。一处清空、移除或不可读时，提示替换此前从该处带入的资料，继续传递其他有效来源。用户在对话中给出的授权和决定仍按其最新意思执行。

不超过 6,000 字符的记录完整带入，更长记录带入开头和末尾各 3,000 字符并注明省略及原路径，全文变化都会触发刷新。Agent 仍须读取节选未覆盖的相关要求。登记多份记录时优先当前目录所属的最具体登记，无法确定时列路径供核对。`SKILL.md` 默认监测变化，`watchFiles` 可列出需要关注的专题，只有指导文件变化时只发送变化路径，相关任务再读正文。

## 覆盖边界与验证

Bash 的明确工作目录若发生仓库或分支变化，只追加现场提示，不阻断诊断和登记修正；不分析任意脚本内部的所有写入。因此这不是完整安全沙箱。文件内容正确、二进制文档可渲染、页面交互正常、自然语言是否容易理解，仍需相应验证，不能凭文件存在宣布全部通过。HTML检查覆盖显式 src／href 和本页锚点，不代替浏览器运行，也不递归审计所有CSS、脚本与动态资源。

运行脚本和安装器共用路径转换函数；配置、状态目录、安装目录与已登记路径统一先转换到当前运行环境。WSL 使用 `wslpath` 解析 Windows 盘符路径；同一发行版的 WSL UNC 路径映射回 Linux 路径。缺少转换器、盘符相对路径、其他发行版或无法映射的网络路径会明确报告错误，不降级为当前项目下的相对路径，也不创建错误状态目录。Windows／WSL 交替运行时，保存的登记路径也按当前环境转换。

状态按会话编号散列到独立文件，更新时加跨进程锁；不保存完整工具参数、用户消息和模型请求。任务记录按配置和当前目录读取，不扫描其他聊天。规则变化后的效果仍需真实任务观察，不静默添加语义审阅模型或费用。

在技能目录运行 `python -m unittest discover -s scripts -p 'test_*hooks.py'`。除脚本反例外，接入验收应通过宿主实际事件验证：目录外写入未发生、坏链接反馈被消费、修正后能继续、结束时真实运行资源检查，以及补做有界。仅直接调用脚本不证明宿主已加载和信任。禁用可在 Codex `/hooks` 中只停用本套处理器，不清除其他钩子或原有通知。
