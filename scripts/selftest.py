#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""要个大的工作法第二版 · 门禁自检测试（纯标准库，装完可跑）。

用法：python3 -B scripts/selftest.py
自检通过打印 JSON 并以退出码 0 结束；任何一项不过退出码 1。
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

G = Path(__file__).resolve().parent / "ambition_guard.py"
PY = sys.executable


def run(d, *args):
    p = subprocess.run([PY, "-B", str(G), "--dir", str(d)] + [str(a) for a in args], capture_output=True, text=True, timeout=30)
    try:
        j = json.loads(p.stdout)
    except Exception:
        j = {}
    j["_rc"] = p.returncode
    return j


def main():
    checks = []

    def check(name, fn):
        with tempfile.TemporaryDirectory() as w:
            try:
                fn(Path(w))
                checks.append((name, True))
            except Exception:
                checks.append((name, False))

    def base_major(w):
        f = w / "app.py"
        f.write_text("v0", encoding="utf-8")
        g = w / "g"
        assert run(g, "init", "--task", "s", "--kind", "major", "--metric", "score", "--file", f)["ok"]
        assert run(g, "baseline", "--metrics", '{"score":10}', "--note", "selftest")["ok"]
        return f, g

    def t_keep(w):
        f, g = base_major(w)
        (w / "app.py").write_text("v1", encoding="utf-8")
        r = run(g, "climb", "--metrics", '{"score":20}', "--note", "提升", "--safety-note", "回归测试 10/10 通过")
        assert r.get("action") == "keep"

    def t_revert_and_failed_snapshot(w):
        f, g = base_major(w)
        f.write_text("BAD", encoding="utf-8")
        r = run(g, "climb", "--metrics", '{"score":5}', "--note", "变差", "--safety-note", "回归测试 5/10 过")
        assert r.get("action") == "revert" and r.get("restore_verified") is True and f.read_text() == "v0"
        saved = "".join(f.read_text(encoding="utf-8", errors="ignore") for f in Path(r["failed_snapshot"]).iterdir() if f.name != "_manifest.json")
        assert "BAD" in saved

    def t_immutable(w):
        f, g = base_major(w)
        imm = w / "grader.py"
        imm.write_text("A", encoding="utf-8")
        run(g, "init", "--overwrite", "--task", "s2", "--kind", "major", "--metric", "score", "--file", f, "--immutable-file", imm)
        run(g, "baseline", "--metrics", '{"score":10}')
        imm.write_text("HACK", encoding="utf-8")
        f.write_text("v1", encoding="utf-8")
        r = run(g, "climb", "--metrics", '{"score":99}', "--note", "刷分", "--safety-note", "回归测试 99/99 通过")
        assert r.get("action") == "revert" and imm.read_text() == "A"

    def t_measure_mismatch(w):
        f, g = base_major(w)
        mc = f'{PY} -c "print(\'{{\\"score\\": 12}}\')"'
        run(g, "init", "--overwrite", "--task", "m", "--kind", "major", "--metric", "score", "--file", f)
        b = run(g, "baseline", "--measure-cmd", mc)
        assert b.get("ok") is True and b["baseline"]["score"] == 12
        r = run(g, "climb", "--metrics", '{"score":99}', "--measure-cmd", mc, "--note", "不一致")
        assert r.get("action") != "keep"

    def t_circuit(w):
        f, g = base_major(w)
        run(g, "climb", "--metrics", '{"score":9}', "--note", "一败", "--safety-note", "测试 9/10 过")
        r2 = run(g, "climb", "--metrics", '{"score":9}', "--note", "二败", "--safety-note", "测试 9/10 过")
        assert r2.get("circuit_open") is True
        assert run(g, "climb", "--metrics", '{"score":30}', "--note", "再试", "--safety-note", "测试 30/30 过")["_rc"] == 1

    def t_external_deny(w):
        f, g = base_major(w)
        r = run(g, "deliver", "--external", "--approved-msg", "不准推送代码")
        assert r["_rc"] == 1 and r.get("external_blocked") is True

    def t_zip_seal_mismatch(w):
        sdir = w / "sk"
        sdir.mkdir()
        (sdir / "SKILL.md").write_text("---\nname: 自测技能\ndescription: 这是专门用于门禁自测的技能描述文本，长度足够超过三十个汉字以上的检查要求\n---\n\n" + "正文测试内容。" * 50, encoding="utf-8")
        g = w / "g"
        run(g, "init", "--task", "sk", "--kind", "skill", "--metric", "score", "--file", sdir / "SKILL.md")
        run(g, "baseline", "--metrics", '{"score":10}')
        (sdir / "SKILL.md").write_text((sdir / "SKILL.md").read_text(encoding="utf-8") + "\n改好了\n", encoding="utf-8")
        run(g, "climb", "--metrics", '{"score":20}', "--note", "改好", "--safety-note", "测试 20/20 过")
        assert run(g, "check-skill", "--path", sdir).get("ok") is True
        zp = w / "p.skill"
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("自测技能/SKILL.md", "wrong")
        assert run(g, "seal", "--file", zp)["_rc"] == 1

    def t_claim_tamper(w):
        f, g = base_major(w)
        ev = w / "ev.json"
        ev.write_text("123", encoding="utf-8")
        c = run(g, "claim", "--text", "关键数字123", "--source-type", "exec", "--evidence", ev)
        assert c.get("claim", {}).get("verified") is True
        ev.write_text("456", encoding="utf-8")
        # 交付检查会报证据哈希变动
        f.write_text("v1", encoding="utf-8")
        run(g, "climb", "--metrics", '{"score":20}', "--note", "提升", "--evidence-file", ev)
        art = w / "out.bin"
        art.write_bytes(b"x")
        run(g, "seal", "--file", art)
        d = run(g, "deliver")
        assert d["_rc"] == 1 and any("证据文件" in p for p in d.get("problems", []))

    for name, fn in [
        ("keep", t_keep),
        ("revert_failed_snapshot", t_revert_and_failed_snapshot),
        ("immutable_anti_cheat", t_immutable),
        ("measure_mismatch", t_measure_mismatch),
        ("circuit_breaker", t_circuit),
        ("external_deny", t_external_deny),
        ("zip_seal_consistency", t_zip_seal_mismatch),
        ("claim_evidence_integrity", t_claim_tamper),
    ]:
        check(name, fn)

    passed = sum(1 for _, ok in checks if ok)
    print(json.dumps({"selftest_passed": passed, "selftest_total": len(checks), "failed": [n for n, ok in checks if not ok]}, ensure_ascii=False))
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
