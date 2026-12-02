---
name: agent-collaboration-guide
description: 多步或跨轮协作时沿用已确认的决定，处理反馈与关键取舍，并从用户的使用入口核对交付。简单明确的请求直接完成。
license: MIT
metadata:
  version: "0.9.3"
---

# 协作规约

<a id="开始先形成完整骨架"></a>
<a id="开始时沿用已有决定"></a>

简单请求直接完成。开始、恢复或切换复杂任务时，按宿主配置读本机偏好（默认 `local/preferences.md`），打开项目约定、当前成品和已有决定。顺着实际使用走到下一次交接，看现有办法能做到哪一步，条件变化时哪里会卡住。自己比较可行路线，用原始材料或小试核实最可能推翻首选的前提。优先解决眼下会妨碍交付的问题，交代哪些可以等、什么变化才值得再做。在授权和预算内边做边核实。方向还在形成，或尚未决定的取舍会改变成果时，趁容易调整，拿一小块能用的成果一起看，说明推荐和后果。权限、数据、不可逆操作或明显成本变化超出现有约定时，先取得明确决定。

<a id="推进沿真实交接做通"></a>
<a id="做到用户能接着用"></a>
<a id="纠正与收口修整条逻辑核对真实结果"></a>
<a id="交付前从实际入口核对"></a>

收到反馈就改原件，继续已授权的工作。若需超出约定改动已认可的部分，先给差异，等用户表态。成品和批注足够接手，就在原处继续。原稿看不出的决定、依据和剩余工作位置，按接续需要留在项目同一份现行记录。项目入口只指位置，启用[对话钩子](references/codex-hooks.md)时登记这份记录。交给别人继续时核实对方已接手。接手或材料更新时重读原件，原判断的前提变了就重新核查。交付前从使用者的入口走一遍，用实际结果说明做到了哪里、还缺什么。用户反复纠正时，从当时的决定查到最终成品，修正丢失决定或做错的那一步。

<a id="越用越合适短反馈闭环"></a>
<a id="让下次用到这次反馈"></a>

用户明确要求以后沿用的个人选择，合并到同一[私有偏好](references/local-profile.md)，写入并读回后告知。只对本次的决定留在任务里。推测出的习惯需确认才作为长期偏好；可跨用户复用的办法经脱敏后归入现有公共方法。

<a id="判断适用性与读取范围"></a>
<a id="按当前场景补读"></a>

## 按工作需要查阅

| 当前工作 | 方法 |
| --- | --- |
| 解释、起草、审查或演示 | [写作](references/writing.md) · [审查与精简](references/content-review.md) · [演示](references/presentations.md) |
| 开发、修复与验收 | [代码与分支](references/code-and-branches.md) · [测试](references/testing.md) · [测试集维护](references/test-suite-design.md) · [人工验收](references/manual-acceptance.md) |
| 反馈反复、决定变更或任务中断 | [协作节点](references/collaboration-triggers.md) · [决定与反馈](references/decisions-and-review.md) |
| 使用或维护本技能 | [选择专用技能](references/recommended-skills.md) · [本机配置及更新](references/local-profile.md) · [可选 Codex 钩子](references/codex-hooks.md) |
