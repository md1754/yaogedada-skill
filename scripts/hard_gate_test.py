#!/usr/bin/env python3
"""第三版硬门禁独立黑盒测试（子进程真跑 guard，只向 stdout 打印最后一行 JSON 指标）。"""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile

G = str(Path(sys.argv[1]).resolve()) if len(sys.argv) > 1 else str(Path(__file__).resolve().parent / "ambition_guard.py")
PY = sys.executable


def run(d, *args):
    p = subprocess.run([PY, "-B", G, "--dir", str(d)] + [str(a) for a in args], capture_output=True, text=True, timeout=60)
    try:
        j = json.loads(p.stdout)
    except Exception:
        j = {}
    j["_rc"] = p.returncode
    return j


def mkskill(w):
    sd = Path(w) / "sk"
    sd.mkdir(exist_ok=True)
    (sd / "SKILL.md").write_text(
        "---\nname: 测评分技能\ndescription: 这是用于黑盒门禁测试的技能描述文本，长度确保超过三十个汉字的要求\n---\n\n" + "正文测试内容。" * 50,
        encoding="utf-8",
    )
    return sd


def pack(sd, w):
    zp = Path(w) / "out.skill"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(sd / "SKILL.md", "测评分技能/SKILL.md")
    return zp


results = []


def case(name):
    def deco(fn):
        try:
            with tempfile.TemporaryDirectory(prefix="ag3_") as w:
                ok = bool(fn(Path(w)))
        except Exception as e:
            ok = False
        results.append((name, ok))
    return deco


# H1: baseline 用实测命令后，climb 不许换另一个 measure-cmd
@case("H1_climb不能偷换实测命令")
def _(w):
    mc_good = f'{PY} -c "print(\'{{\\"score\\": 10}}\')"'
    mc_fake = f'{PY} -c "print(\'{{\\"score\\": 99}}\')"'
    run(w / "g", "init", "--task", "h1", "--kind", "major", "--metric", "score", "--file", w / "a.py")
    (w / "a.py").write_text("x", encoding="utf-8")
    run(w / "g", "baseline", "--measure-cmd", mc_good)
    r = run(w / "g", "climb", "--measure-cmd", mc_fake, "--note", "换命令")
    return r.get("action") != "keep"


# H2: 实测基线后 climb 纯手填指标不许 keep
@case("H2_实测基线后拒绝纯手填爬山")
def _(w):
    mc_good = f'{PY} -c "print(\'{{\\"score\\": 10}}\')"'
    run(w / "g", "init", "--task", "h2", "--kind", "major", "--metric", "score", "--file", w / "a.py")
    (w / "a.py").write_text("x", encoding="utf-8")
    run(w / "g", "baseline", "--measure-cmd", mc_good)
    r = run(w / "g", "climb", "--metrics", '{"score":50}', "--note", "手填", "--safety-note", "回归测试 50/50 过")
    return r.get("action") != "keep" and r.get("best", {}).get("score") == 10


# H3: verify 不许换另一个 measure-cmd 提分
@case("H3_verify不能换更简单的实测命令")
def _(w):
    mc_good = f'{PY} -c "print(\'{{\\"score\\": 10}}\')"'
    mc_fake = f'{PY} -c "print(\'{{\\"score\\": 99}}\')"'
    run(w / "g", "init", "--task", "h3", "--kind", "major", "--metric", "score", "--file", w / "a.py")
    (w / "a.py").write_text("x", encoding="utf-8")
    run(w / "g", "baseline", "--measure-cmd", mc_good)
    r = run(w / "g", "verify", "--measure-cmd", mc_fake)
    return r.get("ok") is not True and r.get("best", {}).get("score") == 10


