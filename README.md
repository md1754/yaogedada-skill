# 要个大的工作法第二版（Kimi 自定义技能）

按 B 站卡普迪姆《你敢不敢跟 AI 要个大的？》（BV1Nm2MzKEvz）理论、配套 22 条提示词与自我纠错/奖励作弊研究证据制作的提准工作法技能。

## 自动调用场景
1. 每次制作/编写/修改/改版/优化/打包任何技能时自动调用。
2. 重大、复杂、困难、多步骤、高要求或明确要求提高准确率/认真做到位的任务自动调用。

## 第二版提准硬门禁（`scripts/ambition_guard.py`，纯标准库）
- **实测录入**：`--measure-cmd` 由脚本亲自执行测量命令并解析 JSON 指标；手填指标与实测不一致拒收。
- **防刷分**：`--immutable-file` 锁定测试/评分文件，改动自动恢复并判本轮回滚；账本哈希链 + `deliver` 重放 climb 记录，手改 state 最优分必被拦。
- **外部新证据**：交付要求实测或证据文件凭证，纯手填指标须 `verify` 实测复核；保留后偷改文件也会被 `deliver` 拦截。
- **真回滚与真归档**：回滚先存失败候选到 `failed_snapshot` 再恢复快照并校验 sha256；`init --overwrite` 完整归档旧 state/ledger/snapshots，不串旧账。
- **结论对账与弃权**：`claim` 绑定证据文件并复查哈希；记忆/未证结论默认 `unverified`，须显式披露或补证。
- **留出盲测**：`--holdout-cmd` + `holdout`，跑完再改文件即失效。
- **打包一致与外发双锁**：`seal` 逐字节核对 zip 与 check-skill 目录一致、顶层目录等于中文 name；`deliver --external` 同时卡本人同意原话与本地门禁通过。

## 本版自身 dogfooding 实测
用独立黑盒子进程考题（32 道提准安全场景 + 16 道第一版回归场景）实测第一版：提准 6/32、回归 16/16；第二版提准 **32/32**、回归 **16/16**、包内 `selftest.py` **8/8**、账本 keep/verify 保留 2、回滚 0、`ledger_match_state: true`。全程用 `ambition_guard.py` 账本管理（`baseline` 与 `climb` 均用 `--measure-cmd` 实测）。

## 文件
- `SKILL.md`：入口与硬门禁流程（frontmatter name 为 `要个大的工作法第二版`）。
- `scripts/ambition_guard.py`：硬门禁账本脚本。
- `scripts/selftest.py`：装完可跑的 8 组核心自检。
- `references/ambition-22-prompts.md`：22 条提示词与阶段映射。
- `references/accuracy-literature.md`：提准文献与社区踩坑实例出处。

安装提示：安装包 zip 顶层目录为 `要个大的工作法第二版/`。因技能名已带中文版本后缀防平台缓存，安装第二版后可删除旧版「要个大的工作法」。GitHub 源码与交付 `.skill` 内对应文件字节 sha256 一致。
