# -*- coding: utf-8 -*-
"""
山里红果园 —— 后端（v0.3）

只用 Python 标准库，不需要安装任何依赖。

启动：
    python server.py

管理后台：
    http://127.0.0.1:8000/admin   （需要先用账号登录）

默认管理员：guan / orange2026
    ⚠️ 上线前必须改掉，改法见 README
"""
import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import socket
import sqlite3
import ssl
import threading
import time
import urllib.parse
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ---------------- 配置 ----------------
# 局域网真机调试时设 HOST=0.0.0.0；默认只听本机
HOST = os.environ.get('HOST', '127.0.0.1')
PORT = 8000
HTTPS_PORT = 8443
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_DIR = os.path.join(BASE_DIR, 'data')
DB_PATH = os.path.join(DB_DIR, 'intents.db')
CERT_PATH = os.path.join(BASE_DIR, 'certs', 'server.crt')
KEY_PATH = os.path.join(BASE_DIR, 'certs', 'server.key')

# 管理员账号密码不再写死在源码里，优先从环境变量读取：
#   ADMIN_USERNAME  管理员账号（默认 18481015746）
#   ADMIN_PASSWORD  初始密码。不设置时，首次启动会随机生成并写入
#                   server/data/initial_password.txt
ADMIN_USERNAME = os.environ.get('ADMIN_USERNAME', '18481015746')
ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD', '')
SESSION_TTL = 12 * 3600          # 登录有效期 12 小时
PAGE_SIZE_DEFAULT = 20
PAGE_SIZE_MAX = 100

PHONE_RE = re.compile(r'^1\d{10}$')
SESSIONS = {}                    # token -> {'user': str, 'exp': float}

LOCK_THRESHOLD = 3               # 连续失败几次锁定
LOCK_SECONDS = 24 * 3600         # 锁定时长：24 小时

# 订单状态流转
STATUS_FLOW = [
    ('submitted', '已提交', '等待商家确认'),
    ('confirmed', '已确认', '商家已接单，正在采摘打包'),
    ('shipped', '已发货', '货物已发出，运输中'),
    ('arrived', '已到达', '货物已到达，请及时签收'),
    ('completed', '已完成', '交易完成'),
]
STATUS_LABELS = {k: label for k, label, _ in STATUS_FLOW}
STATUS_LABELS['cancelled'] = '已取消'
STATUS_KEYS = [k for k, _, _ in STATUS_FLOW] + ['cancelled']

# 客户可以自己取消的状态（发货之后就不行了）
CUSTOMER_CANCELABLE = ('submitted', 'confirmed')

# 长轮询：订单有任何变化就 +1，客户端的挂起请求据此立刻返回
ORDER_VERSION = 0
WATCH_SECONDS = 25


def bump_order_version():
    global ORDER_VERSION
    ORDER_VERSION += 1


# 价格表：作为数据库初始值。运行时以数据库为准，可在后台改价
PRICE_TABLE = {
    'wogan': 2.2,
    'shatangju': 1.8,
    'papagan': 2.8,
    'aiyuan': 3.0,
    'nanfeng': 1.5,
}

GOODS_NAMES = {
    'wogan': '武鸣沃柑',
    'shatangju': '四会砂糖橘',
    'papagan': '春见耙耙柑',
    'aiyuan': '爱媛 38 号果冻橙',
    'nanfeng': '南丰蜜橘',
}

SHIPPING_FEE = 0.0   # 当前活动：包邮

# 货物到达后，客户多久不确认就自动完成
AUTO_COMPLETE_DAYS = 7
AUTO_CHECK_INTERVAL = 300   # 后台每 5 分钟检查一次


def mask_phone(phone):
    """日志脱敏：13800001234 -> 138****1234"""
    s = str(phone or '')
    if len(s) == 11 and s.isdigit():
        return s[:3] + '****' + s[-4:]
    return '*' * len(s) if s else ''


def mask_name(name):
    """日志脱敏：王先生 -> 王**"""
    s = str(name or '')
    return (s[0] + '**') if s else ''


# ---------------- 密码 ----------------
def hash_password(password, salt_hex=None):
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, 120000)
    return salt.hex(), dk.hex()


def verify_password(password, salt_hex, hash_hex):
    _, calc = hash_password(password, salt_hex)
    return hmac.compare_digest(calc, hash_hex)


# ---------------- 数据库 ----------------
def get_conn():
    os.makedirs(DB_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS intents (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            ext_id      TEXT,
            goods_id    TEXT,
            goods_name  TEXT,
            name        TEXT,
            phone       TEXT,
            qty         REAL,
            unit        TEXT,
            expect_date TEXT,
            note        TEXT,
            created_at  TEXT,
            client_ip   TEXT
        )
    """)

    # 迁移：补齐后加的列
    cols = [r[1] for r in conn.execute('PRAGMA table_info(intents)').fetchall()]
    migrations = [
        ('contacted', 'INTEGER DEFAULT 0'),
        ('status', "TEXT DEFAULT 'submitted'"),
        ('eta', "TEXT DEFAULT ''"),
        ('status_updated_at', "TEXT DEFAULT ''"),
        ('client_key', "TEXT DEFAULT ''"),
        ('address', "TEXT DEFAULT ''"),
        ('tracking', "TEXT DEFAULT ''"),
        ('unit_price', 'REAL DEFAULT 0'),
        ('total_price', 'REAL DEFAULT 0'),
        ('shipping_fee', 'REAL DEFAULT 0'),
        ('completed_by', "TEXT DEFAULT ''"),
        ('arrived_at', "TEXT DEFAULT ''"),
    ]
    for col, decl in migrations:
        if col not in cols:
            conn.execute('ALTER TABLE intents ADD COLUMN %s %s' % (col, decl))
            print('  迁移：已添加 %s 列' % col)

    # 防重复提交：ext_id 唯一（空字符串不算）
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_intents_ext
        ON intents(ext_id) WHERE ext_id <> ''
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            username   TEXT PRIMARY KEY,
            salt       TEXT NOT NULL,
            pwd_hash   TEXT NOT NULL,
            created_at TEXT
        )
    """)

    # 登录失败记录：错 3 次锁 24 小时
    conn.execute("""
        CREATE TABLE IF NOT EXISTS login_attempts (
            username     TEXT PRIMARY KEY,
            fails        INTEGER DEFAULT 0,
            locked_until REAL DEFAULT 0,
            updated_at   TEXT
        )
    """)

    # 价格表：后台可改，前端拉最新
    conn.execute("""
        CREATE TABLE IF NOT EXISTS prices (
            goods_id   TEXT PRIMARY KEY,
            price      REAL NOT NULL,
            updated_at TEXT
        )
    """)

    conn.commit()
    conn.close()
    seed_admin()
    seed_prices()


def seed_prices():
    """价格表为空时，用默认价格填充。"""
    conn = get_conn()
    count = conn.execute('SELECT COUNT(*) AS c FROM prices').fetchone()['c']
    if count == 0:
        now = time.strftime('%Y-%m-%d %H:%M:%S')
        for goods_id, price in PRICE_TABLE.items():
            conn.execute(
                'INSERT INTO prices (goods_id, price, updated_at) VALUES (?, ?, ?)',
                (goods_id, price, now)
            )
        conn.commit()
    conn.close()


