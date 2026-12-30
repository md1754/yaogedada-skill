# 要个大的工作法第三版（锁实测防漏跑硬门禁版）

基于上游第二版（commit `e18a61f`）优化，专门治两个真实问题：
1. **“为什么没执行”**：技能在模型层运行，Kimi 不会替技能硬拦工具调用；模型一旦把活自我豁免成“普通配置/存密钥”，或没匹配上技能简介，就不会跑门禁。第三版在技能内写死“禁止自我豁免”，并提供 `assets/会话设定补充段.txt` 把门禁写进全局会话设定指令层。
2. **第二版脚本仍能绕过的实测漏洞**（黑盒实测第二版 16 题仅过 6 题）：
   - 基线用实测命令后，`climb` 可偷换另一个简单 `--measure-cmd` 或纯手填 `--metrics`；`verify` 也能换命令 → 第三版锁死 `locked_measure_cmd` 并写入哈希链账本，偷换或手改 `state.json` 直接拒。
   - `measure_cmd` 指向的测试脚本本身没锁，可以改测试刷分 → 第三版自动把命令里的 `.py`/`.sh` 脚本纳入不可变保护，改动自动恢复并回滚。
   - `holdout --cmd` 可偷换水命令 → 第三版锁定 init 的 `holdout_cmd`。
   - `deliver` 只信历史 `best_verified` 标志，复核后代码/环境变坏也能交付 → 第三版 `deliver`（含 `--external`）**当场重跑锁定实测命令**。
   - `kind=skill` 纯手填指标（附证据文件后 `best_verified=True`）能交付 → 第三版强制 skill 类必须有锁定实测命令。

## 实测账本（用第二版 guard 跑第三版开发门禁）
- 账本目录运行时用 tmpfs（`/tmp/guard_v3_ledger`，避开 FUSE 快照目录重建竞态），基线 `guard_hard_passed` **6/16**（redline_issues 5）→ 第三版 **16/16**（redline_issues 0），`climb` 实测保留 1 次。
- 上游第二版 `selftest.py` 8 组自检在第三版上 **8/8** 全部兼容通过；自带 `scripts/hard_gate_test.py` 可独立复跑 16 道黑盒测试。
