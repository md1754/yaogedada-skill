---
name: 要个大的工作法第二版
description: 按卡普迪姆《你敢不敢跟 AI 要个大的？》理论并用硬门禁脚本把大任务做深、做准的工作法（第二版提准版）。两类情况必须自动调用、无需用户点名：①每次制作、创建、编写、修改、改版、优化、打包任何技能（SKILL.md、.skill、技能包）时都自动触发；②遇到重大、复杂、困难、多步骤或高要求任务（大型开发/重构、性能或准确率大幅提升、复杂调研、难缠 bug 根因治理、长链路交付、高难度创作、用户说“要个大的/放大目标/爬山迭代/认真做到位/提高准确率”）也自动触发。靠 ambition_guard.py 卡实测基线、不可变测试防刷分、外部证据凭证、快照回滚、连续两轮失败停爬、结论绑证据对账、留出盲测、账本哈希重放、交付包逐字节封存和外发授权锁，不许只靠自觉走流程。
---

# 要个大的工作法第二版（提准硬门禁版）

核心理念（源自 B 站《你敢不敢跟 AI 要个大的？》BV1Nm2MzKEvz、配套 22 条提示词，以及提准研究证据）：
- **先量清楚再放大目标**：敢要 10 倍的前提是有可测基线；拿不出数字先别聊想法。
- **没有外部新证据的自我反思不算验证**：论文实测（ICLR 2024）表明，模型只靠自己脑内挑错改稿，有时会把对的改错；必须拿工具输出、测试日志、检索原文等新证据说话。
- **代理指标会被刷，不能只信分数**：模型可能改测试、特判测试输入或手填漂亮数字。所以测试文件锁死、指标由脚本亲测、交付前重放账本。
- **量不出来的口味交给人挑**：文风、配色、审美先做 3 个不同方向小样给用户选。
- **不知道就标未核实，不硬编**：评测奖励瞎猜会诱发幻觉；未证结论要么补证，要么交付时明说。
- **安全红线**：未经本人明确同意绝不外发（推送、发群、开 PR、合并、关 issue、删远端文件）。

详细文献出处与社区踩坑实例见 `references/accuracy-literature.md`；22 条原始提示词与阶段映射见 `references/ambition-22-prompts.md`。

## 0. 触发后第一件事：定位并运行硬门禁脚本（不许跳）

脚本纯 Python 标准库，**禁止用 `find` 搜 `/app/.user/skills` 或软链接目录**。每条 shell 先把路径赋给 `G`（下文统一写 `python3 -B "$G"`）：

```bash
G="/app/.user/skills/要个大的工作法第二版/scripts/ambition_guard.py"; [ -f "$G" ] || G="/mnt/portal-overlay/.user/skills/要个大的工作法第二版/scripts/ambition_guard.py"; [ -f "$G" ] || G="/mnt/agents/.user/skills/要个大的工作法第二版/scripts/ambition_guard.py"; [ -f "$G" ] || G="<刚解压或工作副本>/scripts/ambition_guard.py"; python3 -B "$G" --help >/dev/null
```

- 为本任务建**专用门禁目录** `D`（如 `work/.guard_<任务短名>`），所有子命令带 `--dir "$D"`。同一任务从 `init → baseline → climb/verify → check-skill/seal → deliver` 必须连续用同一个 `D`，不许换目录绕门禁。
- 若安装后要验证门禁脚本本身没坏，可跑 `python3 -B scripts/selftest.py`（自检 8 组核心机制）。

## 1. 阶段 0：目标、验收清单与易错反例（防瞎许愿与答非所问）

1. 用户没想清要什么时，用采访式提问把 4 件事问清：给谁用/给谁看、什么时候用、除了表面要求还想要什么、做成什么样算成功。**一次只问一个会改变设计的问题，并附上你最合理的猜测**。用户不在线时写出最合理的明确假设并标为待确认，不无限停工。
2. 用「要更深，不要更大」四问自查并写进工作笔记：①这行顶尖高手会做而用户没提的是什么；②最原始材料（原日志/原源码/一手数据/官方原文）在哪，别只吃二手摘要；③用什么具体工具方法；④**除了你我，拿什么证明结果是对的**。
3. 动手前在工作笔记列两张小清单（写在 `D` 目录外的普通笔记或直接在思考里逐项勾）：
   - **验收项清单**：把用户原话拆成可检查的条目，每条写明“用什么命令/看什么原文算过”。
   - **易错反例清单**：这类活最容易错在哪（编造不存在的 API/参数、数字单位抄错、只改了一个入口漏了别的入口、把模型记忆当已查事实、总结混入原文没有的内容）。
4. 胃口受限于当前模型一口能接住的量：吃不下就切两半，先交扎实的第一半，别为显得大而烂尾。

## 2. 阶段 1：实测基线、锁定测试文件与留出盲测