def get_prices():
    conn = get_conn()
    rows = conn.execute('SELECT goods_id, price FROM prices').fetchall()
    conn.close()
    return {r['goods_id']: r['price'] for r in rows}


def set_prices(mapping):
    """批量改价，返回实际改动的条目数。"""
    now = time.strftime('%Y-%m-%d %H:%M:%S')
    changed = 0
    conn = get_conn()
    for goods_id, price in mapping.items():
        if goods_id not in GOODS_NAMES:
            continue
        try:
            price = round(float(price), 2)
        except (TypeError, ValueError):
            continue
        if price <= 0 or price > 10000:
            continue
        conn.execute(
            'INSERT INTO prices (goods_id, price, updated_at) VALUES (?, ?, ?) '
            'ON CONFLICT(goods_id) DO UPDATE SET price = ?, updated_at = ?',
            (goods_id, price, now, price, now)
        )
        changed += 1
    conn.commit()
    conn.close()
    return changed


def seed_admin():
    """确保只有一个管理员账号。密码优先取环境变量，否则首次随机生成。"""
    conn = get_conn()
    row = conn.execute('SELECT username FROM users WHERE username = ?',
                       (ADMIN_USERNAME,)).fetchone()

    if not row:
        password = ADMIN_PASSWORD
        generated = False
        if not password:
            password = secrets.token_urlsafe(9)   # 约 12 个字符
            generated = True

        salt, h = hash_password(password)
        conn.execute(
            'INSERT INTO users (username, salt, pwd_hash, created_at) VALUES (?, ?, ?, ?)',
            (ADMIN_USERNAME, salt, h, time.strftime('%Y-%m-%d %H:%M:%S'))
        )

        if generated:
            os.makedirs(DB_DIR, exist_ok=True)
            path = os.path.join(DB_DIR, 'initial_password.txt')
            with open(path, 'w', encoding='utf-8') as f:
                f.write('管理员账号：%s\n初始密码：%s\n\n'
                        '此密码只在第一次创建时生成。登录后请立刻修改，并删除本文件。\n'
                        % (ADMIN_USERNAME, password))
            print('  已创建管理员 %s，随机初始密码已写入：%s' % (ADMIN_USERNAME, path))
        else:
            print('  已按环境变量 ADMIN_PASSWORD 创建管理员：%s' % ADMIN_USERNAME)

    removed = conn.execute('DELETE FROM users WHERE username <> ?', (ADMIN_USERNAME,)).rowcount
    if removed:
        print('  已移除其他账号 %d 个（只允许 %s 登录）' % (removed, ADMIN_USERNAME))

    conn.commit()
    conn.close()


def find_user(username):
    conn = get_conn()
    row = conn.execute('SELECT * FROM users WHERE username = ?', (username,)).fetchone()
    conn.close()
    return dict(row) if row else None


# ---------------- 登录限流 ----------------
def lock_remaining(username):
    """剩余锁定秒数；0 表示没锁。"""
    conn = get_conn()
    row = conn.execute('SELECT locked_until FROM login_attempts WHERE username = ?',
                       (username,)).fetchone()
    conn.close()
    if not row:
        return 0
    left = row['locked_until'] - time.time()
    return left if left > 0 else 0


def fail_count(username):
    conn = get_conn()
    row = conn.execute('SELECT fails FROM login_attempts WHERE username = ?',
                       (username,)).fetchone()
    conn.close()
    return row['fails'] if row else 0


def register_failure(username):
    """记一次失败。返回 (已失败次数, 是否刚刚被锁定)。"""
    fails = fail_count(username) + 1
    locked = False
    locked_until = 0

    if fails >= LOCK_THRESHOLD:
        locked = True
        locked_until = time.time() + LOCK_SECONDS
        fails = 0   # 归零：24 小时后再给 3 次机会

    conn = get_conn()
    conn.execute(
        'INSERT INTO login_attempts (username, fails, locked_until, updated_at) '
        'VALUES (?, ?, ?, ?) '
        'ON CONFLICT(username) DO UPDATE SET fails = ?, locked_until = ?, updated_at = ?',
        (username, fails, locked_until, time.strftime('%Y-%m-%d %H:%M:%S'),
         fails, locked_until, time.strftime('%Y-%m-%d %H:%M:%S'))
    )
    conn.commit()
    conn.close()
    return fails, locked


def clear_failures(username=None):
    """登录成功或手动解锁时清空记录。username 为空则清空全部。"""
    conn = get_conn()
    if username:
        conn.execute('DELETE FROM login_attempts WHERE username = ?', (username,))
    else:
        conn.execute('DELETE FROM login_attempts')
    conn.commit()
    conn.close()


def human_duration(seconds):
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m = rem // 60
    if h >= 1:
        return '%d 小时 %d 分钟' % (h, m)
    return '%d 分钟' % max(1, m)


def set_password(username, new_password):
    salt, h = hash_password(new_password)
    conn = get_conn()
    conn.execute('UPDATE users SET salt = ?, pwd_hash = ? WHERE username = ?', (salt, h, username))
    conn.commit()
    conn.close()


