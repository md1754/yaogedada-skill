#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""要个大的工作法第三版 · 锁实测防漏跑硬门禁账本脚本（纯标准库）。

相对首版重点提高结果准确率、防自欺与防刷分：
1. 测量可实证：--measure-cmd 由脚本亲自跑并读 JSON，手填指标与实测冲突直接拦；
   保留轮须有实测命令或 --evidence-file 证据文件才可直接交付，交付前核对追踪文件与保留快照一致。
2. 防刷分：--immutable-file 锁定测试/评分文件，改动即恢复并判本轮失败；可选 --holdout-cmd 留出验证，交付前必须通过且文件未再变。
3. 真账本：账本逐条带哈希链，deliver 重放 climb 记录核对 best/次数/基线；回滚先存失败候选再恢复快照并验 sha256。
4. 打包一致：check-skill 查相对引用文件存在；kind=skill 的 seal 必须核对 zip 完整、顶层目录等于技能中文 name、成员哈希与已检查目录逐一一致。
5. 结论对账：claim 把关键结论绑到证据文件；记忆/未证结论默认 unverified，deliver 须显式 --disclose-unverified 披露才放行。
6. 外发双锁：先验本人同意原话（强化否定词识别），再过本地交付门禁，本地有漏子即使有授权也不发。

