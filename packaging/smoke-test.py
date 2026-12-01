"""分发包冒烟测试：对已解压的包跑一遍关键接口。

用法： python smoke-test.py [base_url]
"""
import json
import sys
import time

import requests

B = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8770"
fails = []


def check(name, cond, detail=""):
    mark = "OK  " if cond else "FAIL"
    print(f"  [{mark}] {name}  {detail}")
    if not cond:
        fails.append(name)


print("=" * 56)
print("  分发包冒烟测试  " + B)
print("=" * 56)

r = requests.get(B + "/", timeout=11)
check("首页", r.status_code == 200 and "extBtn" in r.text, f"{len(r.text)}B")

info = requests.get(B + "/api/info", timeout=11).json()
check("术语库加载", info.get("terms") == 41969, f"terms={info.get('terms')}")
check("术语库指向包内", "glossary" in info.get("glossary_dir", ""), info.get("glossary_dir", ""))

ext = requests.get(B + "/api/extension", timeout=31).json()
check("扩展可安装", ext.get("can_auto_install") is True)
check("扩展指向包内", ext.get("ext_dir", "").endswith("extension"), ext.get("ext_dir", ""))

sem = requests.get(B + "/api/semantic/status", timeout=11).json()
print(f"  [i   ] 语义层 ready={sem.get('ready')}  {str(sem.get('note'))[:70]}")

txt = (
    "Patients with chronic kidney disease receiving pembrolizumab had a higher incidence "
    "of acute kidney injury (hazard ratio 1.84, 95% CI 1.21-2.79)."
)
job = requests.post(B + "/api/translate", data={"text": txt, "dry_run": "1"}, timeout=61).json()
if "job_id" not in job:
    check("翻译任务创建", False, str(job))
else:
    for _ in range(80):
        p = requests.get(B + f"/api/progress/{job['job_id']}", timeout=11).json()
        if p["status"] in ("done", "error"):
            break
        time.sleep(0.4)
    check("翻译完成", p["status"] == "done", f"{p['done']}/{p['total']} {p.get('error','')}")
    res = requests.get(B + f"/api/result/{job['job_id']}", timeout=21).json()
    blk = (res.get("blocks") or [{}])[0]
    # dry_run 下译文是原文回显，miss 必然全亮 —— 真正能证明注入的是命中的术语对
    hit_pairs = blk.get("terms") or []
    check("术语注入生效", len(hit_pairs) > 0,
          f"{len(hit_pairs)} 条：" + ", ".join(f"{a}→{b}" for a, b in hit_pairs[:4]))
    rep = res.get("report") or {}
    check("报告有术语统计", rep.get("terms_hit", 0) > 0, f"terms_hit={rep.get('terms_hit')}")
    check("输出文件齐全", set((res.get("paths") or {}).keys()) >= {"bilingual", "target", "report"},
          str(list((res.get("paths") or {}).keys())))

print()
if fails:
    print(f"失败 {len(fails)} 项：{fails}")
    sys.exit(1)
print("全部通过")