# ---------------- 业务查询 ----------------
def save_intent(data, client_ip, unit_price, total_price, shipping_fee):
    """返回 (id, 是否重复)。ext_id 相同视为重复提交，直接返回已有记录。"""
    ext = str(data.get('id', '') or '')
    conn = get_conn()

    if ext:
        row = conn.execute('SELECT id FROM intents WHERE ext_id = ?', (ext,)).fetchone()
        if row:
            conn.close()
            return row['id'], True

    try:
        cur = conn.execute("""
            INSERT INTO intents
                (ext_id, goods_id, goods_name, name, phone, qty, unit,
                 expect_date, note, created_at, client_ip,
                 status, eta, status_updated_at, client_key, address,
                 unit_price, total_price, shipping_fee)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            ext,
            str(data.get('goodsId', '')),
            str(data.get('goodsName', '')),
            str(data.get('name', '')).strip(),
            str(data.get('phone', '')).strip(),
            float(data.get('qty', 0) or 0),
            str(data.get('unit', '')),
            str(data.get('date', '') or ''),
            str(data.get('note', '') or ''),
            time.strftime('%Y-%m-%d %H:%M:%S'),
            client_ip,
            'submitted',
            '',
            time.strftime('%Y-%m-%d %H:%M:%S'),
            str(data.get('clientKey', '') or ''),
            str(data.get('address', '') or '').strip(),
            unit_price,
            total_price,
            shipping_fee,
        ))
        conn.commit()
        rowid = cur.lastrowid
        conn.close()
        bump_order_version()
        return rowid, False
    except sqlite3.IntegrityError:
        # 并发情况下唯一索引兜底
        row = conn.execute('SELECT id FROM intents WHERE ext_id = ?', (ext,)).fetchone()
        conn.close()
        return (row['id'] if row else 0), True


def list_intents(page=1, size=PAGE_SIZE_DEFAULT, only_uncontacted=False):
    size = max(1, min(PAGE_SIZE_MAX, int(size)))
    page = max(1, int(page))
    offset = (page - 1) * size
    where = 'WHERE contacted = 0' if only_uncontacted else ''

    conn = get_conn()
    total = conn.execute('SELECT COUNT(*) AS c FROM intents ' + where).fetchone()['c']
    all_count = conn.execute('SELECT COUNT(*) AS c FROM intents').fetchone()['c']
    pending = conn.execute('SELECT COUNT(*) AS c FROM intents WHERE contacted = 0').fetchone()['c']

    rows = [dict(r) for r in conn.execute(
        'SELECT * FROM intents ' + where + ' ORDER BY id DESC LIMIT ? OFFSET ?',
        (size, offset)
    ).fetchall()]
    conn.close()

    pages = max(1, (total + size - 1) // size)
    return {
        'items': rows,
        'page': page,
        'size': size,
        'pages': pages,
        'total': total,
        'all': all_count,
        'pending': pending,
    }


def all_intents():
    conn = get_conn()
    rows = [dict(r) for r in conn.execute('SELECT * FROM intents ORDER BY id DESC').fetchall()]
    conn.close()
    return rows


def set_contacted(row_id, contacted):
    conn = get_conn()
    cur = conn.execute('UPDATE intents SET contacted = ? WHERE id = ?',
                       (1 if contacted else 0, row_id))
    conn.commit()
    changed = cur.rowcount
    conn.close()
    return changed > 0


# ---------------- 订单查询与流转 ----------------
def public_order(d):
    """给客户看的订单：手机号脱敏，去掉内部字段。"""
    return {
        'id': d['id'],
        'goodsId': d['goods_id'],
        'goodsName': d['goods_name'],
        'name': d['name'],
        'phone': mask_phone(d['phone']),
        'qty': d['qty'],
        'unit': d['unit'],
        'note': d['note'] or '',
        'address': d['address'] or '',
        'tracking': d['tracking'] or '',
        'unitPrice': d['unit_price'],
        'totalPrice': d['total_price'],
        'shippingFee': d['shipping_fee'],
        'expectDate': d['expect_date'] or '',
        'createdAt': d['created_at'],
        'status': d['status'] or 'submitted',
        'statusLabel': STATUS_LABELS.get(d['status'] or 'submitted', '已提交'),
        'eta': d['eta'] or '',
        'statusUpdatedAt': d['status_updated_at'] or '',
        'completedBy': d['completed_by'] or '',
    }


def orders_by_key(client_key):
    conn = get_conn()
    rows = [dict(r) for r in conn.execute(
        'SELECT * FROM intents WHERE client_key = ? ORDER BY id DESC',
        (client_key,)).fetchall()]
    conn.close()
    return rows


def orders_by_phone(phone):
    conn = get_conn()
    rows = [dict(r) for r in conn.execute(
        'SELECT * FROM intents WHERE phone = ? ORDER BY id DESC',
        (phone,)).fetchall()]
    conn.close()
    return rows


def get_order_by_id(order_id):
    conn = get_conn()
    row = conn.execute('SELECT * FROM intents WHERE id = ?', (order_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def update_order(order_id, status=None, eta=None, tracking=None, completed_by=None):
    sets, args = [], []
    now = time.strftime('%Y-%m-%d %H:%M:%S')
    if status is not None:
        sets.append('status = ?')
        args.append(status)
    if eta is not None:
        sets.append('eta = ?')
        args.append(eta)
    if tracking is not None:
        sets.append('tracking = ?')
        args.append(tracking)
    if completed_by is not None:
        sets.append('completed_by = ?')
        args.append(completed_by)
    if status == 'arrived':
        # 记下到达时间，用于「7 天未确认自动完成」
        sets.append('arrived_at = ?')
        args.append(now)
    if not sets:
        return False
    sets.append('status_updated_at = ?')
    args.append(now)
    args.append(order_id)

    conn = get_conn()
    cur = conn.execute('UPDATE intents SET ' + ', '.join(sets) + ' WHERE id = ?', args)
    conn.commit()
    changed = cur.rowcount
    conn.close()
    if changed:
        bump_order_version()
    return changed > 0


def auto_complete_orders():
    """到达超过 N 天仍未确认的订单，自动标为完成。返回被处理的订单号列表。"""
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, arrived_at FROM intents "
        "WHERE status = 'arrived' AND arrived_at <> ''"
    ).fetchall()

    now_ts = time.time()
    now_str = time.strftime('%Y-%m-%d %H:%M:%S')
    done = []

    for r in rows:
        try:
            ts = time.mktime(time.strptime(r['arrived_at'], '%Y-%m-%d %H:%M:%S'))
        except Exception:
            continue
        if now_ts - ts >= AUTO_COMPLETE_DAYS * 86400:
            conn.execute(
                "UPDATE intents SET status = 'completed', completed_by = 'auto', "
                "status_updated_at = ? WHERE id = ?",
                (now_str, r['id'])
            )
            done.append(r['id'])

    conn.commit()
    conn.close()

    if done:
        bump_order_version()
        print('  超时自动完成 %d 单：%s' % (len(done), done))
    return done


def auto_complete_worker():
    """后台线程：定期检查超时订单。"""
    while True:
        try:
            auto_complete_orders()
        except Exception as e:
            print('  自动完成检查出错：%s' % e)
        time.sleep(AUTO_CHECK_INTERVAL)


def order_matches(row, key=None, phone=None, name=None):
    """判断查询者有没有权限看这条订单。"""
    if key and row['client_key'] and row['client_key'] == key:
        return True
    if phone and name and row['phone'] == phone and row['name'] == name:
        return True
    return False


# ---------------- 会话 ----------------
def create_session(username):
    token = secrets.token_urlsafe(32)
    SESSIONS[token] = {'user': username, 'exp': time.time() + SESSION_TTL}
    return token


def get_session(token):
    if not token:
        return None
    item = SESSIONS.get(token)
    if not item:
        return None
    if item['exp'] < time.time():
        SESSIONS.pop(token, None)
        return None
    return item['user']


def drop_session(token):
    SESSIONS.pop(token, None)


def drop_user_sessions(username):
    """改密码后让该用户所有会话失效，强制重新登录。"""
    for t in [k for k, v in SESSIONS.items() if v['user'] == username]:
        SESSIONS.pop(t, None)


# ---------------- 页面 ----------------
LOGIN_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>登录 · 山里红果园</title>
<style>
  * { box-sizing:border-box; }
  body { margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
         background:linear-gradient(135deg,#F08B3C,#D25F1B);
         font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif; }
  .box { width:360px; background:#fff; border-radius:16px; padding:34px 32px;
         box-shadow:0 20px 60px rgba(0,0,0,.25); }
  h1 { margin:0 0 6px; font-size:22px; color:#2B2118; }
  p.sub { margin:0 0 24px; font-size:13px; color:#9C8F82; }
  label { display:block; font-size:13px; color:#6B5D50; margin:16px 0 6px; }
  input { width:100%; padding:11px 13px; font-size:15px; border:1px solid #E8DCCF;
          border-radius:9px; outline:0; font-family:inherit; }
  input:focus { border-color:#E8762C; }
  button { width:100%; margin-top:24px; padding:12px; font-size:15px; font-weight:600;
           color:#fff; background:#E8762C; border:0; border-radius:9px; cursor:pointer;
           font-family:inherit; }
  button:hover { background:#D25F1B; }
  .err { margin-top:16px; padding:10px 12px; background:#FDECEA; color:#C0392B;
         font-size:13px; border-radius:8px; }
</style>
</head>
<body>
  <form class="box" method="post" action="/login">
    <h1>预订意向 · 管理后台</h1>
    <p class="sub">山里红果园</p>
    <label>账号</label>
    <input name="username" autocomplete="username" autofocus>
    <label>密码</label>
    <input name="password" type="password" autocomplete="current-password">
    <button type="submit">登录</button>
    __ERROR__
  </form>
</body>
</html>
"""

ADMIN_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>预订意向 · 管理后台</title>
<style>
  * { box-sizing: border-box; }
  body { margin:0; font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
         background:#FBF7F2; color:#2B2118; }
  header { background:linear-gradient(135deg,#F08B3C,#D25F1B); color:#fff; padding:20px 28px;
           display:flex; align-items:center; gap:16px; }
  header h1 { margin:0; font-size:19px; letter-spacing:1px; }
  header .who { margin-left:auto; font-size:13px; opacity:.92; }
  header a.out, header button.out { color:#fff; font-size:13px; text-decoration:none;
                 border:1px solid rgba(255,255,255,.6); border-radius:7px; padding:5px 12px;
                 background:transparent; cursor:pointer; font-family:inherit; }
  header a.out:hover, header button.out:hover { background:rgba(255,255,255,.15); }
  .bar { display:flex; gap:10px; align-items:center; padding:16px 28px; flex-wrap:wrap; }
  button, a.btn { border:0; border-radius:8px; padding:9px 16px; font-size:14px;
                  cursor:pointer; background:#E8762C; color:#fff; text-decoration:none;
                  font-family:inherit; }
  button.ghost { background:#fff; color:#E8762C; border:1px solid #E8762C; }
  button:disabled { opacity:.45; cursor:default; }
  .filter { display:flex; align-items:center; gap:6px; font-size:13px; color:#6B5D50;
            cursor:pointer; user-select:none; }
  .filter input { width:15px; height:15px; accent-color:#E8762C; }
  .stat { margin-left:auto; font-size:13px; color:#9C8F82; }
  table { width:calc(100% - 56px); margin:0 28px; border-collapse:collapse;
          background:#fff; border-radius:12px; overflow:hidden;
          box-shadow:0 2px 12px rgba(43,33,24,.06); }
  th, td { padding:12px 14px; text-align:left; font-size:13.5px; border-bottom:1px solid #F4EDE5; }
  th { background:#FDEEE2; color:#8A5A2B; font-weight:600; white-space:nowrap; }
  tr:last-child td { border-bottom:0; }
  td.phone { font-variant-numeric:tabular-nums; }
  .empty { margin:60px 28px; text-align:center; color:#B5A899; }
  .note { max-width:260px; color:#6B5D50; }
  td.addr { max-width:220px; color:#6B5D50; font-size:12.5px; line-height:1.5; }
  td.money { color:#C0392B; font-weight:600; white-space:nowrap; }
  .tag { display:inline-block; background:#FDEEE2; color:#E8762C; border-radius:5px;
         padding:2px 8px; font-size:12px; }
  .mark { border:1px solid #E8762C; background:#fff; color:#E8762C; border-radius:6px;
          padding:4px 10px; font-size:12px; cursor:pointer; white-space:nowrap;
          font-family:inherit; }
  .mark:hover { background:#FFF6EC; }
  .mark.done { border-color:#3FA776; background:#EAF7F1; color:#3FA776; }
  .status-sel { border:1px solid #E8DCCF; border-radius:6px; padding:5px 6px; font-size:12px;
                font-family:inherit; color:#2B2118; background:#fff; cursor:pointer; }
  .status-sel:hover { border-color:#E8762C; }
  .by-cust { font-size:11px; color:#3FA776; margin-top:4px; font-weight:600; }
  .by-auto { font-size:11px; color:#8A97A6; margin-top:4px; }
  .eta { border:1px dashed #D8CCC0; background:#fff; color:#6B5D50; border-radius:6px;
         padding:4px 8px; font-size:11.5px; cursor:pointer; font-family:inherit;
         max-width:150px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .eta:hover { border-color:#E8762C; color:#E8762C; }
  .track { border:1px dashed #D8CCC0; background:#fff; color:#6B5D50; border-radius:6px;
           padding:4px 8px; font-size:11.5px; cursor:pointer; font-family:inherit;
           max-width:150px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .track:hover { border-color:#2F6FB3; color:#2F6FB3; }
  .table-wrap { overflow-x:auto; }
  .pager { display:flex; gap:8px; align-items:center; justify-content:center;
           margin:20px 0 40px; font-size:13px; color:#6B5D50; }
  .pager button { background:#fff; color:#6B5D50; border:1px solid #E8DCCF; padding:6px 14px; }
  .pager button:hover:not(:disabled) { border-color:#E8762C; color:#E8762C; }
  .modal { position:fixed; inset:0; background:rgba(30,22,16,.45); display:none;
           align-items:center; justify-content:center; z-index:50; }
  .modal.show { display:flex; }
  .modal-box { width:340px; background:#fff; border-radius:14px; padding:26px 24px;
               box-shadow:0 20px 60px rgba(0,0,0,.28); }
  .modal-box h2 { margin:0 0 4px; font-size:17px; color:#2B2118; }
  .modal-box p.hint { margin:0 0 14px; font-size:12px; color:#9C8F82; line-height:1.5; }
  .modal-box label { display:block; font-size:12.5px; color:#6B5D50; margin:14px 0 6px; }
  .modal-box input { width:100%; padding:10px 12px; font-size:14px; border:1px solid #E8DCCF;
                     border-radius:8px; outline:0; font-family:inherit; }
  .modal-box input:focus { border-color:#E8762C; }
  .modal-err { margin-top:10px; min-height:18px; font-size:12.5px; color:#C0392B; }
  .modal-actions { display:flex; gap:10px; margin-top:12px; }
  .modal-actions button { flex:1; }
  .price-row { display:flex; align-items:center; gap:10px; padding:9px 0;
               border-bottom:1px solid #F4EDE5; }
  .price-row:last-child { border-bottom:0; }
  .price-name { flex:1; font-size:13.5px; color:#2B2118; }
  .price-input { width:88px; padding:7px 10px; font-size:14px; text-align:right;
                 border:1px solid #E8DCCF; border-radius:7px; outline:0; font-family:inherit; }
  .price-input:focus { border-color:#E8762C; }
  .price-unit { font-size:12px; color:#9C8F82; width:44px; }
</style>
</head>
<body>
<header>
  <h1>预订意向 · 管理后台</h1>
  <span class="who">__USER__</span>
  <button class="out" onclick="openPwd()">修改密码</button>
  <a class="out" href="/logout">退出</a>
</header>
<div class="bar">
  <button onclick="load()">刷新</button>
  <a class="btn" id="csv" href="/api/export.csv">导出 CSV</a>
  <button class="ghost" onclick="openPrice()">价格管理</button>
  <label class="filter"><input type="checkbox" id="onlyUn" onchange="gotoPage(1)"> 只看未联系</label>
  <span class="stat" id="stat"></span>
</div>
<div id="content"></div>
<div class="pager" id="pager"></div>

<div class="modal" id="pwdModal">
  <div class="modal-box">
    <h2>修改密码</h2>
    <p class="hint">修改后所有登录状态会失效，需要用新密码重新登录。</p>
    <label>当前密码</label>
    <input type="password" id="pwdOld" autocomplete="current-password">
    <label>新密码（至少 6 位）</label>
    <input type="password" id="pwdNew" autocomplete="new-password">
    <label>确认新密码</label>
    <input type="password" id="pwdNew2" autocomplete="new-password">
    <div class="modal-err" id="pwdErr"></div>
    <div class="modal-actions">
      <button class="ghost" onclick="closePwd()">取消</button>
      <button onclick="submitPwd()">确认修改</button>
    </div>
  </div>
</div>

<div class="modal" id="priceModal">
  <div class="modal-box" style="width:420px">
    <h2>价格管理</h2>
    <p class="hint">修改后客户下次打开小程序就会看到新价格。<b>已下的订单不受影响</b>（下单时已锁定价格）。</p>
    <div id="priceRows"></div>
    <div class="modal-err" id="priceErr"></div>
    <div class="modal-actions">
      <button class="ghost" onclick="closePrice()">取消</button>
      <button onclick="savePrices()">保存</button>
    </div>
  </div>
</div>

<script>
var GOODS = __GOODS__;
var PAGE_SIZE = 20;
var state = { page: 1 };

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
  });
}

function gotoPage(p) {
  state.page = p;
  load();
}

function load() {
  var only = document.getElementById('onlyUn').checked ? '1' : '0';
  var url = '/api/intents?page=' + state.page + '&size=' + PAGE_SIZE + '&only=' + only;

  document.getElementById('content').innerHTML = '<div class="empty">加载中…</div>';

  fetch(url)
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (!d.ok) {
        document.getElementById('content').innerHTML =
          '<div class="empty">' + esc(d.error || '加载失败') + '</div>';
        return;
      }
      render(d);
    })
    .catch(function (e) {
      document.getElementById('content').innerHTML =
        '<div class="empty">请求失败：' + esc(e.message) + '</div>';
    });
}

function render(d) {
  document.getElementById('stat').textContent =
    '共 ' + d.all + ' 条 · 未联系 ' + d.pending + ' 条';
  document.getElementById('csv').href = '/api/export.csv';

  if (!d.items.length) {
    document.getElementById('content').innerHTML =
      '<div class="empty">' + (d.total ? '这一页没有数据' : '还没有提交记录') + '</div>';
    renderPager(d);
    return;
  }

  var html = '<div class="table-wrap"><table><thead><tr>'
    + '<th>#</th><th>品种</th><th>数量</th><th>金额</th><th>收货人</th><th>手机</th>'
    + '<th>收货地址</th><th>期望到货</th><th>备注</th><th>联系</th><th>订单状态</th><th>预计到达</th><th>物流</th><th>提交时间</th>'
    + '</tr></thead><tbody>';

  d.items.forEach(function (r) {
    html += '<tr>'
      + '<td>' + r.id + '</td>'
      + '<td><span class="tag">' + esc(r.goods_name) + '</span></td>'
      + '<td>' + esc(r.qty) + ' ' + esc(r.unit) + '</td>'
      + '<td class="money">¥' + (Number(r.total_price) || 0).toFixed(2) + '</td>'
      + '<td>' + esc(r.name) + '</td>'
      + '<td class="phone">' + esc(r.phone) + '</td>'
      + '<td class="addr">' + esc(r.address || '—') + '</td>'
      + '<td>' + esc(r.expect_date || '—') + '</td>'
      + '<td class="note">' + esc(r.note || '—') + '</td>'
      + '<td><button class="mark' + (r.contacted ? ' done' : '') + '"'
      + ' data-id="' + r.id + '" data-c="' + (r.contacted ? 1 : 0) + '">'
      + (r.contacted ? '✓ 已联系' : '标记已联系') + '</button></td>'
      + '<td><select class="status-sel" data-id="' + r.id + '">'
      + statusOptions(r.status || 'submitted') + '</select>'
      + (r.completed_by === 'customer' ? '<div class="by-cust">客户确认收货</div>' : '')
      + (r.completed_by === 'auto' ? '<div class="by-auto">超时自动完成</div>' : '')
      + '</td>'
      + '<td><button class="eta" data-id="' + r.id + '" data-eta="' + esc(r.eta || '') + '">'
      + (r.eta ? esc(r.eta) : '设置') + '</button></td>'
      + '<td><button class="track" data-id="' + r.id + '" data-tracking="' + esc(r.tracking || '') + '">'
      + (r.tracking ? esc(r.tracking) : '填单号') + '</button></td>'
      + '<td>' + esc(r.created_at) + '</td>'
      + '</tr>';
  });

  html += '</tbody></table></div>';

  var box = document.getElementById('content');
  box.innerHTML = html;
  box.onclick = function (e) {
    var mark = e.target.closest ? e.target.closest('.mark') : null;
    if (mark) {
      toggleContacted(mark.getAttribute('data-id'), mark.getAttribute('data-c') === '1' ? 0 : 1);
      return;
    }
    var eta = e.target.closest ? e.target.closest('.eta') : null;
    if (eta) {
      editEta(eta.getAttribute('data-id'), eta.getAttribute('data-eta'));
      return;
    }
    var track = e.target.closest ? e.target.closest('.track') : null;
    if (track) {
      editTracking(track.getAttribute('data-id'), track.getAttribute('data-tracking'));
    }
  };

  box.onchange = function (e) {
    var sel = e.target;
    if (sel && sel.classList && sel.classList.contains('status-sel')) {
      updateStatus(sel.getAttribute('data-id'), sel.value);
    }
  };

  renderPager(d);
}

function renderPager(d) {
  var el = document.getElementById('pager');
  if (d.pages <= 1) { el.innerHTML = ''; return; }
  el.innerHTML = ''
    + '<button ' + (state.page <= 1 ? 'disabled' : '') + ' onclick="gotoPage(' + (state.page - 1) + ')">上一页</button>'
    + '<span>第 ' + state.page + ' / ' + d.pages + ' 页（本页 ' + d.items.length + ' 条）</span>'
    + '<button ' + (state.page >= d.pages ? 'disabled' : '') + ' onclick="gotoPage(' + (state.page + 1) + ')">下一页</button>';
}

function toggleContacted(id, contacted) {
  fetch('/api/intents/contacted', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id: Number(id), contacted: !!contacted })
  })
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (d.ok) { load(); } else { alert(d.error || '操作失败'); }
    })
    .catch(function (e) { alert('请求失败：' + e.message); });
}

function openPwd() {
  document.getElementById('pwdErr').textContent = '';
  document.getElementById('pwdOld').value = '';
  document.getElementById('pwdNew').value = '';
  document.getElementById('pwdNew2').value = '';
  document.getElementById('pwdModal').classList.add('show');
  document.getElementById('pwdOld').focus();
}

function closePwd() {
  document.getElementById('pwdModal').classList.remove('show');
}

function pwdErr(msg) {
  document.getElementById('pwdErr').textContent = msg;
}

function submitPwd() {
  var o = document.getElementById('pwdOld').value;
  var n = document.getElementById('pwdNew').value;
  var n2 = document.getElementById('pwdNew2').value;

  if (!o) return pwdErr('请输入当前密码');
  if (n.length < 6) return pwdErr('新密码至少 6 位');
  if (n !== n2) return pwdErr('两次输入的新密码不一致');
  if (n === o) return pwdErr('新密码不能和当前密码相同');

  pwdErr('提交中…');

  fetch('/api/change-password', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ old: o, new: n })
  })
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (d.ok) {
        alert('密码已修改，所有登录状态已失效。请用新密码重新登录。');
        location.href = '/login';
      } else {
        pwdErr(d.error || '修改失败');
      }
    })
    .catch(function (e) { pwdErr('请求失败：' + e.message); });
}

var STATUS_LIST = [
  ['submitted', '已提交'],
  ['confirmed', '已确认'],
  ['shipped', '已发货'],
  ['arrived', '已到达'],
  ['completed', '已完成'],
  ['cancelled', '已取消']
];

function statusOptions(cur) {
  return STATUS_LIST.map(function (s) {
    return '<option value="' + s[0] + '"' + (s[0] === cur ? ' selected' : '') + '>'
      + s[1] + '</option>';
  }).join('');
}

function updateStatus(id, status) {
  fetch('/api/intents/status', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id: Number(id), status: status })
  })
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (d.ok) { load(); } else { alert(d.error || '更新失败'); load(); }
    })
    .catch(function (e) { alert('请求失败：' + e.message); });
}

function editEta(id, current) {
  var v = prompt('预计到达时间（例如：12 月 9 日下午）', current || '');
  if (v === null) return;
  fetch('/api/intents/status', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id: Number(id), eta: v })
  })
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (d.ok) { load(); } else { alert(d.error || '保存失败'); }
    })
    .catch(function (e) { alert('请求失败：' + e.message); });
}

function editTracking(id, current) {
  var v = prompt('快递公司与单号（例如：顺丰 SF1234567890）', current || '');
  if (v === null) return;
  fetch('/api/intents/status', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id: Number(id), tracking: v })
  })
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (d.ok) { load(); } else { alert(d.error || '保存失败'); }
    })
    .catch(function (e) { alert('请求失败：' + e.message); });
}

function openPrice() {
  document.getElementById('priceErr').textContent = '';
  document.getElementById('priceRows').innerHTML = '<div class="hint" style="padding:10px 0">加载中…</div>';
  document.getElementById('priceModal').classList.add('show');

  fetch('/api/prices')
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (!d.ok) return;
      var prices = d.prices || {};
      var html = Object.keys(GOODS).map(function (id) {
        var v = prices[id];
        return '<div class="price-row">'
          + '<span class="price-name">' + GOODS[id] + '</span>'
          + '<input class="price-input" id="p_' + id + '" type="number" step="0.1" min="0.1"'
          + ' value="' + (v === undefined ? '' : v) + '">'
          + '<span class="price-unit">元/斤</span></div>';
      }).join('');
      document.getElementById('priceRows').innerHTML = html;
    })
    .catch(function (e) {
      document.getElementById('priceErr').textContent = '读取失败：' + e.message;
    });
}

function closePrice() {
  document.getElementById('priceModal').classList.remove('show');
}

function savePrices() {
  var mapping = {};
  var bad = false;

  Object.keys(GOODS).forEach(function (id) {
    var el = document.getElementById('p_' + id);
    if (!el) return;
    var v = parseFloat(el.value);
    if (!isFinite(v) || v <= 0) { bad = true; return; }
    mapping[id] = v;
  });

  if (bad) {
    document.getElementById('priceErr').textContent = '每一项都要填大于 0 的数字';
    return;
  }

  document.getElementById('priceErr').textContent = '保存中…';

  fetch('/api/prices', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ prices: mapping })
  })
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (d.ok) {
        closePrice();
        load();
        alert('价格已更新，共 ' + d.changed + ' 条。客户下次打开小程序即可看到。');
      } else {
        document.getElementById('priceErr').textContent = d.error || '保存失败';
      }
    })
    .catch(function (e) {
      document.getElementById('priceErr').textContent = '请求失败：' + e.message;
    });
}

