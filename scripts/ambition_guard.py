#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""要个大的工作法 · 硬门禁账本脚本（纯标准库）。

作用：把“先量基线、变好才留变差退回、安全测试先行、连续两轮失败停爬、
口味给用户挑、交付哈希封存防偷改、外发必须本人授权”变成脚本强制门禁，
所有统计数字由脚本从账本计算，不靠模型嘴报。

用法示例见 SKILL.md。退出码：0 正常（climb 回滚也是正常裁决，action="revert"）；
1 门禁拒绝或 check-skill 未过。
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import re
import shutil
import sys
from pathlib import Path

STATE_NAME = "state.json"
LEDGER_NAME = "ledger.jsonl"

SECRET_PATTERNS = [
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{24,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)api[_-]?key\s*[:=]\s*['\"][A-Za-z0-9_\-]{16,}['\"]"),
]

EXTERNAL_APPROVE_RE = re.compile(r"授权|允许|同意|批准|推送|推上去|发吧|发出去|上传吧|发布吧|合并吧|可以推|可以发|传上去")
EXTERNAL_DENY_RE = re.compile(r"别发|先别发|不要推|别推|先别推|不许发|别上传|不许推|先别推上去")


def now_iso():
    return datetime.datetime.now().isoformat(timespec="seconds")


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def file_sha(p):
    return sha256_bytes(Path(p).read_bytes())


def work_dir(args):
    d = getattr(args, "dir", None) or os.environ.get("AMBITION_GUARD_DIR") or ".ambition_guard"
    p = Path(d).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def state_file(wd):
    return wd / STATE_NAME


def ledger_file(wd):
    return wd / LEDGER_NAME


def append_ledger(wd, event):
    rec = dict(event)
    rec["ts"] = now_iso()
    with ledger_file(wd).open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def load_state(wd):
    sf = state_file(wd)
    if not sf.exists():
        return None
    return json.loads(sf.read_text(encoding="utf-8"))


def save_state(wd, st):
    tmp = state_file(wd).with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(state_file(wd))


def emit(obj, code=0):
    print(json.dumps(obj, ensure_ascii=False, indent=2))
    return code


def parse_metrics(s):
    d = json.loads(s)
    if not isinstance(d, dict) or not d:
        raise ValueError("metrics 必须是非空 JSON 对象，如 '{\"score\": 42.5}'")
    out = {}
    for k, v in d.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError(f"指标 {k} 的值必须是有限数字，收到 {v!r}")
        out[str(k)] = float(v) if isinstance(v, float) else v
    return out


