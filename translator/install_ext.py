"""自动安装 / 更新浏览器扩展。

为什么只能走这条路
------------------
Chrome / Edge 的扩展注册表在 `Secure Preferences` 里，带 HMAC 签名。手改 JSON 会被
判为篡改，扩展直接进入 corrupted 状态被禁用。所以唯一可靠的免 UI 安装方式是
`--load-extension=<目录>` 启动参数——它走的是官方"开发者模式加载已解压扩展"的同一条路。

代价：必须重启浏览器（已运行的实例会忽略新参数）。这里用 `--restore-last-session`
把标签页带回来，把损失降到最低。

扩展 ID 的坑
------------
manifest 里没有 `key` 字段时，扩展 ID 是由**目录绝对路径**哈希出来的。换目录 = 换 ID，
旧配置里会留一个指向旧路径的坏条目。所以这里的判断标准是「让浏览器自己算出 ID」，
而不是硬编码一个 ID。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass

# ---------------------------------------------------------------- 浏览器探测

BROWSERS = {
    "Edge": {
        "exe": [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ],
        "userdata": r"%LOCALAPPDATA%\Microsoft\Edge\User Data",
        "process": "msedge",
        "scheme": "edge",
    },
    "Chrome": {
        "exe": [
            r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        ],
        "userdata": r"%LOCALAPPDATA%\Google\Chrome\User Data",
        "process": "chrome",
        "scheme": "chrome",
    },
    "Brave": {
        "exe": [r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"],
        "userdata": r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data",
        "process": "brave",
        "scheme": "brave",
    },
}


def _expand(p: str) -> str:
    return os.path.expandvars(p)


@dataclass
class Browser:
    name: str
    exe: str
    userdata: str
    process: str
    scheme: str

    @property
    def running(self) -> bool:
        return bool(_pids(self.process))

    @property
    def profiles(self) -> list[str]:
        """返回 Default / Profile 1 / Profile 2 … 的实际目录名。"""
        base = _expand(self.userdata)
        if not os.path.isdir(base):
            return []
        out = []
        for name in os.listdir(base):
            if name == "Default" or name.startswith("Profile "):
                if os.path.isdir(os.path.join(base, name)):
                    out.append(name)
        out.sort(key=lambda n: (n != "Default", n))
        return out


def _pids(process_name: str) -> list[int]:
    """不用 psutil，走 tasklist。"""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {process_name}.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        ).stdout
    except Exception:
        return []
    pids = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].lower().endswith(".exe"):
            try:
                pids.append(int(parts[1]))
            except ValueError:
                pass
    return pids


def find_browsers() -> list[Browser]:
    found = []
    for name, meta in BROWSERS.items():
        exe = next((_expand(p) for p in meta["exe"] if os.path.exists(_expand(p))), None)
        if not exe:
            continue
        found.append(
            Browser(
                name=name,
                exe=exe,
                userdata=_expand(meta["userdata"]),
                process=meta["process"],
                scheme=meta["scheme"],
            )
        )
    return found


# ---------------------------------------------------------------- 安装状态

def _read_secure_prefs(browser: Browser, profile: str) -> dict:
    path = os.path.join(browser.userdata, profile, "Secure Preferences")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def ext_id_from_path(browser: Browser, path: str) -> str | None:
    """让浏览器告诉我们它给这个目录分配了哪个 ID：翻配置找 path 匹配的条目。"""
    target = os.path.normcase(os.path.normpath(path))
    for profile in browser.profiles:
        settings = _read_secure_prefs(browser, profile).get("extensions", {}).get("settings", {})
        for ext_id, cfg in settings.items():
            p = cfg.get("path") or ""
            if not p:
                continue
            # 配置里可能存绝对路径，也可能只存相对 ID 目录
            full = p if os.path.isabs(p) else os.path.join(browser.userdata, profile, "Extensions", p)
            if os.path.normcase(os.path.normpath(full)) == target:
                return ext_id
    return None


def installed_paths(browser: Browser) -> dict[str, str]:
    """{ext_id: path}，只取**用户自己加载的未打包扩展**。

    浏览器自带的内部扩展（edge_pdf / webrtc_internals 之类）也以绝对路径存在
    Program Files 下，必须排除，否则会被误当成"用户装过的扩展"。
    """
    sys_roots = [
        os.path.normcase(os.path.expandvars(r"%ProgramFiles%")),
        os.path.normcase(os.path.expandvars(r"%ProgramFiles(x86)%")),
        os.path.normcase(os.path.expandvars(r"%WINDIR%")),
    ]
    out: dict[str, str] = {}
    for profile in browser.profiles:
        settings = _read_secure_prefs(browser, profile).get("extensions", {}).get("settings", {})
        for ext_id, cfg in settings.items():
            p = cfg.get("path") or ""
            if not os.path.isabs(p):
                continue
            np = os.path.normcase(os.path.normpath(p))
            if any(np.startswith(root + os.sep) for root in sys_roots):
                continue
            out[ext_id] = p
    return out


def check(browser: Browser, ext_dir: str) -> tuple[bool, str]:
    """返回 (是否已装且路径匹配, 说明)。"""
    target = os.path.normcase(os.path.normpath(ext_dir))
    all_installed = installed_paths(browser)
    for ext_id, p in all_installed.items():
        if os.path.normcase(os.path.normpath(p)) == target:
            return True, f"已安装（ID {ext_id}）"
    if all_installed:
        others = "; ".join(f"{i[:8]}… → {p}" for i, p in list(all_installed.items())[:3])
        return False, f"未安装当前目录（配置里另有未打包扩展：{others}）"
    return False, "未安装"


# ---------------------------------------------------------------- 启动 / 关闭

def close_browser(browser: Browser, timeout: float = 25.0) -> bool:
    """先温和关窗，超时再强杀。"""
    if not browser.running:
        return True
    # 温和：向主窗口发 WM_CLOSE
    try:
        subprocess.run(
            ["taskkill", "/IM", f"{browser.process}.exe"],
            capture_output=True, timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except Exception:
        pass
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not browser.running:
            return True
        time.sleep(0.5)
    # 强杀
    try:
        subprocess.run(
            ["taskkill", "/F", "/IM", f"{browser.process}.exe"],
            capture_output=True, timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except Exception:
        pass
    deadline = time.time() + 10
    while time.time() < deadline:
        if not browser.running:
            return True
        time.sleep(0.5)
    return not browser.running


def launch_with_extension(
    browser: Browser, ext_dir: str, *, restore_session: bool = True, url: str | None = None
) -> subprocess.Popen:
    args = [browser.exe, f"--load-extension={ext_dir}"]
    if restore_session:
        args.append("--restore-last-session")
    if url:
        args.append(url)
    return subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        if os.name == "nt" else 0,
    )


# ---------------------------------------------------------------- 主流程

def _ask(prompt: str) -> str:
    """读一行确认；非交互环境按「不继续」处理。

    没有这层保护时，管道 / 计划任务 / 被别的脚本 subprocess 调起来的情况下，
    `input()` 拿不到 stdin 会抛 EOFError，整个安装流程直接崩在这里。
    """
    try:
        return input(prompt).strip().lower()
    except EOFError:
        print()
        return ""


def install(
    ext_dir: str,
    *,
    browser_name: str | None = None,
    assume_yes: bool = False,
    restore_session: bool = True,
    log=print,
) -> int:
    ext_dir = os.path.abspath(ext_dir)
    if not os.path.exists(os.path.join(ext_dir, "manifest.json")):
        log(f"✗ 这个目录里没有 manifest.json：{ext_dir}")
        return 2

    browsers = find_browsers()
    if not browsers:
        log("✗ 没找到 Chrome / Edge / Brave")
        return 2
    if browser_name:
        browsers = [b for b in browsers if b.name.lower() == browser_name.lower()] or browsers[:1]

    for b in browsers:
        log(f"\n检测到 {b.name}")
        log(f"  扩展目录  {ext_dir}")
        ok, detail = check(b, ext_dir)
        log(f"  当前状态  {detail}")

        if ok:
            if assume_yes:
                log("  按 --yes 处理：直接重新加载")
            else:
                again = _ask("  已经装好了，要重新加载一次吗（改了代码后用）？[y/N] ")
                if again != "y":
                    continue

        if b.running and not assume_yes:
            log("\n  安装需要重启浏览器，标签页会自动恢复（未保存的表单会丢）。")
            ans = _ask("  继续？[y/N] ")
            if ans != "y":
                log("  已跳过")
                return 1

        if b.running:
            log("  正在关闭浏览器 …")
            if not close_browser(b):
                log("  ✗ 关不掉，请手动退出浏览器后重试")
                return 3
            log("  已关闭")

        log("  启动浏览器（已加载扩展）…")
        launch_with_extension(b, ext_dir, restore_session=restore_session)
        time.sleep(8)

        ok2, detail2 = check(b, ext_dir)
        log(f"  结果  {detail2}")
        if ok2:
            log("  ✓ 安装成功")
            return 0
        log("  ⚠ 配置里还没看到它。浏览器首次加载未打包扩展需要几秒写盘，稍后再看一次；")
        log("    若仍没有，多半是「开发者模式」关着 —— 到扩展页把右上角开关打开。")
        return 4
    return 0


def install_and_relaunch(
    ext_dir: str,
    *,
    browser_name: str | None = None,
    wait_before_close: float = 3.0,
    log=None,
) -> int:
    """给 Web UI 用的非交互版本：等几秒 → 关浏览器 → 带扩展重开 → 打开结果页。

    为什么单独一个：浏览器里点「一键安装」时，Flask 服务并不在浏览器里，
    但用户的页面会随浏览器一起消失。所以这里先等几秒（让前端显示倒计时），
    再关掉、重开，最后自动打开一个结果页告诉用户成没成。

    这个函数由 server.py 用 detached 进程启动，Flutter 退出也不影响它。
    """
    import io

    ext_dir = os.path.abspath(ext_dir)
    lines: list[str] = []

    def say(msg: str) -> None:
        lines.append(msg)
        if log:
            log(msg)

    browsers = find_browsers()
    if browser_name:
        browsers = [b for b in browsers if b.name.lower() == browser_name.lower()] or browsers[:1]
    if not browsers:
        say("没找到 Chrome / Edge / Brave")

    target = browsers[0] if browsers else None
    ok = False
    detail = ""

    if target:
        say(f"目标浏览器：{target.name}")
        say(f"扩展目录：{ext_dir}")
        if os.path.exists(os.path.join(ext_dir, "manifest.json")):
            if wait_before_close > 0:
                time.sleep(wait_before_close)
            if target.running:
                say("正在关闭浏览器…")
                if close_browser(target):
                    say("已关闭")
                else:
                    say("关不掉，请手动退出浏览器后重试")
                    target = None
            if target:
                say("重新启动浏览器（已加载扩展）…")
                launch_with_extension(target, ext_dir, restore_session=True)
                time.sleep(8)
                ok, detail = check(target, ext_dir)
                say(detail)
        else:
            detail = f"这个目录里没有 manifest.json：{ext_dir}"
            say(detail)

    # 结果页：不开服务也能看，纯静态
    report = _write_report(ok, detail, lines)
    if target and report:
        try:
            subprocess.Popen(
                [target.exe, report],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.DETACHED_PROCESS if os.name == "nt" else 0,
            )
        except Exception:
            pass
    return 0 if ok else 4


def _write_report(ok: bool, detail: str, lines: list[str]) -> str | None:
    """把结果写成一个本地 HTML，浏览器重开后直接打开它。"""
    import html as _html

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "glossary", "_扩展安装结果.html")
    path = os.path.abspath(path)
    accent = "#0d9488" if ok else "#b45309"
    title = "扩展装好了" if ok else "扩展没装上"
    body = "".join(
        f"<div class='line'>{_html.escape(s)}</div>" for s in lines
    ) or "<div class='line'>（无输出）</div>"
    doc = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{title}</title><style>
body{{margin:0;background:#f6f7f9;color:#16191f;
font:15px/1.75 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif;
display:grid;place-items:center;min-height:100vh}}
.card{{background:#fff;border:1px solid #e4e7ec;border-radius:14px;padding:28px 32px;
max-width:640px;box-shadow:0 4px 24px rgba(16,24,40,.07)}}
h1{{font-size:20px;margin:0 0 6px;color:{accent}}}
.sub{{color:#6b7280;font-size:13px;margin:0 0 18px}}
.line{{font:13px/1.9 ui-monospace,Consolas,monospace;color:#374151;
border-left:2px solid {accent};padding:2px 0 2px 12px;margin:3px 0}}
.tip{{margin-top:20px;padding:12px 14px;background:#f6f7f9;border-radius:9px;
font-size:13px;color:#6b7280;line-height:1.7}}
</style></head><body><div class="card">
<h1>{title}</h1>
<p class="sub">{_html.escape(detail)}</p>
{body}
<div class="tip">扩展图标可能在地址栏右边的拼图菜单里，点开拼图、在「医文译」旁边点图钉即可固定到工具栏。<br>
第一次用要先在扩展设置里填 DeepSeek API Key。<br>
已经打开的标签页需要刷新一次，扩展才会注入。</div>
</div></body></html>"""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(doc)
        return path
    except Exception:
        return None


if __name__ == "__main__":
    _positional = [a for a in sys.argv[1:] if not a.startswith("--")]
    _target = _positional[0] if _positional else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "extension"
    )
    if "--relaunch" in sys.argv:
        raise SystemExit(install_and_relaunch(_target))
    raise SystemExit(install(_target, assume_yes="--yes" in sys.argv))
