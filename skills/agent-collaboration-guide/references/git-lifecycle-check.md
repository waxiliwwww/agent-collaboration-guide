# Git 收尾检查与合入提醒

`git branch` 干净与主工作树干净是两回事；删掉工作树也不会自动删除分支。
任务交付按[本任务登记](codex-hooks.md)核对临时资源。需要对仓库整体盘点时，运行本技能的 `scripts/check_git_cleanup.py`，以现场结果核对清单。
它只读 Git：不切换、不删除、不推送，不替人判断未合入内容是否应舍弃。

## 私有策略与检查

项目保留哪些长期分支、哪些旧工作目录需要保存，属于项目或个人选择，放在安装副本的 `local/` 或项目私有配置中，不写入公共技能。
策略明确绑定 Git common directory，避免用错仓库；例如：

```json
{
  "gitCommonDir": "/path/to/repository/.git",
  "keepBranches": ["main", "refactor/core"],
  "preservedWorktrees": {
    "/path/to/unfinished-materials": {
      "head": "0123456789abcdef0123456789abcdef01234567",
      "reason": "未提交的实验资料仍需保留，未授权删除文件"
    }
  }
}
```

```sh
python3 scripts/check_git_cleanup.py --repo /path/to/repository \
  --policy /path/to/private-policy.json --report /path/to/cleanup-result.json
```

退出码：`0` 表示这次资源检查通过；`1` 表示有未交代的本地分支、工作树或已变更的保留目录；`2` 表示策略或 Git 检查无法执行。
报告含检查时间、本次分支提交和工作树状态指纹，不能沿用旧报告证明当前状态。指纹覆盖所报告的资源和脏状态，不是工作目录逐文件内容校验。检查使用 `GIT_OPTIONAL_LOCKS=0`，避免只读核对顺带刷新 Git 索引。
有发现时继续处理或核实具体保留理由；不能只把所有遗留项加进保留名单，也不能用 `--advisory` 的成功退出码宣布收尾通过。

检查通过只证明清单内资源已经交代，不证明业务完成、测试通过或远端已合并。
永久工作树可以保留其他任务的未提交内容；没有登记的临时目录不会因处于 detached HEAD 就自动放行。
保留目录的 HEAD 推进、目录消失或不再登记为 Git 工作树后，原理由需重新核对，不按目录名永久豁免。登记路径还必须实际属于同一个仓库；目录被替换成别的仓库、落到上级仓库或无法读取时报告问题，不把旧登记当作现场事实。

## 可选的 Git 合入提醒

用户批准后，可在项目现有 `post-merge` 钩子中串接同一检查并传 `--advisory`，把提醒和报告留在合入发生时。
保留原有钩子与退出行为；已有钩子无法可靠串接时先说明，不覆盖，不重设整个 `core.hooksPath`。
解释器、技能脚本或策略不可用时明确提示检查未运行；不静默宣称资源已清。

合入时工作分支通常还在，因此提醒不阻断 Git，也不自动清理。
Git 钩子的提醒对应合入时点；日常任务交付核对本任务登记的资源。
提交和推送已有的代码检查继续保留，不能用资源检查替换它们。

## 验证

在技能目录运行：

```sh
python3 -m unittest discover -s scripts -p test_git_cleanup.py
```

用隔离 Git 仓库制造遗漏分支、未交代的 detached 工作树、错误策略和保留目录推进，检查必须识别；
脏文件、暂存内容和未合入提交须保持原样。
真实 `post-merge` 样例同时检查原钩子继续执行、提醒出现、合入不被改成自动删除。
