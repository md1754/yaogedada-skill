# 要个大的工作法（Kimi 自定义技能）

按 B 站卡普迪姆《你敢不敢跟 AI 要个大的？》（BV1Nm2MzKEvz）理论与配套 `nagi-studio/skills` 仓库 `prompts/ambition`（22 条提示词）制作的 Kimi 技能，并把流程做成**硬脚本门禁**来提高成功率。

## 自动调用场景（写进 SKILL.md frontmatter description）
1. **每次制作/编写/修改/改版/优化/打包任何技能**时自动调用。
2. **重大、复杂、困难、多步骤或高要求任务**（大型开发/重构、大幅优化、复杂调研、难缠 bug、长链路交付、高难度创作等）自动调用。

## 硬脚本门禁（`scripts/ambition_guard.py`，纯标准库）
- `init` / `baseline`：先量基线再动手，基线锁定不许中途改球门。
- `climb`：变好才 `keep` 并更新快照；没变/变差自动 `revert` 并把追踪文件从 `snapshots/good` 逐字节恢复；必须提供真实 `--safety-note`（敷衍短句直接拒）。
- 连续 2 轮未保留自动触发 `circuit_open` 熔断；换方向继续需显式 `--allow-after-stop` 并记账。
- `check-skill` / `seal` / `deliver`：技能静态检查（中文 name、禁 find、密钥扫描、脚本语法）→ 交付文件 sha256 封存（封存后偷改必拒）→ 交付汇报数字由脚本从账本计算（`account_summary`）。
- **外发锁**：`deliver --external` 必须传本人明确同意外发的原话 `--approved-msg`（含否定词也拦），对应视频结尾 AI 自作主张发出去还算错钱的红线。

## 本技能自身的构建（dogfooding）
构建本技能时就用它自己的脚本账本管理：R0 纯提示词草稿 `mechanism_score` 基线 **6/40** → 第 1 轮全量 SOP 保留到 **39/40** → 第 2 轮测试变体无净提升被脚本回滚并恢复上一版字节（回滚恢复 sha 逐字节一致已验证）→ 第 3 轮补复制即用命令模板保留到 **40/40**；`ambition_guard.py` 32 项真实子进程单元测试 32/32 通过。

## 文件
- `SKILL.md`：技能入口与硬门禁流程。
- `scripts/ambition_guard.py`：硬门禁账本脚本。
- `references/ambition-22-prompts.md`：22 条中文提示词与阶段映射（注明上游出处）。

安装包 zip 顶层目录为 `要个大的工作法/`。GitHub 仓库中的源码与交付 `.skill` 内字节 sha256 一致。
