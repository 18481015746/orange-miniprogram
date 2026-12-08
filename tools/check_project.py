# -*- coding: utf-8 -*-
"""
项目自检脚本

用法（在项目根目录执行）：
    python tools/check_project.py

每次开始工作前跑一遍，30 秒内知道：
- 工具链是否正常
- 项目文件是否齐全
- 后端是否在线
- 数据库里有多少订单

全绿就可以开工，有红叉先修。
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# --- 关键文件清单 ---
REQUIRED = [
    "app.js",
    "app.json",
    "app.wxss",
    "project.config.json",
    "utils/config.js",
    "utils/goods.js",
    "utils/device.js",
    "utils/queue.js",
    "utils/prices.js",
    "pages/index/index.js",
    "pages/index/index.wxml",
    "pages/index/index.json",
    "pages/detail/detail.js",
    "pages/order/order.js",
    "pages/orders/orders.js",
    "pages/track/track.js",
    "server/server.py",
    "server/smoke_test.py",
]

ENDPOINTS = [
    ("HTTP  8000", "http://127.0.0.1:8000/api/health"),
]

ok_count = 0
bad_count = 0


def ok(msg):
    global ok_count
    ok_count += 1
    print("  [OK]   " + msg)


def bad(msg):
    global bad_count
    bad_count += 1
    print("  [!!]   " + msg)


def which(cmd):
    return shutil.which(cmd)


def version_of(cmd, args):
    """跑一个命令拿版本号，失败返回 None。

    注意：Windows 下 npm 其实是 npm.cmd，subprocess 不能直接执行，
    必须经由 cmd /c 包一层。
    """
    path = which(cmd)
    if not path:
        return None
    try:
        if path.lower().endswith((".cmd", ".bat")):
            argv = ["cmd", "/c", path] + args
        else:
            argv = [path] + args
        out = subprocess.run(
            argv,
            capture_output=True, text=True, timeout=15,
            encoding="utf-8", errors="ignore",
        )
        line = (out.stdout or out.stderr).strip().splitlines()
        return line[0] if line else None
    except Exception:
        return None


def check_tools():
    print("\n[1] 工具链")
    targets = [
        ("git", ["--version"]),
        ("node", ["--version"]),
        ("npm", ["--version"]),
        ("python", ["--version"]),
    ]
    for name, args in targets:
        path = which(name)
        if not path:
            bad("%-7s 未找到" % name)
            continue
        ver = version_of(name, args)
        if ver:
            ok("%-7s %s" % (name, ver))
        else:
            bad("%-7s 存在但没响应" % name)


def check_files():
    print("\n[2] 项目文件")
    missing = []
    for rel in REQUIRED:
        full = os.path.join(BASE, rel)
        if not os.path.isfile(full):
            missing.append(rel)
    if missing:
        bad("缺失 %d 个文件：" % len(missing))
        for m in missing:
            print("         - " + m)
    else:
        ok("关键文件齐全（%d 个）" % len(REQUIRED))

    # .gitignore 里绝对不能漏掉的东西
    gi = os.path.join(BASE, ".gitignore")
    if os.path.isfile(gi):
        body = open(gi, encoding="utf-8").read()
        need = ["server/data/", "server/certs/"]
        lack = [n for n in need if n not in body]
        if lack:
            bad(".gitignore 缺少敏感目录：" + ", ".join(lack))
        else:
            ok(".gitignore 已排除数据库和证书")
    else:
        bad("没有 .gitignore")


def check_backend():
    print("\n[3] 后端服务")
    for name, url in ENDPOINTS:
        try:
            with urllib.request.urlopen(url, timeout=4) as r:
                data = json.loads(r.read().decode("utf-8"))
            ok("%s 在线（%s）" % (name, data.get("time", "")))
        except Exception:
            bad("%s 离线 —— 双击 server\\启动后台.bat 再试" % name)


def check_db():
    print("\n[4] 数据库")
    db = os.path.join(BASE, "server", "data", "intents.db")
    if not os.path.isfile(db):
        bad("数据库不存在（第一次启动后端时会自动创建）")
        return

    size_kb = os.path.getsize(db) / 1024
    try:
        conn = sqlite3.connect(db)
        total = conn.execute("SELECT COUNT(*) FROM intents").fetchone()[0]
        pending = conn.execute(
            "SELECT COUNT(*) FROM intents WHERE status NOT IN ('completed','cancelled')"
        ).fetchone()[0]
        conn.close()
        ok("数据库 %.0f KB，共 %d 单（进行中 %d）" % (size_kb, total, pending))
    except Exception as e:
        bad("读取失败：%s" % e)


def check_prices():
    print("\n[5] 价格表")
    print("  （需要后端在线）")


def main():
    print("=" * 50)
    print("  橘子项目 · 自检")
    print("  目录：" + BASE)
    print("=" * 50)

    check_tools()
    check_files()
    check_backend()
    check_db()

    print("\n" + "=" * 50)
    if bad_count == 0:
        print("  全部正常（%d 项通过），可以开工" % ok_count)
    else:
        print("  通过 %d 项，有问题 %d 项 —— 先修红叉" % (ok_count, bad_count))
    print("=" * 50 + "\n")
    return 0 if bad_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