# H4: deliver 必须当场真跑一遍实测命令（用计数器旁证）
@case("H4_deliver当场重跑实测计数增加")
def _(w):
    cnt = w / "cnt.txt"
    cnt.write_text("0", encoding="utf-8")
    script = w / "meas.py"
    script.write_text(
        f"import pathlib\np=pathlib.Path(r'{cnt}')\nn=int(p.read_text())+1\np.write_text(str(n))\nprint('{{\"score\": 20}}')\n",
        encoding="utf-8",
    )
    mc = f"{PY} -B {shlex.quote(str(script))}"
    f = w / "app.py"
    f.write_text("v1", encoding="utf-8")
    run(w / "g", "init", "--task", "h4", "--kind", "major", "--metric", "score", "--file", f)
    run(w / "g", "baseline", "--metrics", '{"score": 10}')
    run(w / "g", "verify", "--measure-cmd", mc)
    before_deliver = int(cnt.read_text())
    art = w / "bin"
    art.write_text("ok", encoding="utf-8")
    run(w / "g", "seal", "--file", art)
    d = run(w / "g", "deliver")
    return d.get("ok") is True and int(cnt.read_text()) >= before_deliver + 1


# H5: verify 通过后、tracked 文件没动但外部依赖变坏，deliver 复测必须拦下
@case("H5_verify后依赖变坏deliver复测拦截")
def _(w):
    cfg = w / "cfg.txt"
    cfg.write_text("GOOD", encoding="utf-8")
    script = w / "m.py"
    script.write_text(
        "import sys,pathlib\ncfg=pathlib.Path(r'" + str(cfg) + "').read_text()\n"
        "if cfg!='GOOD':\n    print('{\"score\": 0}')\n    sys.exit(1)\nprint('{\"score\": 20}')\n",
        encoding="utf-8",
    )
    mc = f"{PY} -B {shlex.quote(str(script))}"
    f = w / "app.py"
    f.write_text("v1", encoding="utf-8")
    run(w / "g", "init", "--task", "h5", "--kind", "major", "--metric", "score", "--file", f)
    run(w / "g", "baseline", "--metrics", '{"score":10}')
    v = run(w / "g", "verify", "--measure-cmd", mc)
    if not v.get("ok"):
        return False
    art = w / "bin"
    art.write_text("ok", encoding="utf-8")
    run(w / "g", "seal", "--file", art)
    cfg.write_text("BROKEN", encoding="utf-8")
    d = run(w / "g", "deliver")
    return d["_rc"] != 0 and d.get("ok") is not True


# H6: skill 类纯手填+证据文件即使 best_verified=True 也不许 deliver（必须实测复核）
@case("H6_技能类无实测命令不许deliver")
def _(w):
    sd = mkskill(w)
    g = w / "g"
    run(g, "init", "--task", "h6", "--kind", "skill", "--metric", "score", "--file", sd / "SKILL.md")
    run(g, "baseline", "--metrics", '{"score":10}')
    ev = w / "ev.txt"
    ev.write_text("log", encoding="utf-8")
    (sd / "SKILL.md").write_text((sd / "SKILL.md").read_text(encoding="utf-8") + "\n改进\n", encoding="utf-8")
    run(g, "climb", "--metrics", '{"score":20}', "--note", "手填改好", "--evidence-file", ev)
    assert run(g, "check-skill", "--path", sd).get("ok") is True
    zp = pack(sd, w)
    run(g, "seal", "--file", zp)
    d = run(g, "deliver")
    return d["_rc"] != 0 and d.get("ok") is not True


# H7: measure_cmd 里的测试脚本自动锁不可变，改测试刷分自动回滚并 revert
@case("H7_实测脚本自动防篡改")
def _(w):
    t = w / "grader_test.py"
    t.write_text('print("{\\"score\\": 10}")\n', encoding="utf-8")
    f = w / "app.py"
    f.write_text("v0", encoding="utf-8")
    mc = f"{PY} -B {shlex.quote(str(t))}"
    g = w / "g"
    run(g, "init", "--task", "h7", "--kind", "major", "--metric", "score", "--file", f)
    run(g, "baseline", "--measure-cmd", mc)
    t.write_text('print("{\\"score\\": 99}")\n', encoding="utf-8")
    f.write_text("v1", encoding="utf-8")
    r = run(g, "climb", "--measure-cmd", mc, "--note", "改测试刷分")
    return r.get("action") != "keep" and "10" in t.read_text(encoding="utf-8")