load();
</script>
</body>
</html>
"""


# ---------------- HTTP 服务 ----------------
class Handler(BaseHTTPRequestHandler):
    server_version = 'ShanlihongServer/0.3'

    def log_message(self, fmt, *args):
        print('[%s] %s' % (time.strftime('%H:%M:%S'), fmt % args))

    # ---- 工具 ----
    def _send(self, code, body, content_type='application/json; charset=utf-8', extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        raw = body.encode('utf-8') if isinstance(body, str) else body
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _redirect(self, location, extra=None):
        self.send_response(302)
        self.send_header('Location', location)
        self.send_header('Content-Length', '0')
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()

    def _cookie_token(self):
        raw = self.headers.get('Cookie')
        if not raw:
            return None
        c = SimpleCookie(raw)
        return c['sid'].value if 'sid' in c else None

    def _current_user(self):
        return get_session(self._cookie_token())

    def _require_login(self):
        """返回当前用户；未登录返回 None（调用方负责跳转）。"""
        return self._current_user()

    # ---- OPTIONS ----
    def do_OPTIONS(self):
        self._send(204, '')

    # ---- GET ----
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == '/api/health':
            self._send(200, {'ok': True, 'time': time.strftime('%Y-%m-%d %H:%M:%S')})
            return

        if path == '/login':
            if self._current_user():
                self._redirect('/admin')
                return
            self._send(200, LOGIN_HTML.replace('__ERROR__', ''), 'text/html; charset=utf-8')
            return

        if path == '/logout':
            drop_session(self._cookie_token())
            self._redirect('/login', {'Set-Cookie': 'sid=; Path=/; Max-Age=0'})
            return

        user = self._current_user()

        if path in ('/', '/admin'):
            if not user:
                self._redirect('/login')
                return
            html = (ADMIN_HTML
                    .replace('__USER__', user)
                    .replace('__GOODS__', json.dumps(GOODS_NAMES, ensure_ascii=False)))
            self._send(200, html, 'text/html; charset=utf-8')
            return

        # 价格（公开，客户要用）
        if path == '/api/prices':
            self._send(200, {
                'ok': True,
                'prices': get_prices(),
                'names': GOODS_NAMES,
                'shippingFee': SHIPPING_FEE,
            })
            return

        # 客户查自己的订单（公开接口，凭设备 key）
        if path == '/api/my-orders':
            key = qs.get('key', [''])[0].strip()
            if not key:
                self._send(400, {'ok': False, 'error': '缺少 key'})
                return
            rows = [public_order(r) for r in orders_by_key(key)]
            self._send(200, {'ok': True, 'items': rows, 'flow': STATUS_FLOW,
                             'version': ORDER_VERSION})
            return

        # 单个订单：需要订单号 + (设备 key 或 手机号+称呼)
        if path == '/api/order':
            try:
                oid = int(qs.get('id', ['0'])[0])
            except ValueError:
                self._send(400, {'ok': False, 'error': '订单号不合法'})
                return
            key = qs.get('key', [''])[0].strip()
            phone = qs.get('phone', [''])[0].strip()
            name = qs.get('name', [''])[0].strip()

            row = get_order_by_id(oid)
            if not row:
                self._send(404, {'ok': False, 'error': '订单不存在'})
                return
            if not order_matches(row, key, phone, name):
                self._send(403, {'ok': False, 'error': '无权查看这个订单'})
                return

            self._send(200, {'ok': True, 'order': public_order(row),
                             'flow': STATUS_FLOW, 'version': ORDER_VERSION})
            return

        # 长轮询：挂起等待订单变化，一有变化立刻返回
        if path == '/api/order/watch':
            try:
                oid = int(qs.get('id', ['0'])[0])
                client_ver = int(qs.get('v', ['0'])[0])
            except ValueError:
                self._send(400, {'ok': False, 'error': '参数不合法'})
                return
            key = qs.get('key', [''])[0].strip()

            row = get_order_by_id(oid)
            if not row:
                self._send(404, {'ok': False, 'error': '订单不存在'})
                return
            if not order_matches(row, key, None, None):
                self._send(403, {'ok': False, 'error': '无权查看这个订单'})
                return

            deadline = time.time() + WATCH_SECONDS
            while time.time() < deadline:
                if ORDER_VERSION != client_ver:
                    break
                time.sleep(0.4)

            fresh = get_order_by_id(oid) or row
            self._send(200, {'ok': True, 'order': public_order(fresh),
                             'flow': STATUS_FLOW, 'version': ORDER_VERSION})
            return

        # 以下接口都要登录
        if not user:
            self._send(401, {'ok': False, 'error': '未登录'})
            return

        if path == '/api/intents':
            page = qs.get('page', ['1'])[0]
            size = qs.get('size', [str(PAGE_SIZE_DEFAULT)])[0]
            only = qs.get('only', ['0'])[0] == '1'
            try:
                data = list_intents(int(page), int(size), only)
            except ValueError:
                self._send(400, {'ok': False, 'error': 'page / size 必须是数字'})
                return
            data['ok'] = True
            self._send(200, data)
            return

        if path == '/api/export.csv':
            rows = all_intents()
            lines = ['id,品种,数量,单位,单价,总价,运费,收货人,手机,收货地址,期望到货,备注,物流,状态,提交时间']
            for r in rows:
                cells = [r['id'], r['goods_name'], r['qty'], r['unit'],
                         r['unit_price'], r['total_price'], r['shipping_fee'],
                         r['name'], r['phone'], r['address'], r['expect_date'], r['note'],
                         r['tracking'], '已联系' if r['contacted'] else '未联系', r['created_at']]
                lines.append(','.join('"%s"' % str(c).replace('"', '""') for c in cells))
            body = '\ufeff' + '\n'.join(lines)
            self._send(200, body, 'text/csv; charset=utf-8',
                       {'Content-Disposition': 'attachment; filename="intents.csv"'})
            return

        self._send(404, {'ok': False, 'error': '没有这个地址'})

    # ---- POST ----
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        length = int(self.headers.get('Content-Length') or 0)
        raw_body = self.rfile.read(length) if length else b''

        # 登录表单是 form-encoded，其余是 JSON
        if path == '/login':
            form = urllib.parse.parse_qs(raw_body.decode('utf-8', 'ignore'))
            username = (form.get('username', [''])[0] or '').strip()
            password = form.get('password', [''])[0] or ''

            # 先看是不是还在锁定期内
            left = lock_remaining(username)
            if left > 0:
                msg = ('密码错误次数过多，账号已锁定。<br>请在 <b>%s</b> 后重试。'
                       % human_duration(left))
                html = LOGIN_HTML.replace('__ERROR__', '<div class="err">%s</div>' % msg)
                self._send(429, html, 'text/html; charset=utf-8')
                return

            user = find_user(username)

            if not user or not verify_password(password, user['salt'], user['pwd_hash']):
                fails, locked = register_failure(username)
                if locked:
                    msg = ('密码错误次数过多，账号已锁定 24 小时。<br>'
                           '如需立即解锁，请在服务器上运行 <b>python unlock_login.py</b>')
                else:
                    msg = '账号或密码不正确（还可尝试 %d 次）' % (LOCK_THRESHOLD - fails)
                html = LOGIN_HTML.replace('__ERROR__', '<div class="err">%s</div>' % msg)
                self._send(401, html, 'text/html; charset=utf-8')
                print('  登录失败：%s（%s）' % (username, '已锁定' if locked else '第 %d 次' % fails))
                return

            clear_failures(username)
            token = create_session(username)
            self._redirect('/admin', {
                'Set-Cookie': 'sid=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d'
                              % (token, SESSION_TTL)
            })
            print('  %s 登录成功' % username)
            return

        try:
            data = json.loads(raw_body.decode('utf-8')) if raw_body else {}
        except Exception:
            self._send(400, {'ok': False, 'error': '请求体不是合法 JSON'})
            return

        # 小程序提交（公开接口，不需要登录）
        if path == '/api/intents':
            name = str(data.get('name', '')).strip()
            phone = str(data.get('phone', '')).strip()
            address = str(data.get('address', '')).strip()
            qty = data.get('qty', 0)

            if not name:
                self._send(400, {'ok': False, 'error': '缺少收货人姓名'})
                return
            if not PHONE_RE.match(phone):
                self._send(400, {'ok': False, 'error': '手机号格式不对'})
                return
            if len(address) < 5:
                self._send(400, {'ok': False, 'error': '请填写完整的收货地址'})
                return
            try:
                if float(qty) <= 0:
                    raise ValueError
            except Exception:
                self._send(400, {'ok': False, 'error': '数量必须是正数'})
                return

            # 服务端算钱：单价以服务端价格表为准，不信任前端传的价格
            goods_id = str(data.get('goodsId', ''))
            prices = get_prices()
            unit_price = prices.get(goods_id)
            if unit_price is None:
                unit_price = PRICE_TABLE.get(goods_id)
            if unit_price is None:
                try:
                    unit_price = float(data.get('unitPrice', 0) or 0)
                except (TypeError, ValueError):
                    unit_price = 0.0
            total_price = round(unit_price * float(qty), 2)

            rowid, duplicated = save_intent(data, self.client_address[0],
                                            unit_price, total_price, SHIPPING_FEE)
            if duplicated:
                print('  重复提交已忽略 ext_id=%s' % data.get('id'))
                self._send(200, {'ok': True, 'id': rowid, 'duplicated': True})
            else:
                print('  收到预订 #%d  %s  %s  %s'
                      % (rowid, mask_name(name), mask_phone(phone),
                         data.get('goodsName', '')))
                self._send(200, {'ok': True, 'id': rowid, 'duplicated': False})
            return

        # 换设备找回订单：手机号 + 下单时的称呼
        if path == '/api/orders/by-phone':
            phone = str(data.get('phone', '')).strip()
            name = str(data.get('name', '')).strip()
            if not PHONE_RE.match(phone) or not name:
                self._send(400, {'ok': False, 'error': '请填写手机号和下单时的称呼'})
                return
            rows = [public_order(r) for r in orders_by_phone(phone) if r['name'] == name]
            self._send(200, {'ok': True, 'items': rows, 'flow': STATUS_FLOW,
                             'version': ORDER_VERSION})
            return

        # 客户确认收货（仅"已到达"状态）
        if path == '/api/order/confirm':
            try:
                oid = int(data.get('id'))
            except Exception:
                self._send(400, {'ok': False, 'error': '缺少有效的订单号'})
                return
            key = str(data.get('key', '')).strip()

            row = get_order_by_id(oid)
            if not row:
                self._send(404, {'ok': False, 'error': '订单不存在'})
                return
            if not order_matches(row, key, None, None):
                self._send(403, {'ok': False, 'error': '无权操作这个订单'})
                return
            if (row['status'] or '') != 'arrived':
                self._send(409, {'ok': False,
                                 'error': '当前状态不能确认收货，请等待货物到达'})
                return

            update_order(oid, status='completed', completed_by='customer')
            print('  客户确认收货 #%d' % oid)
            self._send(200, {'ok': True, 'id': oid})
            return

        # 客户取消订单（仅发货前）
        if path == '/api/order/cancel':
            try:
                oid = int(data.get('id'))
            except Exception:
                self._send(400, {'ok': False, 'error': '缺少有效的订单号'})
                return
            key = str(data.get('key', '')).strip()
            phone = str(data.get('phone', '')).strip()
            name = str(data.get('name', '')).strip()

            row = get_order_by_id(oid)
            if not row:
                self._send(404, {'ok': False, 'error': '订单不存在'})
                return
            if not order_matches(row, key, phone, name):
                self._send(403, {'ok': False, 'error': '无权操作这个订单'})
                return
            if (row['status'] or 'submitted') not in CUSTOMER_CANCELABLE:
                self._send(409, {'ok': False, 'error': '订单已发货，不能自行取消，请联系商家'})
                return

            update_order(oid, status='cancelled')
            print('  客户取消了订单 #%d' % oid)
            self._send(200, {'ok': True, 'id': oid})
            return

        # 以下需要登录
        if not self._current_user():
            self._send(401, {'ok': False, 'error': '未登录'})
            return

        if path == '/api/prices':
            mapping = data.get('prices') or {}
            if not isinstance(mapping, dict) or not mapping:
                self._send(400, {'ok': False, 'error': '没有要修改的价格'})
                return
            changed = set_prices(mapping)
            print('  价格已更新 %d 条：%s' % (changed, mapping))
            self._send(200, {'ok': True, 'changed': changed, 'prices': get_prices()})
            return

        if path == '/api/intents/status':
            try:
                row_id = int(data.get('id'))
            except Exception:
                self._send(400, {'ok': False, 'error': '缺少有效的 id'})
                return
            status = data.get('status')
            eta = data.get('eta')
            tracking = data.get('tracking')
            if status is not None and status not in STATUS_KEYS:
                self._send(400, {'ok': False, 'error': '未知的状态：%s' % status})
                return
            ok = update_order(row_id, status, eta, tracking)
            if not ok:
                self._send(404, {'ok': False, 'error': '没有这条记录，或没有任何改动'})
                return
            print('  订单 #%d 状态更新为 %s' % (row_id, STATUS_LABELS.get(status or '', '-')))
            self._send(200, {'ok': True, 'id': row_id})
            return

        if path == '/api/intents/contacted':
            try:
                row_id = int(data.get('id'))
            except Exception:
                self._send(400, {'ok': False, 'error': '缺少有效的 id'})
                return
            ok = set_contacted(row_id, bool(data.get('contacted')))
            if not ok:
                self._send(404, {'ok': False, 'error': '没有这条记录'})
                return
            self._send(200, {'ok': True, 'id': row_id})
            return

        if path == '/api/change-password':
            user = self._current_user()
            old = str(data.get('old', ''))
            new = str(data.get('new', ''))
            rec = find_user(user)

            if not rec or not verify_password(old, rec['salt'], rec['pwd_hash']):
                self._send(400, {'ok': False, 'error': '当前密码不正确'})
                return
            if len(new) < 6:
                self._send(400, {'ok': False, 'error': '新密码至少 6 位'})
                return
            if new == old:
                self._send(400, {'ok': False, 'error': '新密码不能和当前密码相同'})
                return

            set_password(user, new)
            drop_user_sessions(user)      # 所有会话失效，必须用新密码重登
            print('  %s 修改了密码，已注销其全部会话' % user)
            self._send(200, {'ok': True, 'relogin': True})
            return

        self._send(404, {'ok': False, 'error': '没有这个地址'})


def make_https_server():
    """证书存在就额外起一个 HTTPS 端口；否则返回 None。"""
    if not (os.path.exists(CERT_PATH) and os.path.exists(KEY_PATH)):
        return None
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT_PATH, KEY_PATH)
    srv = ThreadingHTTPServer((HOST, HTTPS_PORT), Handler)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    return srv


def main():
    init_db()
    print('=' * 56)
    print('  山里红果园 后端 v0.3 已启动')
    print('  小程序接口  http://%s:%d/api/intents' % (HOST, PORT))
    print('  管理后台    http://%s:%d/admin    （需登录）' % (HOST, PORT))
    print('  数据库      %s' % DB_PATH)

    https_server = None
    try:
        https_server = make_https_server()
    except Exception as e:
        print('  HTTPS 启动失败：%s' % e)

    if https_server:
        threading.Thread(target=https_server.serve_forever, daemon=True).start()
        print('  HTTPS 接口  https://%s:%d/api/intents' % (HOST, HTTPS_PORT))
        print('  HTTPS 后台  https://%s:%d/admin    （浏览器会提示证书不受信任，正常）'
              % (HOST, HTTPS_PORT))
    else:
        print('  HTTPS      未启用（运行 python make_cert.py 生成证书后重启）')

    if HOST == '0.0.0.0':
        try:
            addrs = socket.gethostbyname_ex(socket.gethostname())[2]
        except Exception:
            addrs = []
        if addrs:
            print('  本机 IP（手机调试用）: %s' % ', '.join(addrs))

    print('  按 Ctrl+C 停止')
    print('=' * 56)

    # 启动时先跑一次，之后每 5 分钟检查
    threading.Thread(target=auto_complete_worker, daemon=True).start()

    server = ThreadingHTTPServer((HOST, PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\n已停止')
        server.server_close()
        if https_server:
            https_server.shutdown()
            https_server.server_close()


if __name__ == '__main__':
    main()
