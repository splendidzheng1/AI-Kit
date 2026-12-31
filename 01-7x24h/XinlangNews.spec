# -*- mode: python ; coding: utf-8 -*-
#
# PyInstaller 打包配置。
#
# 相比旧版的变化：入口已拆分为 ``app/`` 包，PyInstaller 会沿 import 自动收
# 进来，但显式声明 hiddenimports 更稳妥（``keyboard`` 在运行时才导入，尤其
# 需要）。另外旧版用 Pillow 画托盘图标，现已改为 QPainter 矢量绘制，
# Pillow 不再是运行期依赖。
#
# 本地打包：
#     pip install pyinstaller
#     pyinstaller XinlangNews.spec
# 产物位于 dist/XinlangNews.exe。

a = Analysis(
    ['xinlang_news_fetcher.py'],
    pathex=['.'],
    binaries=[],
    datas=[],
    hiddenimports=[
        'keyboard',
        'app',
        'app.theme',
        'app.config',
        'app.logging_setup',
        'app.models',
        'app.net',
        'app.workers',
        'app.icons',
        'app.widgets',
        'app.widgets.buttons',
        'app.widgets.common',
        'app.widgets.news_card',
        'app.widgets.price_card',
        'app.widgets.scroll',
        'app.widgets.tag_filter_bar',
        'app.widgets.titlebar',
        'app.widgets.virtual_list',
        'app.windows',
        'app.windows.main_window',
        'app.windows.mini_window',
        'app.windows.settings_dialog',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='XinlangNews',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