退出码：0 正常（climb 回滚属正常裁决 action="revert"）；1 门禁拒绝或检查未过。
"""
import argparse
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import shlex
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile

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
EXTERNAL_DENY_RE = re.compile(
    r"(?:不要|别|先别|不准|不许|禁止|无需|不需要|切勿)[^。，,！!]{0,8}(?:推送|推|上传|发布|发|合并|开\s*PR|关闭|关|删除)"
)
FILLER_NOTE_RE = re.compile(r"^(?:测试全过|测试全通过了|测试通过|测试过了|测了|测过|没问题|都过了|全过了)[。吧啦呀~～哈放心呢\s]*$")
REF_PATH_RE = re.compile(r"(?<![\w./-])((?:scripts|references|assets)/[^\s`\"'<>（）()，。；：、]+)")


def now_iso():
    return datetime.datetime.now().isoformat(timespec="seconds")


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def file_sha(p):
    return sha256_bytes(Path(p).read_bytes())


def canon_sha(obj):
    s = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_bytes(s.encode("utf-8"))


def nums_equal(a, b):
    try:
        return abs(float(a) - float(b)) <= 1e-9
    except Exception:
        return a == b


def metrics_equal(a, b):
    if not isinstance(a, dict) or not isinstance(b, dict) or set(a) != set(b):
        return False
    return all(nums_equal(a[k], b[k]) for k in a)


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
    lf = ledger_file(wd)
    prev_sha = "0" * 64
    seq = 1
    if lf.exists():
        lines = [ln for ln in lf.read_text(encoding="utf-8").splitlines() if ln.strip()]
        seq = len(lines) + 1
        if lines:
            last_raw = lines[-1]
            try:
                last_obj = json.loads(last_raw)
            except Exception:
                last_obj = {}
            prev_sha = last_obj.get("rec_sha") or sha256_bytes(last_raw.encode("utf-8"))
    rec = dict(event)
    rec["ts"] = now_iso()
    rec["seq"] = seq
    rec["prev_sha"] = prev_sha
    rec["rec_sha"] = canon_sha(rec)
    with lf.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def verify_ledger(wd):
    lf = ledger_file(wd)
    problems = []
    events = []
    if not lf.exists():
        return True, [], []
    prev_sha = "0" * 64
    prev_raw = None
    for idx, raw in enumerate(lf.read_text(encoding="utf-8").splitlines()):
        if not raw.strip():
            continue
        try:
            ev = json.loads(raw)
        except Exception:
            problems.append(f"账本第 {idx + 1} 行不是合法 JSON")
            continue
        events.append(ev)
        if "rec_sha" in ev:
            body = dict(ev)
            claimed = body.pop("rec_sha", None)
            expected_prev = prev_sha
            if idx > 0 and prev_raw is not None:
                try:
                    prev_obj = json.loads(prev_raw)
                    expected_prev = prev_obj.get("rec_sha") or sha256_bytes(prev_raw.encode("utf-8"))
                except Exception:
                    pass
            if body.get("prev_sha") != expected_prev:
                problems.append(f"账本第 {idx + 1} 行 prev_sha 链断（疑似删行或改行）")
            if canon_sha(body) != claimed:
                problems.append(f"账本第 {idx + 1} 行 rec_sha 不符（内容被改动）")
            prev_sha = claimed or prev_raw_sha(prev_raw)
        else:
            prev_sha = sha256_bytes(raw.encode("utf-8"))
        prev_raw = raw
    return (not problems), problems, events


def prev_raw_sha(raw):
    return sha256_bytes((raw or "").encode("utf-8"))


def replay_ledger(st, events):
    base_events = [e for e in events if e.get("event") == "baseline"]
    b_metrics = base_events[0].get("metrics") if base_events else None
    best = dict(b_metrics) if isinstance(b_metrics, dict) else None
    a = k = r = 0
    for ev in events:
        if ev.get("event") == "climb":
            a += 1
            if ev.get("action") == "keep":
                k += 1
                if isinstance(ev.get("metrics"), dict):
                    best = dict(ev["metrics"])
            elif ev.get("action") == "revert":
                r += 1
    replay_ok = True
    if st.get("baseline") is not None and (b_metrics is None or not metrics_equal(st["baseline"], b_metrics)):
        replay_ok = False
    if best is not None and st.get("best") is not None and not metrics_equal(st["best"], best):
        replay_ok = False
    if a != st.get("attempted") or k != st.get("kept"):
        replay_ok = False
    return {"attempted": a, "kept": k, "reverted": r, "best": best, "consistent": replay_ok}


def load_state(wd):
    sf = state_file(wd)
    return json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else None


def save_state(wd, st):
    tmp = state_file(wd).with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(state_file(wd))


def emit(obj, code=0):
    print(json.dumps(obj, ensure_ascii=False, indent=2))
    return code


def parse_metrics(s):
    d = json.loads(s) if isinstance(s, str) else s
    if not isinstance(d, dict) or not d:
        raise ValueError("metrics 必须是非空 JSON 对象，如 '{\"score\": 42.5}'")
    out = {}
    for k, v in d.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError(f"指标 {k} 的值必须是有限数字，收到 {v!r}")
        out[str(k)] = float(v) if isinstance(v, float) else v
    return out


def extract_json_metrics(stdout):
    txt = (stdout or "").strip()
    candidates = [txt] + [ln.strip() for ln in reversed(txt.splitlines()) if ln.strip().startswith("{")]
    for c in candidates:
        try:
            obj = json.loads(c)
            if isinstance(obj, dict):
                return parse_metrics(obj), None
        except Exception:
            continue
    return None, "实测命令 stdout 未解析到 JSON 数字指标对象（最后一行或整段须为 JSON）"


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
        target_name = f"{len(manifest):02d}__{src.name}"
        shutil.copy2(src, dest / target_name)
        manifest.append({"src": str(src), "saved_as": target_name, "sha256": file_sha(src)})
    (dest / "_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def snapshot_hashes(snap_dir):
    mf = Path(snap_dir) / "_manifest.json"
    if not mf.exists():
        return {}
    out = {}
    for m in json.loads(mf.read_text(encoding="utf-8")):
        copy_p = Path(snap_dir) / m["saved_as"]
        out[m["src"]] = m.get("sha256") or (file_sha(copy_p) if copy_p.exists() else None)
    return out


def restore_from_snapshot(snap_dir):
    snap_dir = Path(snap_dir)
    mf = snap_dir / "_manifest.json"
    if not mf.exists():
        return [], False
    manifest = json.loads(mf.read_text(encoding="utf-8"))
    restored = []
    all_ok = True
    for m in manifest:
        src_copy = snap_dir / m["saved_as"]
        dst = Path(m["src"])
        if not src_copy.exists():
            all_ok = False
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_copy, dst)
        expect = m.get("sha256") or file_sha(src_copy)
        if file_sha(dst) != expect:
            all_ok = False
        restored.append(str(dst))
    return restored, all_ok


def tracked_current_sha(st):
    return {p: (file_sha(p) if Path(p).is_file() else None) for p in st.get("tracked_files", [])}


def ensure_immutable_snapshot(wd, files):
    sdir = Path(wd) / "snapshots" / "immutable"
    sdir.mkdir(parents=True, exist_ok=True)
    mf = sdir / "_manifest.json"
    manifest = json.loads(mf.read_text(encoding="utf-8")) if mf.exists() else []
    have = {m["src"] for m in manifest}
    for f in files:
        src = Path(f).resolve()
        if str(src) not in have:
            if not src.is_file():
                raise FileNotFoundError(f"不可变文件不存在：{src}")
            name = f"{len(manifest):02d}__{src.name}"
            shutil.copy2(src, sdir / name)
            manifest.append({"src": str(src), "saved_as": name, "sha256": file_sha(src)})
            have.add(str(src))
    mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def check_immutable(wd, restore=True):
    sdir = Path(wd) / "snapshots" / "immutable"
    mf = sdir / "_manifest.json"
    if not mf.exists():
        return [], True
    manifest = json.loads(mf.read_text(encoding="utf-8"))
    bad = []
    ok = True
    for m in manifest:
        p = Path(m["src"])
        cur = file_sha(p) if p.is_file() else None
        if cur != m["sha256"]:
            bad.append(str(p))
            if restore and (sdir / m["saved_as"]).is_file():
                p.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(sdir / m["saved_as"], p)
                if file_sha(p) != m["sha256"]:
                    ok = False
            else:
                ok = False
    return bad, ok


def auto_immutable_from_cmd(cmd, workdir):
    """从实测命令里自动识别 .py/.sh 脚本并纳入不可变保护，防改测试脚本刷分。"""
    out = []
    try:
        toks = shlex.split(cmd, posix=True)
    except Exception:
        toks = (cmd or "").split()
    base = workdir or os.getcwd()
    for t in toks:
        t = t.strip()
        if not t or t.startswith("-"):
            continue
        p = pathlib_expand(t)
        if not p.is_absolute():
            p = Path(base) / p
        try:
            p = p.resolve()
        except Exception:
            continue
        if p.suffix.lower() in (".py", ".sh") and p.is_file():
            out.append(str(p))
    return out


def pathlib_expand(t):
    from pathlib import Path as _P
    import os as _os
    return _P(_os.path.expanduser(t))


def ledger_locked_measure_cmd(wd):
    """从哈希链账本里取最后一次记录的锁定实测命令，防手改 state.json。"""
    chain_ok, _, events = verify_ledger(wd)
    if not chain_ok:
        return None
    val = None
    for ev in events:
        if "locked_measure_cmd" in ev and ev.get("locked_measure_cmd"):
            val = ev["locked_measure_cmd"]
    return val


def check_locked_measure_integrity(wd, st):
    lcmd = st.get("locked_measure_cmd")
    lev = ledger_locked_measure_cmd(wd)
    if lcmd and lev and lcmd != lev:
        return "state.json 中 locked_measure_cmd 与账本锁定记录不一致（疑似手改状态偷换测试命令）"
    if lcmd and not lev:
        return "locked_measure_cmd 存在但账本中无锁定记录（状态文件不一致）"
    return None


def live_remeasure_problems(wd, st):
    """交付前由脚本当场重跑锁定实测命令（不信历史标志位）。"""
    probs = []
    lerr = check_locked_measure_integrity(wd, st)
    if lerr:
        return [lerr]
    lcmd = st.get("locked_measure_cmd")
    if not lcmd:
        if st.get("kind") == "skill":
            return ["技能类交付禁止纯手填指标直接过门禁：请先跑 verify --measure-cmd '<测试命令>' 锁定并实测"]
        return probs
    mres = run_shell(lcmd, st.get("locked_workdir"), st.get("locked_timeout") or 120)
    m, perr = extract_json_metrics(mres["full_stdout"])
    if mres["rc"] != 0:
        probs.append(f"交付前当场复测退出码非零：{mres['rc']}（当前代码/环境未通过测试）")
    if perr or m is None:
        probs.append(perr or "交付前当场复测未解析到 JSON 指标")
        return probs
    req = [st["metric"]] + list(st.get("protect_min") or []) + list(st.get("protect_max") or [])
    miss = [k for k in req if k not in m]
    if miss:
        probs.append(f"交付复测缺少必需指标：{miss}")
        return probs
    best = st.get("best") or {}
    if st["metric"] in best:
        bo, bn = best[st["metric"]], m[st["metric"]]
        ok_dir = (bn >= bo - 1e-9) if st["direction"] == "up" else (bn <= bo + 1e-9)
        if not ok_dir:
            probs.append(f"交付当场复测主指标 {bn} 不如保留最优 {bo}（保留后状态发生变化）")
    bline = st.get("baseline") or {}
    for k in st.get("protect_min", []):
        if k in bline and m[k] < bline[k] - 1e-9:
            probs.append(f"交付复测底线指标 {k} 跌破基线下限（{m[k]} < {bline[k]}）")
    for k in st.get("protect_max", []):
        if k in bline and m[k] > bline[k] + 1e-9:
            probs.append(f"交付复测上限指标 {k} 超基线上限（{m[k]} > {bline[k]}）")
    return probs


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
        if not better:
            reasons.append(f"主指标 {met} 未提升（{b_old} -> {b_new}）")
        elif rel + 1e-9 < min_gain:
            better = False
            reasons.append(f"主指标 {met} 提升幅度 {rel:.2f}% 未达门槛 {min_gain}%")
    else:
        better = b_new < b_old - 1e-9
        rel = ((b_old - b_new) / abs(b_old) * 100.0) if b_old != 0 else 0.0
        if not better:
            reasons.append(f"主指标 {met} 未下降（{b_old} -> {b_new}）")
        elif rel + 1e-9 < min_gain:
            better = False
            reasons.append(f"主指标 {met} 下降幅度 {rel:.2f}% 未达门槛 {min_gain}%")

    b_line = st.get("baseline") or {}
    for k in st.get("protect_min", []):
        floor = b_line.get(k, best.get(k))
        if m.get(k) is None:
            reasons.append(f"缺少底线指标 {k}")
        elif floor is not None and m[k] < floor - 1e-9:
            reasons.append(f"底线指标 {k} 跌破基线锁死下限（{floor} -> {m[k]}，要求不低于）")
    for k in st.get("protect_max", []):
        ceil = b_line.get(k, best.get(k))
        if m.get(k) is None:
            reasons.append(f"缺少上限指标 {k}")
        elif ceil is not None and m[k] > ceil + 1e-9:
            reasons.append(f"约束指标 {k} 超过基线锁死上限（{ceil} -> {m[k]}，要求不高于）")
    return better and not reasons, reasons


def archive_existing(wd, src, prefix, suffix):
    if not src.exists():
        return None
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f") + "_" + uuid.uuid4().hex[:6]
    dst = wd / f"{prefix}_{ts}{suffix}"
    shutil.move(str(src), str(dst))
    return str(dst)


def cmd_init(args):
    wd = work_dir(args)
    sf = state_file(wd)
    overwrote = sf.exists()
    if overwrote and not args.overwrite:
        return emit({"ok": False, "overwrote_existing": False, "error": "已有进行中的任务档案；继续用原档案或加 --overwrite 另立新任务（旧账本自动归档不删）"}, 1)
    if overwrote:
        archive_existing(wd, sf, "state_archive", ".json")
        archive_existing(wd, ledger_file(wd), "ledger_archive", ".jsonl")
        snap_dir = wd / "snapshots"
        if snap_dir.exists():
            archive_existing(wd, snap_dir, "snapshots_archive", "")
    elif ledger_file(wd).exists():
        archive_existing(wd, ledger_file(wd), "ledger_archive", ".jsonl")

    st = {
        "version": "3.0",
        "task": args.task,
        "kind": args.kind,
        "metric": args.metric,
        "direction": args.direction,
        "min_gain_pct": args.min_gain_pct,
        "protect_min": args.protect_min or [],
        "protect_max": args.protect_max or [],
        "tracked_files": [str(Path(f).resolve()) for f in (args.file or [])],
        "immutable_files": sorted(set(str(Path(f).resolve()) for f in (args.immutable_file or []))),
        "holdout_cmd": args.holdout_cmd or None,
        "holdout_result": None,
        "claims": [],
        "baseline": None,
        "best": None,
        "best_verified": False,
        "last_measure_cmd": None,
        "last_workdir": None,
        "attempted": 0,
        "kept": 0,
        "consecutive_fails": 0,
        "skill_check": None,
        "seals": {},
        "external_approvals": [],
        "created": now_iso(),
    }
    save_state(wd, st)
    append_ledger(wd, {"event": "init", "task": args.task, "kind": args.kind, "metric": args.metric, "direction": args.direction, "overwrite": overwrote})
    return emit({"ok": True, "overwrote_existing": overwrote, "overwrite": overwrote, "next": "先跑 baseline 录入实测底数，没基线不许提交任何迭代方案", "guard_dir": str(wd)})


def require_baseline(wd):
    st = load_state(wd)
    if st is None:
        return None, emit({"ok": False, "error": "未初始化，先跑 init"}, 1)
    if st.get("baseline") is None:
        return None, emit({"ok": False, "error": "基线尚未测量录入：拿不出基线数字，先别聊方案、别动手改", "next": "用 baseline --metrics '{...}' 或 --measure-cmd 录入实测基线"}, 1)
    return st, None


def resolve_measurement(args, st, allow_metrics_only=True):
    """返回 (metrics_dict_or_None, manual_dict_or_None, measure_res_or_None, measure_parsed_or_None, errors_list)"""
    errors = []
    manual = None
    measured_parsed = None
    measure_res = None
    if getattr(args, "metrics", None):
        try:
            manual = parse_metrics(args.metrics)
        except Exception as e:
            errors.append(str(e))
    mc = getattr(args, "measure_cmd", None)
    if mc:
        measure_res = run_shell(mc, getattr(args, "workdir", None), getattr(args, "timeout", 120))
        measured_parsed, perr = extract_json_metrics(measure_res["full_stdout"])
        if measure_res["rc"] != 0:
            errors.append(f"实测命令退出码 {measure_res['rc']} 非零（可能测试未过或环境失败）")
        elif perr:
            errors.append(perr)
        m = measured_parsed
    else:
        m = manual
    if m is not None and manual is not None and measured_parsed is not None:
        for k, v in manual.items():
            if k not in measured_parsed or not nums_equal(measured_parsed[k], v):
                errors.append(f"手填指标 {k}={v} 与实测结果 {measured_parsed.get(k)} 不一致（防手改数字）")
    if m is None:
        errors.append("未提供有效指标：请给 --measure-cmd（输出 JSON 指标）或 --metrics")
    return m, manual, measure_res, measured_parsed, errors


def run_shell(cmd_str, cwd=None, timeout=120):
    t0 = time.time()
    try:
        p = subprocess.run(cmd_str, shell=True, cwd=cwd or None, capture_output=True, text=True, timeout=timeout)
        out, err, rc = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired:
        out, err, rc = "", f"命令超时（>{timeout}s）", 124
    raw = ((out or "") + "\n" + (err or "")).encode("utf-8", errors="replace")
    return {
        "rc": rc,
        "full_stdout": out or "",
        "stdout_tail": (out or "")[-1500:],
        "stderr_tail": (err or "")[-1500:],
        "output_sha256": sha256_bytes(raw),
        "duration_sec": round(time.time() - t0, 3),
    }


def cmd_baseline(args):
    wd = work_dir(args)
    st = load_state(wd)
    if st is None:
        return emit({"ok": False, "error": "先跑 init 建立任务档案"}, 1)
    if st.get("baseline") is not None:
        return emit({"ok": False, "error": "基线已锁定，不许中途改球门；确需重测请重新 init（旧账本归档保留）"}, 1)
    m, manual, mres, mparsed, errs = resolve_measurement(args, st)
    req = [st["metric"]] + st["protect_min"] + st["protect_max"]
    if m is not None:
        miss = [k for k in req if k not in m]
        if miss:
            errs.append(f"基线缺少必需指标：{miss}")
    if errs:
        append_ledger(wd, {"event": "baseline_rejected", "errors": errs})
        return emit({"ok": False, "error": "；".join(errs), "errors": errs, "measure": mres}, 1)

    extra_files = [str(Path(f).resolve()) for f in (args.file or [])]
    tracked = sorted(set(st["tracked_files"] + extra_files))
    for f in tracked:
        if not Path(f).is_file():
            return emit({"ok": False, "error": f"追踪文件不存在：{f}"}, 1)
    st["tracked_files"] = tracked
    imm = sorted(set(st.get("immutable_files", []) + [str(Path(f).resolve()) for f in (args.immutable_file or [])]))
    st["immutable_files"] = imm
    if imm:
        try:
            ensure_immutable_snapshot(wd, imm)
        except Exception as e:
            return emit({"ok": False, "error": str(e)}, 1)
    st["baseline"] = m
    st["best"] = m
    st["best_verified"] = bool(mres and mres["rc"] == 0 and mparsed is not None)
    st["last_measure_cmd"] = args.measure_cmd or st.get("last_measure_cmd")
    st["last_workdir"] = getattr(args, "workdir", None) or st.get("last_workdir")
    if args.measure_cmd:
        st["locked_measure_cmd"] = args.measure_cmd
        st["locked_workdir"] = getattr(args, "workdir", None) or st.get("last_workdir")
        st["locked_timeout"] = getattr(args, "timeout", None) or 120
        auto_imm = auto_immutable_from_cmd(args.measure_cmd, st["locked_workdir"])
        st["immutable_files"] = sorted(set(list(st.get("immutable_files") or []) + auto_imm))
        if st["immutable_files"]:
            ensure_immutable_snapshot(wd, st["immutable_files"])
    copy_tracked_to(tracked, wd / "snapshots" / "baseline")
    copy_tracked_to(tracked, wd / "snapshots" / "good")
    st["baseline_note"] = args.note or ("measure-cmd 实测" if mres else "手动指标")
    save_state(wd, st)
    append_ledger(wd, {
        "event": "baseline", "metrics": m, "note": args.note or "", "tracked_files": tracked,
        "verified": st["best_verified"], "measure_cmd": args.measure_cmd,
        "measure_output_sha256": mres["output_sha256"] if mres else None,
        "immutable_files": st.get("immutable_files", imm),
        "locked_measure_cmd": st.get("locked_measure_cmd"),
    })
    return emit({"ok": True, "baseline": m, "verified": st["best_verified"], "tracked_files": tracked, "immutable_files": imm, "next": "基线已锁定。每改一轮先实测并拿证据再跑 climb"})


def _snapshot_good_and_keep(wd, st, m, verified_flag):
    st["best"] = m
    st["best_verified"] = verified_flag
    if st["tracked_files"]:
        copy_tracked_to(st["tracked_files"], wd / "snapshots" / "good")
        copy_tracked_to(st["tracked_files"], wd / "snapshots" / f"iter_{st['attempted']:03d}_keep")


def _revert_to_good(wd, st, reasons):
    failed_dir = None
    if st["tracked_files"]:
        failed_dir = wd / "snapshots" / f"iter_{st['attempted']:03d}_reverted_record"
        copy_tracked_to(st["tracked_files"], failed_dir)
    restored, restore_ok = restore_from_snapshot(wd / "snapshots" / "good") if st["tracked_files"] else ([], True)
    return restored, restore_ok, str(failed_dir) if failed_dir else None


def cmd_climb(args):
    wd = work_dir(args)
    st, err = require_baseline(wd)
    if err:
        return err
    chain_ok, chain_probs, _ = verify_ledger(wd)
    if not chain_ok:
        return emit({"ok": False, "error": "账本哈希链异常，拒绝继续爬：先排查账本是否被改", "problems": chain_probs}, 1)
    if st["consecutive_fails"] >= 2 and not args.allow_after_stop:
        append_ledger(wd, {"event": "climb_blocked_circuit", "consecutive_fails": st["consecutive_fails"]})
        return emit({"ok": False, "circuit_open": True, "consecutive_fails": st["consecutive_fails"], "error": "连续 2 轮未保留，爬山纪律触发停止：先换方向或汇报用户；确要继续须加 --allow-after-stop 并写清换方向的 --note"}, 1)

    lerr = check_locked_measure_integrity(wd, st)
    if lerr:
        return emit({"ok": False, "action": "reject", "error": lerr, "reasons": [lerr], "best": st.get("best")}, 1)
    lcmd = st.get("locked_measure_cmd")
    if lcmd:
        if args.measure_cmd and args.measure_cmd.strip() != lcmd.strip():
            return emit({"ok": False, "action": "reject", "error": "基线已锁定实测命令，climb 不许偷换 --measure-cmd（防换简单测试刷分）", "reasons": ["偷换实测命令"], "best": st.get("best")}, 1)
        args.measure_cmd = lcmd
        if not getattr(args, "workdir", None):
            args.workdir = st.get("locked_workdir")

    imm_new = [str(Path(f).resolve()) for f in (args.immutable_file or [])]
    if imm_new:
        st["immutable_files"] = sorted(set(st.get("immutable_files", []) + imm_new))
        ensure_immutable_snapshot(wd, st["immutable_files"])
        save_state(wd, st)
    tampered, _ = check_immutable(wd, restore=True)

    m, manual, mres, mparsed, errs = resolve_measurement(args, st)
    req = [st["metric"]] + st["protect_min"] + st["protect_max"]
    miss = [k for k in req if k not in m] if m is not None else []
    note = (args.note or "").strip()

    # 结构性错误（缺必需指标/JSON 坏）：不计入有效尝试次数，但恢复工作区到上次保留版防脏文件接着干
    structural = False
    if m is None or miss:
        structural = True
    if manual is None and args.metrics and not errs:
        pass
    if any("metrics 必须" in e or "指标" in e and "有限数字" in e for e in errs):
        structural = True
    if structural:
        if st["tracked_files"]:
            restore_from_snapshot(wd / "snapshots" / "good")
        all_r = errs + ([f"本轮缺少必需指标：{miss}"] if miss else [])
        append_ledger(wd, {"event": "climb_rejected", "reasons": all_r, "note": note})
        return emit({"ok": False, "action": "reject", "reasons": all_r, "best": st["best"], "restored_files": st["tracked_files"]}, 1)

    reasons = list(dict.fromkeys(errs))

    sn = (args.safety_note or "").strip()
    measure_ok = bool(mres and mres["rc"] == 0 and mparsed is not None)
    ev_hashes = {}
    ev_ok = bool(args.evidence_file)
    for f in (args.evidence_file or []):
        pp = Path(f).resolve()
        if not pp.is_file() or pp.stat().st_size == 0:
            ev_ok = False
            reasons.append(f"证据文件不存在或为空：{pp}")
        else:
            ev_hashes[str(pp)] = file_sha(pp)
    strong_note = len(sn) >= 8 and bool(re.search(r"\d", sn)) and not FILLER_NOTE_RE.match(sn)
    safety_ok = measure_ok or (ev_ok and bool(ev_hashes)) or strong_note
    if not safety_ok:
        reasons.append("缺少有效安全凭证：须实测命令成功、提供非空 --evidence-file，或写含具体测试数字的 --safety-note（如“回归测试 32/32 过”）")
    if len(note) < 2:
        reasons.append("改动说明 --note 不能为空或过短（至少 2 字，写清这轮改了什么）")
    if args.allow_after_stop and st["consecutive_fails"] >= 2 and len(note) < 4:
        reasons.append("熔断后重试须在 --note 写清换的方向（至少 4 字）")
    if args.unsafe:
        reasons.append("--unsafe 标记：本轮存在安全/红线风险，禁止保留")
    if tampered:
        reasons.append(f"不可变测试/评分文件被改动（疑似刷分），已自动恢复：{tampered}")
    if miss:
        reasons.append(f"本轮缺少必需指标：{miss}")

    m_ok, m_reasons = metric_check(st, m) if m is not None and not miss else (False, ["指标无效"])
    reasons.extend(m_reasons)
    ok = m_ok and safety_ok and len(note) >= 2 and not args.unsafe and not tampered and not miss and not errs

    st["attempted"] += 1
    attempt_no = st["attempted"]
    safety_out = sn if sn else f"实测命令退出码 {mres['rc'] if mres else 'NA'}，输出sha256={mres['output_sha256'][:16] if mres else 'NA'}"

    if ok:
        st["consecutive_fails"] = 0
        st["kept"] += 1
        verified_flag = measure_ok or bool(ev_hashes)
        _snapshot_good_and_keep(wd, st, m, verified_flag)
        if args.measure_cmd:
            st["last_measure_cmd"] = args.measure_cmd
            st["last_workdir"] = args.workdir or st.get("last_workdir")
        append_ledger(wd, {
            "event": "climb", "attempt": attempt_no, "action": "keep", "metrics": m,
            "note": note, "safety_note": safety_out, "verified": verified_flag,
            "evidence_hashes": ev_hashes, "measure_cmd": args.measure_cmd,
            "measure_output_sha256": mres["output_sha256"] if mres else None,
            "after_stop": bool(args.allow_after_stop),
        })
        save_state(wd, st)
        return emit({"ok": True, "action": "keep", "keep": True, "attempt": attempt_no, "kept": st["kept"], "consecutive_fails": 0, "verified": verified_flag, "best": m, "next": "本轮保留；交付前确保关键结论已 claim 对账并跑 holdout（若配置）"})

    st["consecutive_fails"] += 1
    restored, restore_ok, failed_dir = _revert_to_good(wd, st, reasons)
    append_ledger(wd, {
        "event": "climb", "attempt": attempt_no, "action": "revert", "metrics": m, "reasons": reasons,
        "note": note, "safety_note": safety_out, "restored_files": restored, "restore_verified": restore_ok,
        "failed_snapshot": failed_dir,
    })
    save_state(wd, st)
    return emit({"ok": True, "action": "revert", "keep": False, "attempt": attempt_no, "kept": st["kept"], "consecutive_fails": st["consecutive_fails"], "circuit_open": st["consecutive_fails"] >= 2, "reasons": reasons, "restored_files": restored, "restore_verified": restore_ok, "failed_snapshot": failed_dir, "best": st["best"], "next": ("连续 2 轮未过，停止同方向死磕；先复盘或换方向（再试需 --allow-after-stop）" if st["consecutive_fails"] >= 2 else "已自动退回上次保留版本，失败候选已另存")})


def cmd_verify(args):
    wd = work_dir(args)
    st, err = require_baseline(wd)
    if err:
        return err
    lerr = check_locked_measure_integrity(wd, st)
    if lerr:
        return emit({"ok": False, "error": lerr, "best": st.get("best")}, 1)
    lcmd = st.get("locked_measure_cmd")
    if lcmd and args.measure_cmd and args.measure_cmd.strip() != lcmd.strip():
        return emit({"ok": False, "error": "已锁定基线实测命令，verify 不许换命令（防换简单测试刷分）", "best": st.get("best")}, 1)
    mc = lcmd or args.measure_cmd or st.get("last_measure_cmd")
    if not mc:
        return emit({"ok": False, "error": "verify 需要 --measure-cmd（或先前已锁定/用过 --measure-cmd 自动复用）"}, 1)
    mres = run_shell(mc, args.workdir or st.get("locked_workdir") or st.get("last_workdir"), st.get("locked_timeout") or args.timeout)
    parsed, perr = extract_json_metrics(mres["full_stdout"])
    m = parsed
    reasons = []
    if mres["rc"] != 0:
        reasons.append(f"复核实测命令退出码 {mres['rc']} 非零")
    if perr or m is None:
        reasons.append(perr or "复核未解析到指标")
        m = m or {}
    req = [st["metric"]] + st["protect_min"] + st["protect_max"]
    miss = [k for k in req if k not in m]
    if miss:
        reasons.append(f"复核缺少必需指标：{miss}")
    tampered, _ = check_immutable(wd, restore=True)
    if tampered:
        reasons.append(f"不可变文件被改动：{tampered}")
    if m and st["metric"] in m:
        b_old = st["best"][st["metric"]]
        b_new = m[st["metric"]]
        meets = b_new >= b_old - 1e-9 if st["direction"] == "up" else b_new <= b_old + 1e-9
        if not meets:
            reasons.append(f"当前文件复核实测主指标 {b_new} 低于已保留最优 {b_old}（疑似保留后又改差或未复现）")
    for k in st.get("protect_min", []):
        if k in m and k in st["baseline"] and m[k] < st["baseline"][k] - 1e-9:
            reasons.append(f"复核底线指标 {k} 跌破基线下限")
    for k in st.get("protect_max", []):
        if k in m and k in st["baseline"] and m[k] > st["baseline"][k] + 1e-9:
            reasons.append(f"复核约束指标 {k} 超基线上限")

    if reasons:
        if st["tracked_files"]:
            restore_from_snapshot(wd / "snapshots" / "good")
        append_ledger(wd, {"event": "verify", "ok": False, "reasons": reasons, "measure_output_sha256": mres["output_sha256"]})
        return emit({"ok": False, "verified": False, "reasons": reasons, "restored_to_good": True, "best": st["best"]}, 1)

    st["attempted"] += 1
    st["kept"] += 1
    st["consecutive_fails"] = 0
    st["best"] = m
    st["best_verified"] = True
    if st["tracked_files"]:
        copy_tracked_to(st["tracked_files"], wd / "snapshots" / "good")
    if not st.get("locked_measure_cmd"):
        st["locked_measure_cmd"] = mc
        st["locked_workdir"] = args.workdir or st.get("last_workdir")
        st["locked_timeout"] = args.timeout or 120
        auto_imm = auto_immutable_from_cmd(mc, st["locked_workdir"])
        st["immutable_files"] = sorted(set(list(st.get("immutable_files") or []) + auto_imm))
        if st["immutable_files"]:
            ensure_immutable_snapshot(wd, st["immutable_files"])
    append_ledger(wd, {"event": "climb", "attempt": st["attempted"], "action": "keep", "via": "verify", "metrics": m, "note": args.note or "verify 复核当前文件", "safety_note": f"verify 实测退出码 0，输出sha256={mres['output_sha256'][:16]}", "verified": True, "measure_output_sha256": mres["output_sha256"], "locked_measure_cmd": st.get("locked_measure_cmd")})
    save_state(wd, st)
    return emit({"ok": True, "verified": True, "best": st["best"], "next": "当前磁盘上的文件已通过复核实测并与 good 快照对齐，可继续 seal/deliver"})


def cmd_holdout(args):
    wd = work_dir(args)
    st, err = require_baseline(wd)
    if err:
        return err
    if st.get("holdout_cmd") and args.cmd and args.cmd.strip() != st["holdout_cmd"].strip():
        return emit({"ok": False, "error": "init 已锁定 --holdout-cmd，holdout 不许用 --cmd 偷换留出测试命令"}, 1)
    hc = st.get("holdout_cmd") or args.cmd
    if not hc:
        return emit({"ok": False, "error": "未配置 --holdout-cmd，无留出验证命令可跑"}, 1)
    mres = run_shell(hc, args.workdir, args.timeout)
    ok = mres["rc"] == 0
    st["holdout_cmd"] = hc
    st["holdout_result"] = {
        "ok": ok, "rc": mres["rc"], "ts": now_iso(),
        "output_sha256": mres["output_sha256"], "stdout_tail": mres["stdout_tail"][-600:],
        "tracked_sha": tracked_current_sha(st) if ok else None,
    }
    append_ledger(wd, {"event": "holdout", "ok": ok, "rc": mres["rc"], "output_sha256": mres["output_sha256"]})
    save_state(wd, st)
    return emit({"ok": ok, "holdout": st["holdout_result"]}, 0 if ok else 1)


def cmd_claim(args):
    wd = work_dir(args)
    st = load_state(wd)
    if st is None:
        return emit({"ok": False, "error": "先跑 init 建立任务档案"}, 1)
    ev_paths = []
    ev_hashes = {}
    missing = []
    for f in (args.evidence or []):
        pp = Path(f).resolve()
        if not pp.is_file() or pp.stat().st_size == 0:
            missing.append(str(pp))
        else:
            ev_paths.append(str(pp))
            ev_hashes[str(pp)] = file_sha(pp)
    verified = (not args.unverified) and args.source_type != "memory" and bool(ev_paths)
    if missing and not verified and args.source_type != "memory" and not args.unverified:
        return emit({"ok": False, "error": f"已证结论引用的证据文件不存在或为空：{missing}"}, 1)
    if args.source_type != "memory" and not args.unverified and not ev_paths:
        return emit({"ok": False, "error": "标为已验证的结论必须给 --evidence 证据文件（记忆推断请用 --source-type memory）"}, 1)
    claim = {
        "id": f"c{len(st.get('claims', [])) + 1:03d}",
        "text": args.text,
        "source_type": args.source_type,
        "verified": verified,
        "evidence": ev_hashes,
        "missing_evidence": missing,
        "created": now_iso(),
    }
    st.setdefault("claims", []).append(claim)
    append_ledger(wd, {"event": "claim", "claim": claim})
    save_state(wd, st)
    return emit({"ok": True, "claim": claim, "note": "已证结论交付时会复查证据哈希；未证结论交付时须 --disclose-unverified 并在汇报里明说"})


def skill_hashes(skill_dir):
    out = {}
    for p in sorted(Path(skill_dir).rglob("*")):
        if p.is_file():
            out[str(p.relative_to(skill_dir)).replace(os.sep, "/")] = file_sha(p)
    return out


def parse_frontmatter(raw):
    if not raw.startswith("---"):
        return None, ""
    parts = raw.split("---", 2)
    if len(parts) < 3:
        return None, ""
    return parts[1], parts[2]


def run_skill_checks(skill_dir):
    d = Path(skill_dir)
    issues = []
    sk = d / "SKILL.md"
    if not d.is_dir():
        return ["目录不存在"], {}
    if not sk.is_file():
        return ["缺少 SKILL.md"], {}
    raw = sk.read_text(encoding="utf-8")
    fm, body = parse_frontmatter(raw)
    if fm is None:
        issues.append("SKILL.md 缺少完整 YAML frontmatter（需成对 ---）")
    else:
        mn = re.search(r"(?m)^name:\s*(.+)$", fm)
        md = re.search(r"(?m)^description:\s*(.+)$", fm)
        name = mn.group(1).strip().strip("'\"") if mn else ""
        desc = md.group(1).strip().strip("'\"") if md else ""
        if not name:
            issues.append("frontmatter 缺 name")
        elif not re.search(r"[\u4e00-\u9fff]", name):
            issues.append(f"name 必须含中文（当前：{name}）")
        if not desc or len(desc) < 30:
            issues.append("frontmatter description 太短（至少 30 字，写清何时自动触发）")
        if len(body.strip()) < 300:
            issues.append("SKILL.md 正文太薄（<300 字），流程无法落地")
        if len(raw.splitlines()) > 600:
            issues.append("SKILL.md 超过 600 行，建议把细节下沉到 references/ 按需读取")
        for line in (fm + "\n" + body).splitlines():
            if "find" in line and "skills" in line and "禁止" not in line and "不许" not in line and "禁" not in line:
                issues.append("出现 find 搜索 skills 目录的命令行，改用固定候选路径链")
        for m in REF_PATH_RE.finditer(body):
            rel = m.group(1).rstrip(".,;:")
            if Path(rel).suffix and not (d / rel).is_file():
                issues.append(f"SKILL.md 引用的相对文件不存在：{rel}")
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


def skill_name_of(skill_dir):
    raw = (Path(skill_dir) / "SKILL.md").read_text(encoding="utf-8")
    fm, _ = parse_frontmatter(raw)
    m = re.search(r"(?m)^name:\s*(.+)$", fm or "") if fm else None
    return m.group(1).strip().strip("'\"") if m else Path(skill_dir).name


def verify_skill_zip(zip_path, expected_hashes, expected_name):
    problems = []
    try:
        z = zipfile.ZipFile(zip_path)
    except Exception as e:
        return [f"交付包不是有效 zip/.skill：{type(e).__name__}: {e}"]
    with z:
        bad_member = z.testzip()
        if bad_member is not None:
            problems.append(f"zip CRC 校验失败成员：{bad_member}")
        rel_hashes = {}
        tops = set()
        for info in z.infolist():
            nm = info.filename
            parts = nm.split("/")
            if nm.startswith("/") or ".." in parts:
                problems.append(f"zip 含越界/绝对路径成员：{nm}")
                continue
            if info.is_dir() or nm.endswith("/"):
                continue
            if "__pycache__" in parts or nm.endswith(".pyc"):
                problems.append(f"zip 含编译缓存：{nm}")
            tops.add(parts[0])
            if len(parts) < 2:
                problems.append(f"zip 文件未放在顶层技能目录下：{nm}")
                continue
            rel = "/".join(parts[1:])
            rel_hashes[rel] = sha256_bytes(z.read(info))
        if tops != {expected_name}:
            problems.append(f"zip 顶层目录 {sorted(tops)} 与技能 name「{expected_name}」不一致")
        if set(rel_hashes) != set(expected_hashes):
            only_zip = sorted(set(rel_hashes) - set(expected_hashes))
            only_dir = sorted(set(expected_hashes) - set(rel_hashes))
            problems.append(f"zip 文件清单与 check-skill 目录不一致（包内多出 {only_zip}，缺少 {only_dir}）")
        else:
            diff = [k for k in expected_hashes if rel_hashes[k] != expected_hashes[k]]
            if diff:
                problems.append(f"zip 内文件字节与 check-skill 时不一致（改目录后未重打包或打包了旧版）：{diff}")
    return problems


def cmd_check_skill(args):
    wd = work_dir(args)
    issues, hashes = run_skill_checks(args.path)
    st = load_state(wd)
    sname = skill_name_of(args.path) if (Path(args.path) / "SKILL.md").is_file() else Path(args.path).name
    if st is not None:
        st["skill_check"] = {"dir": str(Path(args.path).resolve()), "hashes": hashes, "pass": not issues, "name": sname}
        save_state(wd, st)
    append_ledger(wd, {"event": "check_skill", "dir": str(Path(args.path).resolve()), "pass": not issues, "issues": issues, "files": len(hashes)})
    if issues:
        return emit({"ok": False, "issues": issues, "files_checked": len(hashes)}, 1)
    return emit({"ok": True, "issues": [], "files_checked": len(hashes), "next": "静态检查通过。用当前目录字节打包 .skill（顶层目录=技能 name），随后 seal 会逐字节核对包内成员与目录哈希"})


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
        if st["kind"] == "skill":
            sc = st["skill_check"]
            zprobs = verify_skill_zip(p, sc["hashes"], sc["name"])
            if zprobs:
                append_ledger(wd, {"event": "seal_rejected", "file": str(p), "problems": zprobs})
                return emit({"ok": False, "error": "技能交付包内容与已检查目录不一致或损坏", "problems": zprobs}, 1)
        seals[str(p)] = file_sha(p)
    if not seals:
        return emit({"ok": False, "error": "seal 至少要给一个 --file"}, 1)
    st["seals"] = seals
    save_state(wd, st)
    append_ledger(wd, {"event": "seal", "seals": seals})
    return emit({"ok": True, "sealed": seals, "next": "交付哈希已封存；此后交付文件或证据文件改动，deliver 都会拒绝"})


def ledger_counts(wd, events=None):
    if events is None:
        _, _, events = verify_ledger(wd)
    attempted = kept = reverted = 0
    for ev in events:
        if ev.get("event") == "climb":
            attempted += 1
            if ev.get("action") == "keep":
                kept += 1
            elif ev.get("action") == "revert":
                reverted += 1
    return attempted, kept, reverted


def summary_from_state(wd, st):
    chain_ok, _, events = verify_ledger(wd)
    rep = replay_ledger(st, events)
    b, best = st.get("baseline"), st.get("best")
    m = st["metric"]
    if b is not None and best is not None and m in b and m in best:
        old, new = b[m], best[m]
        delta = new - old
        imp_pct = round((delta / abs(old) * 100.0), 2) if st["direction"] == "up" and old != 0 else (round((old - new) / abs(old) * 100.0, 2) if old != 0 else (100.0 if ((new > old) if st["direction"] == "up" else (new < old)) else 0.0))
    else:
        delta = imp_pct = None
    a, k, r = ledger_counts(wd, events)
    match = chain_ok and rep["consistent"] and a == st.get("attempted") and k == st.get("kept")
    return {
        "task": st["task"], "kind": st["kind"], "metric": m, "direction": st["direction"],
        "baseline_metric": b[m] if b and m in b else None,
        "best_metric": best[m] if best and m in best else None,
        "delta": delta, "improvement_pct": imp_pct,
        "attempts_ledger": a, "kept_ledger": k, "reverted_ledger": r,
        "ledger_match_state": match,
    }


def local_delivery_problems(wd, st, disclose_unverified=False):
    problems = live_remeasure_problems(wd, st)
    chain_ok, chain_probs, events = verify_ledger(wd)
    if not chain_ok:
        problems.append("账本哈希链校验失败（疑似账本被改或损坏）")
        problems.extend(chain_probs)
    rep = replay_ledger(st, events)
    if not rep["consistent"]:
        problems.append("账本重放结果与 state.json 不一致（手改了 best/次数/基线或漏记账）")

    b, best = st.get("baseline") or {}, st.get("best") or {}
    if st["metric"] in b and st["metric"] in best:
        b_v, best_v = b[st["metric"]], best[st["metric"]]
        gained = (best_v > b_v + 1e-9) if st["direction"] == "up" else (best_v < b_v - 1e-9)
        if not gained:
            problems.append(f"最终指标相对基线无净提升（{b_v} -> {best_v}）")

    if st["kind"] == "skill":
        if not st.get("seals"):
            problems.append("尚未 seal 封存交付文件哈希")
        sc = st.get("skill_check") or {}
        if not sc.get("pass"):
            problems.append("kind=skill 未通过 check-skill")
        else:
            if skill_hashes(sc["dir"]) != sc["hashes"]:
                problems.append("技能目录在 check-skill 后又有改动：交付包可能不是最新目录，需重新 check-skill/打包/seal")
            for p, h in st.get("seals", {}).items():
                pp = Path(p)
                if not pp.is_file():
                    problems.append(f"交付文件已消失：{p}")
                else:
                    if file_sha(pp) != h:
                        problems.append(f"交付文件在封存后被改动：{p}")
                    else:
                        for zp in verify_skill_zip(pp, sc["hashes"], sc["name"]):
                            problems.append(f"交付包复核失败：{zp}")
    else:
        for p, h in (st.get("seals") or {}).items():
            pp = Path(p)
            if not pp.is_file():
                problems.append(f"交付文件已消失：{p}")
            elif file_sha(pp) != h:
                problems.append(f"交付文件在封存后被改动：{p}")

    if st.get("tracked_files"):
        cur_t = tracked_current_sha(st)
        good_t = snapshot_hashes(wd / "snapshots" / "good")
        if set(cur_t) != set(good_t) or any(cur_t[k] != good_t.get(k) for k in cur_t):
            problems.append("追踪文件在最后一次保留/复核后又被改动：当前磁盘文件未实测，先跑 climb 或 verify")

    if not st.get("best_verified"):
        problems.append("最终保留结果只有手填指标和口头测试说明，缺少实测命令或 --evidence-file 证据文件；请用 verify --measure-cmd 复核")

    bad_imm, _ = check_immutable(wd, restore=False)
    if bad_imm:
        problems.append(f"不可变测试/评分文件当前与基线不一致：{bad_imm}")

    if st.get("holdout_cmd"):
        hr = st.get("holdout_result") or {}
        cur_t = tracked_current_sha(st)
        if not hr.get("ok"):
            problems.append("配置了留出验证 holdout，但尚未通过 holdout 子命令")
        elif hr.get("tracked_sha") != cur_t:
            problems.append("holdout 通过后追踪文件又被改动，须重新跑 holdout")

    unverified = []
    for c in st.get("claims", []):
        if c.get("verified"):
            for p, eh in (c.get("evidence") or {}).items():
                if not Path(p).is_file() or file_sha(p) != eh:
                    problems.append(f"结论 {c.get('id')}「{c.get('text', '')[:30]}」的证据文件已变动或丢失：{p}")
        else:
            unverified.append({"id": c.get("id"), "text": c.get("text"), "source_type": c.get("source_type")})
    if unverified and not disclose_unverified:
        problems.append(f"存在 {len(unverified)} 条未核实结论：补证后用 claim 重登已证版，或在交付汇报中明确标为未核实并加 --disclose-unverified")

    return problems, unverified


def cmd_deliver(args):
    wd = work_dir(args)
    st, err = require_baseline(wd)
    if err:
        return err

    if args.external:
        msg = (args.approved_msg or "").strip()
        approved = bool(msg) and bool(EXTERNAL_APPROVE_RE.search(msg)) and not EXTERNAL_DENY_RE.search(msg)
        if not approved:
            append_ledger(wd, {"event": "external_check", "allowed": False, "user_msg": msg})
            return emit({"ok": False, "external_blocked": True, "error": "外发锁拦截：必须拿到本人当前明确同意原话，且不含否定/暂缓语义", "account_summary": summary_from_state(wd, st)}, 1)
        problems, unver = local_delivery_problems(wd, st, args.disclose_unverified)
        summ = summary_from_state(wd, st)
        if problems:
            append_ledger(wd, {"event": "external_check", "allowed": False, "user_msg": msg, "local_problems": problems})
            return emit({"ok": False, "external_blocked": False, "error": "外发锁本地门禁未过：即使有同意原话，本地交付检查有漏子也不许外发", "problems": problems, "unverified_claims": unver, "account_summary": summ}, 1)
        st["external_approvals"].append({"msg": msg, "ts": now_iso(), "summary": summ})
        append_ledger(wd, {"event": "external_check", "allowed": True, "user_msg": msg})
        save_state(wd, st)
        return emit({"ok": True, "external_allowed": True, "recorded_approval": msg, "account_summary": summ, "unverified_claims": unver, "note": "本次授权已记账；仅限该授权动作，不得顺手扩大范围"})

    problems, unverified = local_delivery_problems(wd, st, args.disclose_unverified)
    summ = summary_from_state(wd, st)
    append_ledger(wd, {"event": "deliver_check", "pass": not problems, "problems": problems})
    if problems:
        return emit({"ok": False, "problems": problems, "unverified_claims": unverified, "account_summary": summ}, 1)
    return emit({"ok": True, "seals_verified": st["seals"], "unverified_claims": unverified, "unverified_disclosed": bool(unverified and args.disclose_unverified), "account_summary": summ, "next": "把 account_summary 数字与 unverified_claims（如有）原样如实汇报给用户；未经本人明确授权不外发"})


def cmd_status(args):
    wd = work_dir(args)
    st = load_state(wd)
    if st is None:
        return emit({"ok": False, "error": "无任务档案"}, 1)
    return emit({"ok": True, **summary_from_state(wd, st), "consecutive_fails": st["consecutive_fails"], "baseline": st["baseline"], "best": st["best"], "best_verified": st.get("best_verified", False)})


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dir", default=argparse.SUPPRESS, help="门禁账本目录（子命令前后放都行）")

    ap = argparse.ArgumentParser(description="要个大的工作法第三版 · 锁实测防漏跑硬门禁账本脚本", parents=[common])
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
    p.add_argument("--immutable-file", action="append", help="测试/评分/验收脚本等不许改的文件（改动即恢复并判本轮失败）")
    p.add_argument("--holdout-cmd", default=None, help="留出/盲测命令；配置后 deliver 前必须 holdout 通过且文件未再变")
    p.add_argument("--overwrite", action="store_true")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("baseline", parents=[common])
    p.add_argument("--metrics", default=None)
    p.add_argument("--measure-cmd", default=None)
    p.add_argument("--workdir", default=None)
    p.add_argument("--timeout", type=float, default=120)
    p.add_argument("--note", default="")
    p.add_argument("--file", action="append")
    p.add_argument("--immutable-file", action="append")
    p.set_defaults(fn=cmd_baseline)

    p = sub.add_parser("climb", parents=[common])
    p.add_argument("--metrics", default=None)
    p.add_argument("--measure-cmd", default=None)
    p.add_argument("--workdir", default=None)
    p.add_argument("--timeout", type=float, default=120)
    p.add_argument("--evidence-file", action="append")
    p.add_argument("--immutable-file", action="append")
    p.add_argument("--note", required=True)
    p.add_argument("--safety-note", default="")
    p.add_argument("--unsafe", action="store_true")
    p.add_argument("--allow-after-stop", action="store_true")
    p.set_defaults(fn=cmd_climb)

    p = sub.add_parser("verify", parents=[common])
    p.add_argument("--measure-cmd", default=None)
    p.add_argument("--workdir", default=None)
    p.add_argument("--timeout", type=float, default=120)
    p.add_argument("--evidence-file", action="append")
    p.add_argument("--note", default="")
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("holdout", parents=[common])
    p.add_argument("--cmd", default=None)
    p.add_argument("--workdir", default=None)
    p.add_argument("--timeout", type=float, default=120)
    p.set_defaults(fn=cmd_holdout)

    p = sub.add_parser("claim", parents=[common])
    p.add_argument("--text", required=True)
    p.add_argument("--source-type", choices=["exec", "doc", "search", "manual", "memory"], default="manual")
    p.add_argument("--evidence", action="append")
    p.add_argument("--unverified", action="store_true")
    p.set_defaults(fn=cmd_claim)

    p = sub.add_parser("check-skill", parents=[common])
    p.add_argument("--path", required=True)
    p.set_defaults(fn=cmd_check_skill)

    p = sub.add_parser("seal", parents=[common])
    p.add_argument("--file", action="append", required=True)
    p.set_defaults(fn=cmd_seal)

    p = sub.add_parser("deliver", parents=[common])
    p.add_argument("--external", action="store_true")
    p.add_argument("--approved-msg", default="")
    p.add_argument("--disclose-unverified", action="store_true")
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