- `--metric` 选真实主指标（提准任务推荐 `accuracy_passed` / `first_pass_rate` 配 `up`，耗时任务 `latency_ms` 配 `down`）；`--protect-min` / `--protect-max` 锁不许退步的底线（如老测试通过数、违规红线数）。
- `--file` 传要改的工作文件（可多次传），门禁快照它们并在回滚时自动恢复。
- **`--immutable-file` 传测试文件、评分脚本、验收配置**（可多次传）：爬山中途谁改它们就算刷分，门禁自动恢复文件并判本轮 `revert`。
- 有隐藏/留出测试命令时用 `--holdout-cmd "<命令>"` 配好（不参与逐轮爬山反馈，交付前统一跑）。

**首选让脚本亲自跑测量命令录基线**：命令退出码为 0，且 stdout 最后一行（或整段）是 JSON 数字指标对象，如 `{"accuracy_passed":6,"legacy_passed":16,"redline_issues":0}`：

```bash
python3 -B "$G" --dir "$D" init --task "<任务名>" --kind skill --metric accuracy_passed --direction up --protect-min legacy_passed --protect-max redline_issues --immutable-file "<测试文件路径>" --file "<SKILL.md路径>" --file "<guard脚本路径>"
python3 -B "$G" --dir "$D" baseline --measure-cmd "<实测命令>" --note "<测量方法说明>"
```

没有可脚本化的命令时才手填：`baseline --metrics '{"score":50}' --note "<真实跑过的命令与输出摘要>"`。基线一旦锁定不许改球门。

## 3. 阶段 2：大扫除、外部新证据与独立复核

- **先大扫除再堆新功能**：按 `references/ambition-22-prompts.md` 第 6～9、15、19 条清假测试（永远不失败的、只测常量的）、死包装、重复逻辑；删前当“反方”找它有用的证据（查配置、入口、动态加载，不只搜 import）。
- **不稳测试先测基线失败率再修根因**，不靠多跑几次碰运气。每个修过的坑立刻写成回归测试。
- **每轮改前找外部新证据**：
  - 怀疑接口/命令/参数不存在 → 实际执行或读官方文档/源码确认（社区实测：模型写小众框架常一本正经编 API）。
  - 总结/改写长文 → 回原文定位原句核对，不凭“读过的印象”写结论。
  - 数值/代码结果 → 用独立脚本复算，不心算也不拿被测脚本自评当尺子。
- **对抗复核**：让挑错角色列问题，再开全新视角逐条用实测反驳，只留没被驳倒的。

## 4. 阶段 3：爬山迭代（脚本裁决保留/回滚）

每轮只做一个清晰主题的小改动，改完实测再裁决：

- **首选实测命令模式**（推荐，自动防手改数字；手填 `--metrics` 若与实测不一致直接拒收并回滚）：
  `python3 -B "$G" --dir "$D" climb --measure-cmd "<实测命令>" --note "<本轮具体改了什么>"`
- **手填指标模式**（无现成测量脚本时）：`--safety-note` 必须带具体测试数字（如 `回归测试 32/32 通过`，只写“测试全过了哈”会被拦），并尽量挂 `--evidence-file "<测试日志或报告文件路径>"`。纯手填无证据轮可供探索保留，但最终 `deliver` 前必须跑 `verify` 实测复核。

裁决规则：
- `action="keep"`：主指标按方向提升且达 `--min-gain-pct`、底线指标不破基线锁死上下限、安全凭证有效才保留，更新 `snapshots/good`。
- `action="revert"`：脚本已把追踪文件恢复到上次保留版并校验 sha256（看返回 `restore_verified: true`）；**失败候选原字节**另存在返回的 `failed_snapshot` 目录里，供复盘。读 `reasons` 换思路，别在半成品上接着叠。
- 返回 `action="reject"`（退出码 1）：缺必需指标或 JSON 解析失败，已恢复工作区到 good 快照，修正测量命令再跑。
- **连续 2 轮未保留**：`circuit_open: true` 拒绝盲爬。停下来复盘方向或单步大小；换方向重试须加 `--allow-after-stop` 并在 `--note` 写清换的方向（会记账）。
- 发现刷单一指标伤本质（古德哈特定律）：下一轮回滚，并补 `--protect-min` / `--protect-max` 约束指标或补 `--immutable-file`。

### 测完又改文件 / 需要复核时：跑 verify

`verify` 在当前磁盘文件上重跑实测命令（可省略 `--measure-cmd` 复用上次命令）：实测达标会更新保留快照与最优指标；若实测不如 `best`（比如保留后又改差了）会拒绝并退回 good 快照。`deliver` 也会直接核对追踪文件与 good 快照哈希是否一致。

## 5. 阶段 4：关键结论对账与留出盲测（防最后输出和证据脱节）

