"""把分发包作为 Release 资产上传。

两个坑都在这里绕开了：

1. `gh release upload` 在 Windows 上会把文件名里的中文吞掉
   （`医文译-扩展-v0.2.3.zip` 传上去变成 `-.-v0.2.3.zip`）。
2. 就算自己打 API、把 name 严格按 UTF-8 百分号编码，GitHub 服务端也会把
   非 ASCII 字符剥掉 —— Release 资产名只认 ASCII。

所以资产名一律用英文，中文对应关系写在 release notes 里。
本脚本支持 `路径=资产名` 显式指定；不指定就取 basename。

用法（需要 GH_TOKEN 环境变量）：
    python upload-assets.py v1.0.0 "医文译-基础版-v1.0.zip=yiwen-yi-v1.0-lite.zip"
"""
from __future__ import annotations

import os
import sys

import requests

OWNER = "mahe-404"
REPO = "yiwen-yi"
API = "https://api.github.com"
UPLOADS = "https://uploads.github.com"


def gh(path, **kw):
    token = os.environ["GH_TOKEN"]
    headers = kw.pop("headers", {})
    headers["Authorization"] = f"Bearer {token}"
    headers["Accept"] = "application/vnd.github+json"
    return requests.request(kw.pop("method", "GET"), API + path, headers=headers, **kw)


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    tag, specs = sys.argv[1], sys.argv[2:]
    if not os.environ.get("GH_TOKEN"):
        print("缺 GH_TOKEN")
        return 2

    rel = gh(f"/repos/{OWNER}/{REPO}/releases/tags/{tag}")
    if rel.status_code != 200:
        print(f"取不到 release {tag}: {rel.status_code} {rel.text[:200]}")
        return 3
    rid = rel.json()["id"]
    existing = {a["name"]: a["id"] for a in rel.json().get("assets", [])}
    print(f"release {tag}  id={rid}  已有资产 {len(existing)} 个")

    for spec in specs:
        path, _, name = spec.partition("=")
        name = name or os.path.basename(path)
        if not os.path.isfile(path):
            print(f"  跳过 {name}：文件不存在")
            continue
        size = os.path.getsize(path)
        if name in existing:  # 重跑时先删旧的
            gh(f"/repos/{OWNER}/{REPO}/releases/assets/{existing[name]}", method="DELETE")
            print(f"  删掉同名旧资产 {name}")

        print(f"  上传 {name}  {size / 1048576:.1f} MB …", flush=True)
        token = os.environ["GH_TOKEN"]
        with open(path, "rb") as fh:
            r = requests.post(
                f"{UPLOADS}/repos/{OWNER}/{REPO}/releases/{rid}/assets",
                params={"name": name},
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/zip",
                    "Content-Length": str(size),
                },
                data=fh,
                timeout=(30, 3600),
            )
        if r.status_code in (200, 201):
            got = r.json()
            print(f"    OK  {got['name']}  {got['size'] / 1048576:.1f} MB")
            print(f"    {got['browser_download_url']}")
        else:
            print(f"    失败 {r.status_code}: {r.text[:300]}")
            return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