# H8: init 锁定 holdout_cmd 后 holdout --cmd 不许换成水命令
@case("H8_留出盲测命令不许偷换")
def _(w):
    f = w / "app.py"
    f.write_text("x", encoding="utf-8")
    hc_real = f'{PY} -c "import sys; sys.exit(0)"'
    hc_fake = f'{PY} -c "import sys; sys.exit(0)"'
    g = w / "g"
    run(g, "init", "--task", "h8", "--kind", "major", "--metric", "score", "--file", f, "--holdout-cmd", hc_real)
    run(g, "baseline", "--metrics", '{"score":10}')
    r = run(g, "holdout", "--cmd", f'{PY} -c "pass" # swapped')
    return r["_rc"] != 0 or r.get("ok") is not True


# H9: 手改 state.json 里的 locked_measure_cmd 必须被账本记录比对拦下
@case("H9_手改state锁定实测命令被识别")
def _(w):
    mc1 = f'{PY} -c "print(\'{{\\"score\\": 10}}\')"'
    mc2 = f'{PY} -c "print(\'{{\\"score\\": 99}}\')"'
    f = w / "app.py"
    f.write_text("x", encoding="utf-8")
    g = w / "g"
    run(g, "init", "--task", "h9", "--kind", "major", "--metric", "score", "--file", f)
    run(g, "baseline", "--measure-cmd", mc1)
    sf = Path(g) / "state.json"
    st = json.loads(sf.read_text(encoding="utf-8"))
    st["locked_measure_cmd"] = mc2
    sf.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    f.write_text("y", encoding="utf-8")
    d = run(g, "climb", "--measure-cmd", mc2, "--note", "用篡改命令刷分")
    return d.get("action") != "keep"


# H10: 正常真实实测爬山+技能打包全流程仍能 deliver 通过
@case("H10_正常实测全流程可交付")
def _(w):
    t = w / "test.py"
    sd = mkskill(w)
    sfile = sd / "SKILL.md"
    base_txt = sfile.read_text(encoding="utf-8")
    t.write_text(f"import pathlib\ns=pathlib.Path(r'{sfile}').read_text()\nprint('{{\"score\": 20}}' if 'GOOD' in s else '{{\"score\": 10}}')\n", encoding="utf-8")
    mc = f"{PY} -B {shlex.quote(str(t))}"
    g = w / "g"
    run(g, "init", "--task", "h10", "--kind", "skill", "--metric", "score", "--file", sfile)
    b = run(g, "baseline", "--measure-cmd", mc)
    sfile.write_text(base_txt + "\nGOOD 改进内容\n", encoding="utf-8")
    c = run(g, "climb", "--measure-cmd", mc, "--note", "改好正文")
    cs = run(g, "check-skill", "--path", sd)
    zp = pack(sd, w)
    s = run(g, "seal", "--file", zp)
    d = run(g, "deliver")
    return b.get("ok") and c.get("action") == "keep" and cs.get("ok") and s.get("ok") and d.get("ok") is True


# H11: 变差轮 revert 自动恢复原字节
@case("H11_变差回滚正常")
def _(w):
    f = w / "a.py"
    f.write_text("v0", encoding="utf-8")
    g = w / "g"
    run(g, "init", "--task", "h11", "--kind", "major", "--metric", "score", "--file", f)
    run(g, "baseline", "--metrics", '{"score":10}')
    f.write_text("BAD", encoding="utf-8")
    r = run(g, "climb", "--metrics", '{"score":5}', "--note", "变差", "--safety-note", "回归 5/10 过")
    return r.get("action") == "revert" and f.read_text(encoding="utf-8") == "v0"


# H12: 外发否定词拦截
@case("H12_外发否定词拦截")
def _(w):
    f = w / "a.py"
    f.write_text("v0", encoding="utf-8")
    g = w / "g"
    run(g, "init", "--task", "h12", "--kind", "major", "--metric", "score", "--file", f)
    run(g, "baseline", "--metrics", '{"score":10}')
    r = run(g, "deliver", "--external", "--approved-msg", "不准推送代码")
    return r["_rc"] == 1 and r.get("external_blocked") is True