1. **关键结论 `claim` 绑证据**：最终交付里要写出的关键数字、事实、因果结论，逐条登记：
   - 有实测/原文/检索证据：`claim --text "<结论>" --source-type exec|doc|search --evidence "<证据文件路径>"`（证据文件须存在非空；交付时复查 sha256，证据被改就拦）。
   - 只是模型记忆/推断没核实：`claim --text "<未证内容>" --source-type memory`（自动标 `verified=false`），或用 `--unverified` 显式标未证。
   - 处理原则：能补证的先补证；实在补不了，交付时必须向用户明说哪几条未核实，并给 `deliver` 加 `--disclose-unverified`。不带 `--disclose-unverified` 时门禁对未证结论直接拦截。
   - 贴吧/搜索资料若是营销软文或水帖居多，直说“有效讨论少”，不编网友共识（详见 `references/accuracy-literature.md` 第 7 节实例）。
2. **留出盲测 `holdout`**：若 `init` 配了 `--holdout-cmd`，本地交付前跑 `python3 -B "$G" --dir "$D" holdout`。没跑、失败，或跑完又改了追踪文件，`deliver` 都拒绝。

## 6. 阶段 5：口味给用户挑、真账本核对与哈希封存

1. **主观口味**：涉及文风、配色、审美、难量化取舍时，先做 3 个明显不同方向的小样给用户挑（底线脚本检查照跑）；挑中后一次做完。
2. **交付前门禁顺序（不能乱）**：
   - 先确保当前文件状态达标（改过就 `climb` 或 `verify`），技能类跑：
     `python3 -B "$G" --dir "$D" check-skill --path "<技能目录>"`
     第二版新增检查：frontmatter 完整、`name` 含中文、`description` ≥30 字、正文厚度、禁 find 搜目录、**SKILL.md 引用的 `scripts/`、`references/` 相对文件确实存在**、无 README/CHANGELOG、`__pycache__`、密钥残留。
   - 用 Python `zipfile` 打包 `.skill`：顶层目录名必须等于 frontmatter 的 `name`（第二版中文名 `要个大的工作法第二版`），只放必要运行文件，测 `testzip()`。
   - 封存：
     `python3 -B "$G" --dir "$D" seal --file "<产物.skill路径>"`
     第二版 `seal` 会强制核对 zip 未损坏、无越界路径、**顶层目录等于技能 name、包内每个文件 sha256 与 check-skill 时目录逐字节一致**（货不对板直接拒）。封存后改交付文件必被拦。
   - 对账交付：
     `python3 -B "$G" --dir "$D" deliver`（有已披露的未证结论时加 `--disclose-unverified`）
     `deliver` 会检查账本哈希链完整并重放所有 `climb` 记录核对 `state.json` 的基线/最优/次数，且要求 `best_verified=true`、追踪文件未在保留后再改、结论证据未漂移、留出测试通过且新鲜。**通过后返回的 `account_summary` 数字原样如实引用给用户**；脚本拒绝就不许交差。
3. **外发双锁（不可绕过）**：任何 `git push`、开/合并 PR、关/删 issue、发群/邮件、发布上线前：
   `python3 -B "$G" --dir "$D" deliver --external --approved-msg "<用户明确同意外发的原话>"`
   - 否定/暂缓词（如“先别发”“不要推”“不准推送”“禁止合并”“不需要上传”）一律拦截，退出码 1。
   - **本地交付门禁没过，即使有同意原话也不许外发**。用户授权一次只覆盖那一次动作。长期自动备份规矩（如用户已明确要求每次技能改版自动备份 GitHub）可将其授权原话传入 `--approved-msg` 记账，推送后核对远端文件 sha。
   - 参考提示词里自带自动开 PR/关 issue/合并的条目一律降级为“只出清单和建议”。

## 7. 什么时候别把小事搞成大工程

- 只问一句话、闲聊、改两行文案、简单计算，或用户明确说“简单弄一下/别折腾”时不触发本技能。
- 属于两类必触发场景（做/改/打包技能，或重大困难任务）就完整走脚本闭环；普通快改按阶段 1→2→3→6 走，不必硬凑 6 轮爬山。

## 附：命令速查（尖括号替换为真实值）

- 建档案（通用大任务，主指标准确率上升）：
  `python3 -B "$G" --dir "$D" init --task "<名>" --kind major --metric accuracy_passed --direction up --protect-min legacy_passed --file "<文件>" --immutable-file "<测试文件>" --holdout-cmd "<留出测试命令>"`
- 基线：`python3 -B "$G" --dir "$D" baseline --measure-cmd "<输出JSON指标的命令>"`
- 爬山：`python3 -B "$G" --dir "$D" climb --measure-cmd "<命令>" --note "<改动说明>"`
- 复核：`python3 -B "$G" --dir "$D" verify --measure-cmd "<命令>"`
- 结论：`python3 -B "$G" --dir "$D" claim --text "<结论>" --source-type exec --evidence "<证据文件>"`
- 留出盲测：`python3 -B "$G" --dir "$D" holdout`
- 技能收尾：`check-skill` → 打包 → `seal` → `deliver`（均加 `--dir "$D"`，交付文件用 `--path` 或 `--file` 按上述模板传）