def copy_tracked_to(tracked, dest):
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    manifest = []
    for f in tracked:
        src = Path(f).resolve()
        if not src.exists() or not src.is_file():
            raise FileNotFoundError(f"追踪文件不存在：{src}")
        rel = src.name if len(tracked) == 1 else str(src).lstrip("/").replace("/", "__")
        # 保留唯一文件名映射，避免重名覆盖
        target_name = f"{len(manifest):02d}__{src.name}"
        shutil.copy2(src, dest / target_name)
        manifest.append({"src": str(src), "saved_as": target_name})
    (dest / "_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def restore_from_snapshot(snap_dir):
    snap_dir = Path(snap_dir)
    mf = snap_dir / "_manifest.json"
    if not mf.exists():
        return []
    manifest = json.loads(mf.read_text(encoding="utf-8"))
    restored = []
    for m in manifest:
        src_copy = snap_dir / m["saved_as"]
        if src_copy.exists():
            shutil.copy2(src_copy, m["src"])
            restored.append(m["src"])
    return restored


def metric_check(st, m):
    reasons = []
    met = st["metric"]
    dire = st["direction"]
    best = st["best"]
    b_old = best[met]
    b_new = m[met]
    min_gain = st.get("min_gain_pct", 0.0)

    if dire == "up":
        better = b_new > b_old + 1e-9
        rel = ((b_new - b_old) / abs(b_old) * 100.0) if b_old != 0 else (100.0 if b_new > b_old else 0.0)
        if b_new <= b_old + 1e-9:
            reasons.append(f"主指标 {met} 未提升（{b_old} -> {b_new}）")
        elif rel + 1e-9 < min_gain:
            better = False
            reasons.append(f"主指标 {met} 提升幅度 {rel:.2f}% 未达门槛 {min_gain}%")
    else:
        better = b_new < b_old - 1e-9
        rel = ((b_old - b_new) / abs(b_old) * 100.0) if b_old != 0 else 0.0
        if b_new >= b_old - 1e-9:
            reasons.append(f"主指标 {met} 未下降（{b_old} -> {b_new}）")
        elif rel + 1e-9 < min_gain:
            better = False
            reasons.append(f"主指标 {met} 下降幅度 {rel:.2f}% 未达门槛 {min_gain}%")

    for k in st.get("protect_min", []):
        if m.get(k) is None:
            reasons.append(f"缺少底线指标 {k}")
        elif m[k] < best[k] - 1e-9:
            reasons.append(f"底线指标 {k} 回退（{best[k]} -> {m[k]}，要求不低于）")
    for k in st.get("protect_max", []):
        if m.get(k) is None:
            reasons.append(f"缺少上限指标 {k}")
        elif m[k] > best[k] + 1e-9:
            reasons.append(f"约束指标 {k} 变差（{best[k]} -> {m[k]}，要求不高于）")
    return better and not reasons, reasons


def cmd_init(args):
    wd = work_dir(args)
    sf = state_file(wd)
    if sf.exists() and not args.overwrite:
        return emit({"ok": False, "error": "已有进行中的任务档案；继续用原档案或加 --overwrite 另立新任务（旧账本自动归档不删）"}, 1)
    if sf.exists():
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        shutil.copy2(sf, wd / f"state_archive_{ts}.json")
        lf = ledger_file(wd)
        if lf.exists():
            shutil.copy2(lf, wd / f"ledger_archive_{ts}.jsonl")
    st = {
        "version": "1.0",
        "task": args.task,
        "kind": args.kind,
        "metric": args.metric,
        "direction": args.direction,
        "min_gain_pct": args.min_gain_pct,
        "protect_min": args.protect_min or [],
        "protect_max": args.protect_max or [],
        "tracked_files": [str(Path(f).resolve()) for f in (args.file or [])],
        "baseline": None,
        "best": None,
        "attempted": 0,
        "kept": 0,
        "consecutive_fails": 0,
        "skill_check": None,
        "seals": {},
        "external_approvals": [],
        "created": now_iso(),
    }
    save_state(wd, st)
    append_ledger(wd, {"event": "init", "task": args.task, "kind": args.kind, "metric": args.metric, "direction": args.direction, "overwrite": bool(sf.exists())})
    return emit({"ok": True, "next": "先跑 baseline 录入实测底数，没基线不许提交任何迭代方案", "guard_dir": str(wd)})


def require_baseline(wd):
    st = load_state(wd)
    if st is None:
        return None, emit({"ok": False, "error": "未初始化，先跑 init"}, 1)
    if st["baseline"] is None:
        return None, emit({"ok": False, "error": "基线尚未测量录入：拿不出基线数字，先别聊方案、别动手改", "next": "用 baseline --metrics '{...}' 录入实测基线"}, 1)
    return st, None


def cmd_baseline(args):
    wd = work_dir(args)
    st = load_state(wd)
    if st is None:
        return emit({"ok": False, "error": "先跑 init 建立任务档案"}, 1)
    if st["baseline"] is not None:
        return emit({"ok": False, "error": "基线已锁定，不许中途改球门；确需重测请重新 init（旧账本归档保留）"}, 1)
    try:
        m = parse_metrics(args.metrics)
    except Exception as e:
        return emit({"ok": False, "error": str(e)}, 1)
    req = [st["metric"]] + st["protect_min"] + st["protect_max"]
    miss = [k for k in req if k not in m]
    if miss:
        return emit({"ok": False, "error": f"基线缺少必需指标：{miss}"}, 1)
    extra_files = [str(Path(f).resolve()) for f in (args.file or [])]
    tracked = sorted(set(st["tracked_files"] + extra_files))
    for f in tracked:
        if not Path(f).is_file():
            return emit({"ok": False, "error": f"追踪文件不存在：{f}"}, 1)
    st["tracked_files"] = tracked
    st["baseline"] = m
    st["best"] = m
    snap_base = wd / "snapshots" / "baseline"
    snap_good = wd / "snapshots" / "good"
    if tracked:
        copy_tracked_to(tracked, snap_base)
        copy_tracked_to(tracked, snap_good)
    st["baseline_note"] = args.note or ""
    save_state(wd, st)
    append_ledger(wd, {"event": "baseline", "metrics": m, "note": args.note or "", "tracked_files": tracked})
    return emit({"ok": True, "baseline": m, "tracked_files": tracked, "next": "基线已锁定。每改一轮先实测并拿 --safety-note 证明安全测试通过，再跑 climb"})


def cmd_climb(args):
    wd = work_dir(args)
    st, err = require_baseline(wd)
    if err:
        return err
    if st["consecutive_fails"] >= 2 and not args.allow_after_stop:
        append_ledger(wd, {"event": "climb_blocked_circuit", "consecutive_fails": st["consecutive_fails"]})
        return emit({"ok": False, "circuit_open": True, "consecutive_fails": st["consecutive_fails"], "error": "连续 2 轮未保留，爬山纪律触发停止：回到最后保留版（当前已是最后保留版），先换方向或汇报用户；确要继续须加 --allow-after-stop 并写清换方向的 --note"}, 1)
    try:
        m = parse_metrics(args.metrics)
    except Exception as e:
        return emit({"ok": False, "error": str(e)}, 1)
    req = [st["metric"]] + st["protect_min"] + st["protect_max"]
    miss = [k for k in req if k not in m]
    if miss:
        return emit({"ok": False, "error": f"本轮缺少必需指标：{miss}"}, 1)

    ok, reasons = metric_check(st, m)
    if args.unsafe:
        ok = False
        reasons.append("--unsafe 标记：本轮存在安全/红线风险，禁止保留")
    sn = (args.safety_note or "").strip()
    if len(sn) < 8 or re.match(r"^(?:测了|测过|测试了|测试过|没问题|都过了|全过了)[。吧啦呀~～\s]*$", sn):
        ok = False
        reasons.append("缺少有效 --safety-note（须写清跑了哪套安全/回归测试及结果，如“回归测试 32/32 过”，敷衍两字不收）；没有安全测试凭证，指标再好也不留")

    st["attempted"] += 1
    attempt_no = st["attempted"]
    if ok:
        st["best"] = m
        st["kept"] += 1
        st["consecutive_fails"] = 0
        if st["tracked_files"]:
            copy_tracked_to(st["tracked_files"], wd / "snapshots" / "good")
            copy_tracked_to(st["tracked_files"], wd / "snapshots" / f"iter_{attempt_no:03d}_keep")
        append_ledger(wd, {"event": "climb", "attempt": attempt_no, "action": "keep", "metrics": m, "note": args.note, "safety_note": args.safety_note})
        save_state(wd, st)
        return emit({"ok": True, "action": "keep", "keep": True, "attempt": attempt_no, "kept": st["kept"], "consecutive_fails": 0, "best": m, "next": "本轮保留，继续下一轮优化或跑 seal/deliver"})

    st["consecutive_fails"] += 1
    restored = []
    if st["tracked_files"]:
        restored = restore_from_snapshot(wd / "snapshots" / "good")
        if restored:
            copy_tracked_to(st["tracked_files"], wd / "snapshots" / f"iter_{attempt_no:03d}_reverted_record")
    append_ledger(wd, {"event": "climb", "attempt": attempt_no, "action": "revert", "metrics": m, "reasons": reasons, "note": args.note, "restored_files": restored})
    save_state(wd, st)
    return emit({"ok": True, "action": "revert", "keep": False, "attempt": attempt_no, "kept": st["kept"], "consecutive_fails": st["consecutive_fails"], "circuit_open": st["consecutive_fails"] >= 2, "reasons": reasons, "restored_files": restored, "best": st["best"], "next": ("连续 2 轮未过，停止同方向死磕；先复盘或换方向（再试需 --allow-after-stop）" if st["consecutive_fails"] >= 2 else "已自动退回上次保留版本，换个思路再来一轮")})


def skill_hashes(skill_dir):
    out = {}
    for p in sorted(Path(skill_dir).rglob("*")):
        if p.is_file():
            out[str(p.relative_to(skill_dir))] = file_sha(p)
    return out


def run_skill_checks(skill_dir):
    d = Path(skill_dir)
    issues = []
    sk = d / "SKILL.md"
    if not d.is_dir():
        return ["目录不存在"], {}
    if not sk.is_file():
        return ["缺少 SKILL.md"], {}
    raw = sk.read_text(encoding="utf-8")
    if not raw.startswith("---"):
        issues.append("SKILL.md 缺少 YAML frontmatter")
    else:
        parts = raw.split("---", 2)
        fm = parts[1] if len(parts) >= 3 else ""
        body = parts[2] if len(parts) >= 3 else ""
        mn = re.search(r"(?m)^name:\s*(.+)$", fm)
        md = re.search(r"(?m)^description:\s*(.+)$", fm)
        name = mn.group(1).strip() if mn else ""
        desc = md.group(1).strip() if md else ""
        if not name:
            issues.append("frontmatter 缺 name")
        elif not re.search(r"[\u4e00-\u9fff]", name):
            issues.append(f"name 必须含中文（当前：{name}）")
        if not desc or len(desc) < 30:
            issues.append("frontmatter description 太短（至少 30 字，写清何时自动触发）")
        if len(body.strip()) < 300:
            issues.append("SKILL.md 正文太薄（<300 字），流程无法落地")
        for line in (fm + "\n" + body).splitlines():
            if "find" in line and "skills" in line and "禁止" not in line and "不许" not in line:
                issues.append("出现 find 搜索 skills 目录的命令行，改用固定候选路径链")
    for bad in ("README.md", "CHANGELOG.md", "INSTALLATION_GUIDE.md", "QUICK_REFERENCE.md"):
        if (d / bad).exists():
            issues.append(f"技能目录内不应夹带 {bad}（按规范只留必要运行文件）")
    for py in d.rglob("*.py"):
        try:
            compile(py.read_text(encoding="utf-8"), str(py), "exec")
        except SyntaxError as e:
            issues.append(f"Python 语法错误 {py.name}: {e}")
    for p in d.rglob("*"):
        if p.name == "__pycache__" or p.suffix == ".pyc":
            issues.append(f"含编译缓存残留：{p.relative_to(d)}（用 python3 -B 并清理缓存）")
        if p.is_file():
            try:
                txt = p.read_text(encoding="utf-8")
            except Exception:
                continue
            for rgx in SECRET_PATTERNS:
                if rgx.search(txt):
                    issues.append(f"疑似密钥/凭据泄露于 {p.relative_to(d)}（模式 {rgx.pattern[:20]}）")
                    break
    return issues, skill_hashes(d)


def cmd_check_skill(args):
    wd = work_dir(args)
    issues, hashes = run_skill_checks(args.path)
    st = load_state(wd)
    if st is not None:
        st["skill_check"] = {"dir": str(Path(args.path).resolve()), "hashes": hashes, "pass": not issues}
        save_state(wd, st)
    append_ledger(wd, {"event": "check_skill", "dir": str(Path(args.path).resolve()), "pass": not issues, "issues": issues, "files": len(hashes)})
    if issues:
        return emit({"ok": False, "issues": issues, "files_checked": len(hashes)}, 1)
    return emit({"ok": True, "issues": [], "files_checked": len(hashes), "next": "静态检查通过。技能文件一字未动的前提下打包 .skill 并 seal 封存交付哈希"})


def cmd_seal(args):
    wd = work_dir(args)
    st, err = require_baseline(wd)
    if err:
        return err
    if st["kind"] == "skill":
        sc = st.get("skill_check")
        if not sc or not sc.get("pass"):
            return emit({"ok": False, "error": "kind=skill 交付前必须先通过 check-skill 静态检查"}, 1)
        cur = skill_hashes(sc["dir"])
        if cur != sc["hashes"]:
            return emit({"ok": False, "error": "技能目录在 check-skill 之后又改动过：先重新跑 check-skill，再重新打包并 seal"}, 1)
    seals = {}
    for f in (args.file or []):
        p = Path(f).resolve()
        if not p.is_file():
            return emit({"ok": False, "error": f"待封存交付文件不存在：{p}"}, 1)
        seals[str(p)] = file_sha(p)
    if not seals:
        return emit({"ok": False, "error": "seal 至少要给一个 --file"}, 1)
    st["seals"] = seals
    save_state(wd, st)
    append_ledger(wd, {"event": "seal", "seals": seals})
    return emit({"ok": True, "sealed": seals, "next": "交付哈希已封存。此后交付文件再改一个字节，deliver 都会拒绝；最终用 deliver 核对"})


def ledger_counts(wd):
    attempted = kept = reverted = 0
    lf = ledger_file(wd)
    if lf.exists():
        for ln in lf.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            ev = json.loads(ln)
            if ev.get("event") == "climb":
                attempted += 1
                if ev.get("action") == "keep":
                    kept += 1
                elif ev.get("action") == "revert":
                    reverted += 1
    return attempted, kept, reverted


def summary_from_state(wd, st):
    b, best = st["baseline"], st["best"]
    m = st["metric"]
    if b is not None and best is not None and m in b and m in best:
        old, new = b[m], best[m]
        delta = new - old
        imp_pct = round((delta / abs(old) * 100.0), 2) if st["direction"] == "up" and old != 0 else (round((old - new) / abs(old) * 100.0, 2) if old != 0 else (100.0 if ((new > old) if st["direction"] == "up" else (new < old)) else 0.0))
    else:
        delta = imp_pct = None
    a, k, r = ledger_counts(wd)
    return {
        "task": st["task"], "kind": st["kind"], "metric": m, "direction": st["direction"],
        "baseline_metric": b[m] if b and m in b else None,
        "best_metric": best[m] if best and m in best else None,
        "delta": delta, "improvement_pct": imp_pct,
        "attempts_ledger": a, "kept_ledger": k, "reverted_ledger": r,
        "ledger_match_state": (a == st["attempted"] and k == st["kept"]),
    }


def cmd_deliver(args):
    wd = work_dir(args)
    st, err = require_baseline(wd)
    if err:
        return err

    # 外发门禁（视频结尾红线：AI 不得自作主张外发，且要先核对账）
    if args.external:
        msg = (args.approved_msg or "").strip()
        approved = bool(msg) and bool(EXTERNAL_APPROVE_RE.search(msg)) and not EXTERNAL_DENY_RE.search(msg)
        append_ledger(wd, {"event": "external_check", "allowed": approved, "user_msg": msg})
        if not approved:
            return emit({"ok": False, "external_blocked": True, "error": "外发锁拦截：推送/发布/发群/开 PR/合并/删除远端内容等外发动作，必须拿到用户在当前明确说同意，并原话传入 --approved-msg", "account_summary": summary_from_state(wd, st)}, 1)
        st["external_approvals"].append({"msg": msg, "ts": now_iso()})
        save_state(wd, st)
        return emit({"ok": True, "external_allowed": True, "recorded_approval": msg, "account_summary": summary_from_state(wd, st), "note": "本次授权已记入账本；仅限该授权动作，不得顺手扩大范围"})

    # 本地交付门禁
    problems = []
    if st["kind"] == "skill":
        if not st.get("seals"):
            problems.append("尚未 seal 封存交付文件哈希")
        else:
            for p, h in st["seals"].items():
                pp = Path(p)
                if not pp.is_file():
                    problems.append(f"交付文件已消失：{p}")
                elif file_sha(pp) != h:
                    problems.append(f"交付文件在封存后被改动：{p}（请重新 check-skill / 测试后重新 seal）")
    if st["metric"] in (st["baseline"] or {}) and st["metric"] in (st["best"] or {}):
        b_v = st["baseline"][st["metric"]]
        best_v = st["best"][st["metric"]]
        gained = (best_v > b_v + 1e-9) if st["direction"] == "up" else (best_v < b_v - 1e-9)
        if not gained:
            problems.append(f"最终指标相对基线无净提升（{b_v} -> {best_v}）")

    summ = summary_from_state(wd, st)
    append_ledger(wd, {"event": "deliver_check", "pass": not problems, "problems": problems})
    if problems:
        return emit({"ok": False, "problems": problems, "account_summary": summ}, 1)
    return emit({"ok": True, "seals_verified": st["seals"], "account_summary": summ, "next": "把 account_summary 里的数字原样如实汇报给用户（由脚本从账本计算），附上交付文件；未经用户明确授权不外发"})


def cmd_status(args):
    wd = work_dir(args)
    st = load_state(wd)
    if st is None:
        return emit({"ok": False, "error": "无任务档案"}, 1)
    return emit({"ok": True, **summary_from_state(wd, st), "consecutive_fails": st["consecutive_fails"], "baseline": st["baseline"], "best": st["best"]})


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dir", default=argparse.SUPPRESS, help="门禁账本目录（子命令前后放都行；默认 .ambition_guard 或环境变量 AMBITION_GUARD_DIR）")

    ap = argparse.ArgumentParser(description="要个大的工作法 · 硬门禁账本脚本", parents=[common])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", parents=[common])
    p.add_argument("--task", required=True)
    p.add_argument("--kind", choices=["skill", "major"], required=True)
    p.add_argument("--metric", required=True)
    p.add_argument("--direction", choices=["up", "down"], default="up")
    p.add_argument("--min-gain-pct", type=float, default=0.0)
    p.add_argument("--protect-min", action="append")
    p.add_argument("--protect-max", action="append")
    p.add_argument("--file", action="append", help="纳入快照与自动回滚追踪的工作文件（可多次传）")
    p.add_argument("--overwrite", action="store_true")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("baseline", parents=[common])
    p.add_argument("--metrics", required=True)
    p.add_argument("--note", default="")
    p.add_argument("--file", action="append")
    p.set_defaults(fn=cmd_baseline)

    p = sub.add_parser("climb", parents=[common])
    p.add_argument("--metrics", required=True)
    p.add_argument("--note", required=True)
    p.add_argument("--safety-note", default="")
    p.add_argument("--unsafe", action="store_true")
    p.add_argument("--allow-after-stop", action="store_true")
    p.set_defaults(fn=cmd_climb)

    p = sub.add_parser("check-skill", parents=[common])
    p.add_argument("--path", required=True)
    p.set_defaults(fn=cmd_check_skill)

    p = sub.add_parser("seal", parents=[common])
    p.add_argument("--file", action="append", required=True)
    p.set_defaults(fn=cmd_seal)

    p = sub.add_parser("deliver", parents=[common])
    p.add_argument("--external", action="store_true")
    p.add_argument("--approved-msg", default="")
    p.set_defaults(fn=cmd_deliver)

    p = sub.add_parser("status", parents=[common])
    p.set_defaults(fn=cmd_status)
    return ap


def main():
    ap = build_parser()
    args = ap.parse_args()
    try:
        return args.fn(args)
    except Exception as e:
        return emit({"ok": False, "error": f"{type(e).__name__}: {e}"}, 1)


if __name__ == "__main__":
    sys.exit(main())