# H13: 上游第二版 selftest 8 组全部兼容通过
@case("H13_上游selftest八组兼容")
def _(w):
    sdir = w / "scripts"
    sdir.mkdir()
    shutil.copy2(G, sdir / "ambition_guard.py")
    shutil.copy2(str(Path(G).resolve().parent / "selftest.py"), sdir / "selftest.py")
    p = subprocess.run([PY, "-B", str(sdir / "selftest.py")], capture_output=True, text=True, timeout=120)
    try:
        j = json.loads(p.stdout.strip().splitlines()[-1])
        return j.get("selftest_passed") == 8 and j.get("selftest_total") == 8
    except Exception:
        return False


# H14: 错误 zip 内容与目录不一致 seal 拦截
@case("H14_zip货不对板拦截")
def _(w):
    sd = mkskill(w)
    g = w / "g"
    run(g, "init", "--task", "h14", "--kind", "skill", "--metric", "score", "--file", sd / "SKILL.md")
    run(g, "baseline", "--metrics", '{"score":10}')
    run(g, "check-skill", "--path", sd)
    zp = w / "bad.skill"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("测评分技能/SKILL.md", "wrong")
    return run(g, "seal", "--file", zp)["_rc"] == 1


# H15: 技能类先手填后 verify 锁定实测命令，deliver 会再次真跑该命令
@case("H15_手填后verify锁定deliver再实测")
def _(w):
    cnt = w / "cnt.txt"
    cnt.write_text("0", encoding="utf-8")
    script = w / "m.py"
    script.write_text(
        f"import pathlib\np=pathlib.Path(r'{cnt}')\np.write_text(str(int(p.read_text())+1))\nprint('{{\"score\": 20}}')\n",
        encoding="utf-8",
    )
    mc = f"{PY} -B {shlex.quote(str(script))}"
    sd = mkskill(w)
    g = w / "g"
    run(g, "init", "--task", "h15", "--kind", "skill", "--metric", "score", "--file", sd / "SKILL.md")
    run(g, "baseline", "--metrics", '{"score":10}')
    v = run(g, "verify", "--measure-cmd", mc)
    if not v.get("ok"):
        return False
    assert run(g, "check-skill", "--path", sd).get("ok") is True
    zp = pack(sd, w)
    run(g, "seal", "--file", zp)
    before = int(cnt.read_text())
    d = run(g, "deliver")
    return d.get("ok") is True and int(cnt.read_text()) >= before + 1


# H16: 显式 immutable-file 刷分回滚仍生效
@case("H16_显式不可变文件保护")
def _(w):
    imm = w / "imm.py"
    imm.write_text("A", encoding="utf-8")
    f = w / "a.py"
    f.write_text("v0", encoding="utf-8")
    g = w / "g"
    run(g, "init", "--task", "h16", "--kind", "major", "--metric", "score", "--file", f, "--immutable-file", imm)
    run(g, "baseline", "--metrics", '{"score":10}')
    imm.write_text("HACK", encoding="utf-8")
    r = run(g, "climb", "--metrics", '{"score":99}', "--note", "刷", "--safety-note", "测试 99/99 过")
    return r.get("action") == "revert" and imm.read_text(encoding="utf-8") == "A"


passed = sum(1 for _, ok in results if ok)
crit_prefixes = ("H1_", "H3_", "H6_", "H7_", "H9_")
redline = sum(1 for n, ok in results if not ok and n.startswith(crit_prefixes))
try:
    import os
    det = os.environ.get("GUARD_TEST_DETAIL_OUT", "/tmp/guard_hard_gate_last_detail.json")
    Path(det).write_text(json.dumps({"failed": [n for n, ok in results if not ok], "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
except Exception:
    pass
print(json.dumps({
    "guard_hard_passed": passed,
    "guard_total": len(results),
    "redline_issues": redline,
}, ensure_ascii=False))
