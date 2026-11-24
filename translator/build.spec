# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 单文件打包配置。

在 translator/ 下运行：
    python -m PyInstaller build.spec --noconfirm

ROOT 用 SPECPATH（spec 文件所在目录）推出来，不再写死绝对路径 ——
项目换个盘符就不用改这个文件了。
"""
import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve()
PACKAGING = ROOT.parent / "packaging"

a = Analysis(
    ['launcher.py'],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        (str(ROOT / 'web'), 'web'),
        (str(ROOT / 'models' / 'aliases.json'), 'models'),
    ],
    hiddenimports=[
        'flask', 'werkzeug', 'jinja2', 'click', 'itsdangerous', 'markupsafe',
        'requests', 'urllib3', 'charset_normalizer', 'idna', 'certifi',
        'semantic', 'terms', 'segment', 'deepseek', 'pipeline',
        'numpy', 'onnxruntime', 'tokenizers',
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=['tkinter', 'matplotlib', 'PIL', 'scipy', 'pandas', 'IPython', 'pytest'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name='医文译',
    icon=str(PACKAGING / 'icon.ico'),
    version=str(PACKAGING / 'version_info.txt'),
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=True, disable_windowed_traceback=False,
)
