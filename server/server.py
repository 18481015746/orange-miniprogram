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
SESSION_TTL = 2 * 3600           # 登录有效期 2 小时（原 12 小时，缩短降低风险）
PAGE_SIZE_DEFAULT = 15
PAGE_SIZE_MAX = 100

PHONE_RE = re.compile(r'^1\d{10}$')
SESSIONS = {}                    # token -> {'user': str, 'exp': float}

# ---- 登录防护 ----
# 账号级：错太多次锁一小会儿，但不能锁太久
# （否则别人故意输错，就能把你锁在门外 24 小时）
LOCK_THRESHOLD = 5               # 同一账号连续失败几次锁定
LOCK_SECONDS = 5 * 60            # 账号锁 5 分钟

# IP 级：同一来源疯狂尝试就封它，不影响你自己
IP_LOCK_THRESHOLD = 10           # 同一 IP 累计失败次数
IP_LOCK_SECONDS = 15 * 60        # 封 15 分钟

MIN_PASSWORD_LEN = 12            # 新密码最短长度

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

# ---- 微信登录 / 通知（不配置就自动降级，不影响现有功能）----
WX_APPID = os.environ.get('WX_APPID', '')          # 小程序 AppID
WX_SECRET = os.environ.get('WX_SECRET', '')        # 小程序 AppSecret
NOTIFY_WEBHOOK = os.environ.get('NOTIFY_WEBHOOK', '')    # 通用 Webhook（企业微信/钉钉机器人）
PUSHPLUS_TOKEN = os.environ.get('PUSHPLUS_TOKEN', '')    # PushPlus：推到个人微信
SERVERCHAN_KEY = os.environ.get('SERVERCHAN_KEY', '')    # Server酱：推到个人微信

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


# ---------------- 恢复码 ----------------
# 用途：账号被锁定时，不需要登服务器就能自救。
# 不用手机号当凭证，因为管理员账号本身就是手机号，等于没保密。
RECOVERY_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'   # 去掉 0/O、1/I 这种易混字符


def generate_recovery_code(length=16):
    """生成 ABCD-EFGH-IJKL-MNOP 形式的恢复码。"""
    raw = ''.join(secrets.choice(RECOVERY_ALPHABET) for _ in range(length))
    return '-'.join(raw[i:i + 4] for i in range(0, length, 4))


def normalize_code(code):
    """恢复码比较前统一处理：去掉横线和空格，转大写。"""
    return re.sub(r'[^A-Za-z0-9]', '', str(code or '')).upper()


def set_recovery_code(username, code):
    salt, h = hash_password(normalize_code(code))
    conn = get_conn()
    conn.execute('UPDATE users SET recovery_salt = ?, recovery_hash = ? WHERE username = ?',
                 (salt, h, username))
    conn.commit()
    conn.close()


def verify_recovery_code(username, code):
    conn = get_conn()
    row = conn.execute(
        'SELECT recovery_salt, recovery_hash FROM users WHERE username = ?',
        (username,)).fetchone()
    conn.close()
    if not row or not row['recovery_salt'] or not row['recovery_hash']:
        return False
    return verify_password(normalize_code(code), row['recovery_salt'], row['recovery_hash'])


def ensure_recovery_code():
    """第一次启动时生成恢复码，明文写进 data/recovery_code.txt。"""
    conn = get_conn()
    row = conn.execute('SELECT recovery_hash FROM users WHERE username = ?',
                       (ADMIN_USERNAME,)).fetchone()
    conn.close()
    if row and row['recovery_hash']:
        return

    code = generate_recovery_code()
    set_recovery_code(ADMIN_USERNAME, code)

    os.makedirs(DB_DIR, exist_ok=True)
    path = os.path.join(DB_DIR, 'recovery_code.txt')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('管理员账号恢复码\n'
                '================\n\n'
                '账号：%s\n'
                '恢复码：%s\n\n'
                '用途：账号被锁定时，在登录页点「用恢复码解锁」，输入这串码即可。\n'
                '注意：这个文件只生成一次，请抄到纸上或存进密码管理器，然后删掉它。\n'
                % (ADMIN_USERNAME, code))
    print('  已生成恢复码，写入：%s' % path)
    print('  恢复码：%s' % code)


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
        ('group_no', "TEXT DEFAULT ''"),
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
            username      TEXT PRIMARY KEY,
            salt          TEXT NOT NULL,
            pwd_hash      TEXT NOT NULL,
            created_at    TEXT,
            recovery_salt TEXT DEFAULT '',
            recovery_hash TEXT DEFAULT ''
        )
    """)

    # 老库补列（新建的库已经有这两个字段了）
    user_cols = [r[1] for r in conn.execute('PRAGMA table_info(users)').fetchall()]
    for col, decl in [('recovery_salt', "TEXT DEFAULT ''"),
                      ('recovery_hash', "TEXT DEFAULT ''")]:
        if col not in user_cols:
            conn.execute('ALTER TABLE users ADD COLUMN %s %s' % (col, decl))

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

    # 商品评价：每笔订单只能评一次
    conn.execute("""
        CREATE TABLE IF NOT EXISTS reviews (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id    INTEGER NOT NULL,
            goods_id    TEXT NOT NULL,
            goods_name  TEXT DEFAULT '',
            rating      INTEGER NOT NULL,
            content     TEXT DEFAULT '',
            client_key  TEXT DEFAULT '',
            name        TEXT DEFAULT '',
            created_at  TEXT
        )
    """)
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_reviews_order
        ON reviews(order_id)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_reviews_goods
        ON reviews(goods_id)
    """)

    # 收货地址簿（按用户标识存：openid 或设备 key）
    conn.execute("""
        CREATE TABLE IF NOT EXISTS addresses (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_key  TEXT NOT NULL,
            name       TEXT DEFAULT '',
            phone      TEXT DEFAULT '',
            region     TEXT DEFAULT '',
            detail     TEXT DEFAULT '',
            is_default INTEGER DEFAULT 0,
            created_at TEXT
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_addresses_owner
        ON addresses(owner_key)
    """)

    # 微信用户（openid 与设备 key 的映射）
    conn.execute("""
        CREATE TABLE IF NOT EXISTS wx_users (
            openid     TEXT PRIMARY KEY,
            device_key TEXT DEFAULT '',
            created_at TEXT,
            last_login TEXT
        )
    """)

    # 商品（商家可在后台增删改，不再写死在代码里）
    conn.execute("""
        CREATE TABLE IF NOT EXISTS goods (
            id         TEXT PRIMARY KEY,
            name       TEXT NOT NULL,
            alias      TEXT DEFAULT '',
            origin     TEXT DEFAULT '',
            season     TEXT DEFAULT '',
            price      REAL DEFAULT 0,
            unit       TEXT DEFAULT '斤',
            spec       TEXT DEFAULT '',
            tag        TEXT DEFAULT '',
            image      TEXT DEFAULT '',
            intro      TEXT DEFAULT '',
            highlights TEXT DEFAULT '',
            storage    TEXT DEFAULT '',
            sort       INTEGER DEFAULT 0,
            active     INTEGER DEFAULT 1,
            updated_at TEXT
        )
    """)

    # 店铺信息（一行，id 固定为 1）
    conn.execute("""
        CREATE TABLE IF NOT EXISTS shop (
            id           INTEGER PRIMARY KEY,
            name         TEXT DEFAULT '',
            owner        TEXT DEFAULT '',
            slogan       TEXT DEFAULT '',
            intro        TEXT DEFAULT '',
            price_note   TEXT DEFAULT '',
            phone        TEXT DEFAULT '',
            wechat       TEXT DEFAULT '',
            address      TEXT DEFAULT '',
            shipping_fee REAL DEFAULT 0,
            min_order    REAL DEFAULT 0,
            notice       TEXT DEFAULT '',
            updated_at   TEXT
        )
    """)

    conn.commit()
    conn.close()
    seed_admin()
    seed_prices()
    seed_goods()
    seed_shop()
    # 运费以店铺设置为准
    global SHIPPING_FEE
    try:
        SHIPPING_FEE = float(get_shop().get('shipping_fee') or 0)
    except (TypeError, ValueError):
        SHIPPING_FEE = 0.0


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


# ---------------- 商品与店铺 ----------------
# 首次启动时写入数据库的默认值（客户可在后台随意改，改完这些常量就不再生效）
GOODS_SEED = [
    {'id': 'wogan', 'name': '武鸣沃柑', 'alias': '晚熟杂交柑',
     'origin': '广西南宁 · 武鸣', 'season': '12 月 — 次年 2 月', 'price': 2.2,
     'unit': '斤', 'spec': '单果 65–75mm，5 斤 / 10 斤装', 'tag': '主推',
     'image': '/images/wogan.jpg',
     'intro': '皮薄易剥，果肉细嫩化渣，糖度普遍在 13–15 度。挂树期长，越到后期越甜。',
     'highlights': '糖度高、酸度低，适合直接鲜食|果皮薄，剥皮不脏手|耐储运，常温可放 7–10 天',
     'storage': '阴凉通风处存放，避免暴晒。冷藏可延长至 20 天左右。', 'sort': 1},
    {'id': 'shatangju', 'name': '四会砂糖橘', 'alias': '十月橘',
     'origin': '广东肇庆 · 四会', 'season': '11 月 — 次年 1 月', 'price': 1.8,
     'unit': '斤', 'spec': '单果 35–45mm，5 斤 / 10 斤装', 'tag': '经典',
     'image': '/images/shatangju.jpg',
     'intro': '个头小、皮极薄、甜度高，是最有"橘子味"的品种。剥开有一股清冽的香气。',
     'highlights': '甜度高，几乎无酸|果皮薄，剥时容易沾手|不耐存放，建议 5 天内吃完',
     'storage': '常温 3–5 天，冷藏不超过 10 天。', 'sort': 2},
    {'id': 'papagan', 'name': '春见耙耙柑', 'alias': '春见',
     'origin': '四川眉山 · 丹棱', 'season': '1 月 — 3 月', 'price': 2.8,
     'unit': '斤', 'spec': '单果 70–85mm，5 斤 / 8 斤装', 'tag': '高端',
     'image': '/images/papagan.jpg',
     'intro': '果皮松软好剥，果肉饱满多汁，囊瓣易分离，入口几乎不用嚼。',
     'highlights': '汁水足，适合老人小孩|皮松易剥，不脏手|果肉细腻，化渣性好',
     'storage': '常温 5–7 天，冷藏可放 15 天。', 'sort': 3},
    {'id': 'aiyuan', 'name': '爱媛 38 号果冻橙', 'alias': '果冻橙',
     'origin': '四川眉山 · 仁寿', 'season': '11 月 — 次年 1 月', 'price': 3.0,
     'unit': '斤', 'spec': '单果 70–80mm，5 斤装', 'tag': '特色',
     'image': '/images/aiyuan.jpg',
     'intro': '果肉细嫩如果冻，可以用吸管吸，也可以像橙子一样切着吃。',
     'highlights': '果肉呈果冻状，入口即化|汁水极多，可插吸管饮用|皮薄，运输中需防挤压',
     'storage': '冷藏保存，建议 10 天内食用。', 'sort': 4},
    {'id': 'nanfeng', 'name': '南丰蜜橘', 'alias': '贡橘',
     'origin': '江西抚州 · 南丰', 'season': '10 月 — 12 月', 'price': 1.5,
     'unit': '斤', 'spec': '单果 40–50mm，5 斤 / 10 斤装', 'tag': '历史名种',
     'image': '/images/nanfeng.jpg',
     'intro': '栽培历史逾千年，果小皮薄，甜中带一点清酸，风味层次比纯甜品种更丰富。',
     'highlights': '甜中带酸，风味有层次|果小易食，适合待客|产量有限，上市期短',
     'storage': '常温 5 天，冷藏 10 天左右。', 'sort': 5},
]

SHOP_SEED = {
    'name': '山里红果园',
    'owner': '关关',
    'slogan': '产地直发 · 当日采摘 · 坏果包赔',
    'intro': '自有果园，主产沃柑、砂糖橘、耙耙柑。支持整箱发货与一件代发，可开产地证明。',
    'price_note': '1.5–3 元/斤，按品种与规格不同',
    'phone': '18481015746',
    'wechat': 'gv18481015746',
    'address': '广西南宁市武鸣区双桥镇',
    'shipping_fee': 0,
    'min_order': 0,
    'notice': '产地直发，预计 2-3 天到达',
}


def seed_goods():
    """商品表为空时，写入默认商品。"""
    conn = get_conn()
    count = conn.execute('SELECT COUNT(*) AS c FROM goods').fetchone()['c']
    if count == 0:
        now = time.strftime('%Y-%m-%d %H:%M:%S')
        for g in GOODS_SEED:
            conn.execute(
                'INSERT INTO goods (id, name, alias, origin, season, price, unit, spec, '
                'tag, image, intro, highlights, storage, sort, active, updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)',
                (g['id'], g['name'], g['alias'], g['origin'], g['season'], g['price'],
                 g['unit'], g['spec'], g['tag'], g['image'], g['intro'],
                 g['highlights'], g['storage'], g['sort'], now))
        conn.commit()
    conn.close()


def seed_shop():
    """店铺表为空时，写入默认店铺信息。"""
    conn = get_conn()
    row = conn.execute('SELECT id FROM shop WHERE id = 1').fetchone()
    if not row:
        conn.execute(
            'INSERT INTO shop (id, name, owner, slogan, intro, price_note, phone, '
            'wechat, address, shipping_fee, min_order, notice, updated_at) '
            'VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (SHOP_SEED['name'], SHOP_SEED['owner'], SHOP_SEED['slogan'],
             SHOP_SEED['intro'], SHOP_SEED['price_note'], SHOP_SEED['phone'],
             SHOP_SEED['wechat'], SHOP_SEED['address'], SHOP_SEED['shipping_fee'],
             SHOP_SEED['min_order'], SHOP_SEED['notice'],
             time.strftime('%Y-%m-%d %H:%M:%S')))
        conn.commit()
    conn.close()


def goods_rows(include_inactive=False):
    conn = get_conn()
    sql = 'SELECT * FROM goods'
    if not include_inactive:
        sql += ' WHERE active = 1'
    sql += ' ORDER BY sort ASC, id ASC'
    rows = conn.execute(sql).fetchall()
    conn.close()
    return rows


def goods_public(g):
    """给小程序用的商品结构（字段名和 utils/goods.js 保持一致）。"""
    return {
        'id': g['id'],
        'name': g['name'],
        'alias': g['alias'] or '',
        'origin': g['origin'] or '',
        'season': g['season'] or '',
        'price': str(g['price']),
        'unit': g['unit'] or '斤',
        'spec': g['spec'] or '',
        'tag': g['tag'] or '',
        'image': g['image'] or '',
        'desc': g['intro'] or '',
        'highlights': (g['highlights'] or '').split('|') if g['highlights'] else [],
        'storage': g['storage'] or '',
        'active': bool(g['active']),
    }


def upsert_goods(data):
    """新增或更新一个商品。返回 (ok, 错误信息)。"""
    gid = str(data.get('id', '') or '').strip()
    name = str(data.get('name', '') or '').strip()
    if not gid or not name:
        return False, '商品编码和名称都必须填'

    try:
        price = round(float(data.get('price', 0) or 0), 2)
    except (TypeError, ValueError):
        return False, '价格必须是数字'
    if price <= 0 or price > 10000:
        return False, '价格要在 0 到 10000 之间'

    highlights = data.get('highlights', '')
    if isinstance(highlights, list):
        highlights = '|'.join([str(x) for x in highlights if str(x).strip()])

    now = time.strftime('%Y-%m-%d %H:%M:%S')
    conn = get_conn()
    conn.execute(
        'INSERT INTO goods (id, name, alias, origin, season, price, unit, spec, tag, '
        'image, intro, highlights, storage, sort, active, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) '
        'ON CONFLICT(id) DO UPDATE SET name=?, alias=?, origin=?, season=?, price=?, '
        'unit=?, spec=?, tag=?, image=?, intro=?, highlights=?, storage=?, sort=?, '
        'active=?, updated_at=?',
        (gid, name, str(data.get('alias', '') or ''), str(data.get('origin', '') or ''),
         str(data.get('season', '') or ''), price, str(data.get('unit', '斤') or '斤'),
         str(data.get('spec', '') or ''), str(data.get('tag', '') or ''),
         str(data.get('image', '') or ''), str(data.get('intro', '') or ''),
         highlights, str(data.get('storage', '') or ''),
         int(data.get('sort', 0) or 0), 1 if data.get('active', True) else 0, now,
         name, str(data.get('alias', '') or ''), str(data.get('origin', '') or ''),
         str(data.get('season', '') or ''), price, str(data.get('unit', '斤') or '斤'),
         str(data.get('spec', '') or ''), str(data.get('tag', '') or ''),
         str(data.get('image', '') or ''), str(data.get('intro', '') or ''),
         highlights, str(data.get('storage', '') or ''),
         int(data.get('sort', 0) or 0), 1 if data.get('active', True) else 0, now))
    # 价格同步到 prices 表，保持"价格以后台为准"
    conn.execute(
        'INSERT INTO prices (goods_id, price, updated_at) VALUES (?, ?, ?) '
        'ON CONFLICT(goods_id) DO UPDATE SET price = ?, updated_at = ?',
        (gid, price, now, price, now))
    conn.commit()
    conn.close()
    return True, ''


def set_goods_active(gid, active):
    conn = get_conn()
    cur = conn.execute('UPDATE goods SET active = ?, updated_at = ? WHERE id = ?',
                       (1 if active else 0, time.strftime('%Y-%m-%d %H:%M:%S'), gid))
    conn.commit()
    removed = cur.rowcount
    conn.close()
    return removed > 0


def delete_goods(gid):
    conn = get_conn()
    cur = conn.execute('DELETE FROM goods WHERE id = ?', (gid,))
    conn.commit()
    removed = cur.rowcount
    conn.close()
    return removed > 0


def get_shop():
    conn = get_conn()
    row = conn.execute('SELECT * FROM shop WHERE id = 1').fetchone()
    conn.close()
    if not row:
        return dict(SHOP_SEED)
    return dict(row)


def save_shop(data):
    fields = ['name', 'owner', 'slogan', 'intro', 'price_note', 'phone', 'wechat',
              'address', 'notice']
    values = [str(data.get(f, '') or '') for f in fields]
    try:
        shipping_fee = round(float(data.get('shipping_fee', 0) or 0), 2)
        min_order = round(float(data.get('min_order', 0) or 0), 2)
    except (TypeError, ValueError):
        return False, '运费和起送价必须是数字'

    conn = get_conn()
    conn.execute(
        'UPDATE shop SET name=?, owner=?, slogan=?, intro=?, price_note=?, phone=?, '
        'wechat=?, address=?, notice=?, shipping_fee=?, min_order=?, updated_at=? '
        'WHERE id = 1',
        values + [shipping_fee, min_order, time.strftime('%Y-%m-%d %H:%M:%S')])
    conn.commit()
    conn.close()

    global SHIPPING_FEE
    SHIPPING_FEE = shipping_fee
    return True, ''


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

    # 确保有恢复码：账号被锁时的自救手段
    ensure_recovery_code()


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


def register_failure(username, threshold=None, seconds=None):
    """记一次失败。返回 (已失败次数, 是否刚刚被锁定)。

    threshold / seconds 不传时用账号级的默认值；
    记 IP 失败时传 IP 级的阈值。
    """
    if threshold is None:
        threshold = LOCK_THRESHOLD
    if seconds is None:
        seconds = LOCK_SECONDS

    fails = fail_count(username) + 1
    locked = False
    locked_until = 0

    if fails >= threshold:
        locked = True
        locked_until = time.time() + seconds
        fails = 0   # 归零：锁定期过后重新计数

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
def save_intent(data, client_ip, unit_price, total_price, shipping_fee, group_no='',
                goods_id=None, goods_name=None, qty=None, unit=None):
    """返回 (id, 是否重复)。ext_id 相同视为重复提交，直接返回已有记录。

    group_no / goods_id / qty 等可显式传入，用于一个购物车拆成多条记录。
    """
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
                 unit_price, total_price, shipping_fee, group_no)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            ext,
            str(goods_id if goods_id is not None else data.get('goodsId', '')),
            str(goods_name if goods_name is not None else data.get('goodsName', '')),
            str(data.get('name', '')).strip(),
            str(data.get('phone', '')).strip(),
            float(qty if qty is not None else (data.get('qty', 0) or 0)),
            str(unit if unit is not None else data.get('unit', '')),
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
            group_no,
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


def save_cart_order(data, client_ip, lines, prices):
    """购物车结算：一次提交多个品种，拆成多条记录，共用一个 group_no。

    lines 是 [(goods_id, qty, item_dict), ...]，价格一律以服务端价格表为准。
    """
    ext = str(data.get('id', '') or '')
    group_no = str(data.get('groupNo', '') or '') or ('G' + secrets.token_hex(6).upper())

    ids = []
    total = 0.0
    duplicated = False

    for idx, (gid, qty, item) in enumerate(lines):
        price = float(prices.get(gid, 0.0))
        line_total = round(price * qty, 2)
        total += line_total

        sub = dict(data)
        sub['id'] = ('%s-%d' % (ext, idx)) if ext else ''

        oid, dup = save_intent(
            sub, client_ip, price, line_total, SHIPPING_FEE,
            group_no=group_no,
            goods_id=gid,
            goods_name=str(item.get('goodsName', '') or GOODS_NAMES.get(gid, '')),
            qty=qty,
            unit=str(item.get('unit', '') or '斤'),
        )
        ids.append(oid)
        duplicated = duplicated or dup

    return {'groupNo': group_no, 'ids': ids, 'total': round(total, 2),
            'duplicated': duplicated}


def orders_by_group(group_no):
    """取出同一批次的所有订单行。"""
    if not group_no:
        return []
    conn = get_conn()
    rows = conn.execute(
        'SELECT * FROM intents WHERE group_no = ? ORDER BY id ASC', (group_no,)
    ).fetchall()
    conn.close()
    return rows


# ---------------- 商品评价 ----------------
def has_reviewed(order_id):
    conn = get_conn()
    row = conn.execute('SELECT id FROM reviews WHERE order_id = ?', (order_id,)).fetchone()
    conn.close()
    return bool(row)


def create_review(order_id, goods_id, goods_name, rating, content, client_key, name):
    """写一条评价。返回 (ok, 错误信息)。"""
    if not (1 <= int(rating) <= 5):
        return False, '评分必须是 1 到 5 星'
    if has_reviewed(order_id):
        return False, '这笔订单已经评价过了'
    conn = get_conn()
    try:
        conn.execute(
            'INSERT INTO reviews (order_id, goods_id, goods_name, rating, content, '
            'client_key, name, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (order_id, goods_id, goods_name, int(rating), str(content or '')[:500],
             client_key or '', str(name or '')[:40],
             time.strftime('%Y-%m-%d %H:%M:%S'))
        )
        conn.commit()
        return True, ''
    except sqlite3.IntegrityError:
        return False, '这笔订单已经评价过了'
    finally:
        conn.close()


def reviews_for_goods(goods_id, limit=30):
    conn = get_conn()
    rows = conn.execute(
        'SELECT * FROM reviews WHERE goods_id = ? ORDER BY id DESC LIMIT ?',
        (goods_id, int(limit))).fetchall()
    conn.close()
    return rows


def review_summary():
    """每个品种的星级汇总：{goodsId: {'avg': 4.5, 'count': 12}}"""
    conn = get_conn()
    rows = conn.execute(
        'SELECT goods_id, AVG(rating) AS avg_rating, COUNT(*) AS cnt '
        'FROM reviews GROUP BY goods_id').fetchall()
    conn.close()
    return {r['goods_id']: {'avg': round(float(r['avg_rating']), 1), 'count': r['cnt']}
            for r in rows}


# ---------------- 收货地址 ----------------
def list_addresses(owner_key):
    if not owner_key:
        return []
    conn = get_conn()
    rows = conn.execute(
        'SELECT * FROM addresses WHERE owner_key = ? '
        'ORDER BY is_default DESC, id DESC', (owner_key,)).fetchall()
    conn.close()
    return rows


def save_address(owner_key, data):
    """新增或更新一条地址。data 里带 id 就是更新。"""
    name = str(data.get('name', '')).strip()
    phone = str(data.get('phone', '')).strip()
    region = str(data.get('region', '')).strip()
    detail = str(data.get('detail', '')).strip()
    is_default = 1 if data.get('isDefault') else 0

    if not name or not PHONE_RE.match(phone) or not region or not detail:
        return None, '姓名、手机号、地区、详细地址都要填'

    conn = get_conn()
    now = time.strftime('%Y-%m-%d %H:%M:%S')

    try:
        addr_id = int(data.get('id') or 0)
    except (TypeError, ValueError):
        addr_id = 0

    if is_default:
        conn.execute('UPDATE addresses SET is_default = 0 WHERE owner_key = ?', (owner_key,))

    if addr_id:
        row = conn.execute('SELECT id FROM addresses WHERE id = ? AND owner_key = ?',
                           (addr_id, owner_key)).fetchone()
        if not row:
            conn.close()
            return None, '地址不存在'
        conn.execute(
            'UPDATE addresses SET name = ?, phone = ?, region = ?, detail = ?, '
            'is_default = ? WHERE id = ?',
            (name, phone, region, detail, is_default, addr_id))
    else:
        cur = conn.execute(
            'INSERT INTO addresses (owner_key, name, phone, region, detail, is_default, '
            'created_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
            (owner_key, name, phone, region, detail, is_default, now))
        addr_id = cur.lastrowid

    conn.commit()
    conn.close()
    return addr_id, ''


def delete_address(owner_key, addr_id):
    conn = get_conn()
    cur = conn.execute('DELETE FROM addresses WHERE id = ? AND owner_key = ?',
                       (addr_id, owner_key))
    conn.commit()
    removed = cur.rowcount
    conn.close()
    return removed > 0


# ---------------- 微信登录 ----------------
def wx_code_to_openid(code):
    """用 wx.login 的 code 换 openid。

    没配置 WX_APPID / WX_SECRET 时返回 (None, '未配置')，
    调用方会退回设备 key —— 功能不受影响，只是换设备不同步。
    """
    if not (WX_APPID and WX_SECRET):
        return None, '未配置 WX_APPID / WX_SECRET'
    if not code:
        return None, '缺少 code'

    url = ('https://api.weixin.qq.com/sns/jscode2session'
           '?appid=%s&secret=%s&js_code=%s&grant_type=authorization_code'
           % (WX_APPID, urllib.parse.quote(WX_SECRET),
              urllib.parse.quote(str(code))))
    try:
        with urllib.request.urlopen(url, timeout=8) as resp:
            data = json.loads(resp.read().decode('utf-8'))
    except Exception as e:
        return None, '请求微信服务器失败：%s' % e

    if data.get('openid'):
        conn = get_conn()
        now = time.strftime('%Y-%m-%d %H:%M:%S')
        conn.execute(
            'INSERT INTO wx_users (openid, created_at, last_login) VALUES (?, ?, ?) '
            'ON CONFLICT(openid) DO UPDATE SET last_login = ?',
            (data['openid'], now, now, now))
        conn.commit()
        conn.close()
        return data['openid'], ''

    return None, data.get('errmsg') or '微信返回错误 %s' % data.get('errcode')


# ---------------- 新订单通知 ----------------
def _order_text(payload):
    """把订单信息拼成一段人看的话。"""
    lines = ['收到新订单']
    if payload.get('name'):
        lines.append('收货人：%s' % payload.get('name'))
    if payload.get('phone'):
        lines.append('手机：%s' % payload.get('phone'))
    if payload.get('goodsName'):
        lines.append('商品：%s × %s' % (payload.get('goodsName'), payload.get('qty')))
    if payload.get('items'):
        detail = '、'.join('%s×%s' % (i.get('goodsId', ''), i.get('qty', ''))
                           for i in payload['items'])
        lines.append('商品：%s' % detail)
    if payload.get('total') is not None:
        lines.append('金额：¥%s' % payload.get('total'))
    if payload.get('address'):
        lines.append('地址：%s' % payload.get('address'))
    if payload.get('id'):
        lines.append('订单号：%s' % payload.get('id'))
    if payload.get('groupNo'):
        lines.append('批次号：%s' % payload.get('groupNo'))
    return '\n'.join(lines)


def notify_new_order(payload):
    """有新订单时推给商家。

    支持三种通道，按优先级：
      1. PUSHPLUS_TOKEN   → PushPlus，推到个人微信
      2. SERVERCHAN_KEY   → Server酱，推到个人微信
      3. NOTIFY_WEBHOOK   → 通用机器人（企业微信/钉钉）
    都没配置就什么都不做。
    """
    text = _order_text(payload)

    def post_json(url, body_obj):
        body = json.dumps(body_obj, ensure_ascii=False).encode('utf-8')
        req = urllib.request.Request(
            url, data=body, headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.read().decode('utf-8', 'ignore')[:200]

    def worker():
        try:
            if PUSHPLUS_TOKEN:
                r = post_json('https://www.pushplus.plus/send', {
                    'token': PUSHPLUS_TOKEN,
                    'title': '山里红果园 · 新订单',
                    'content': text.replace('\n', '<br>'),
                    'template': 'html',
                })
                print('  已通过 PushPlus 发送：%s' % r)
            elif SERVERCHAN_KEY:
                r = post_json('https://sctapi.ftqq.com/%s.send' % SERVERCHAN_KEY,
                              {'title': '山里红果园 · 新订单', 'desp': text})
                print('  已通过 Server酱 发送：%s' % r)
            elif NOTIFY_WEBHOOK:
                r = post_json(NOTIFY_WEBHOOK, {
                    'msgtype': 'text',
                    'text': {'content': text},
                    'order': payload,
                })
                print('  已发送通知：%s' % r)
            else:
                return
        except Exception as e:
            print('  通知发送失败：%s' % e)

    threading.Thread(target=worker, daemon=True).start()


def list_intents(page=1, size=PAGE_SIZE_DEFAULT, only_uncontacted=False, q=''):
    size = max(1, min(PAGE_SIZE_MAX, int(size)))
    page = max(1, int(page))
    offset = (page - 1) * size
    clauses = []
    args = []
    if only_uncontacted:
        clauses.append('contacted = 0')
    q = str(q or '').strip()
    if q:
        clauses.append('(CAST(id AS TEXT) LIKE ? OR name LIKE ? OR phone LIKE ?)')
        like = '%' + q + '%'
        args.extend([like, like, like])
    where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''

    conn = get_conn()
    total = conn.execute('SELECT COUNT(*) AS c FROM intents ' + where, args).fetchone()['c']
    all_count = conn.execute('SELECT COUNT(*) AS c FROM intents').fetchone()['c']
    pending = conn.execute('SELECT COUNT(*) AS c FROM intents WHERE contacted = 0').fetchone()['c']

    rows = [dict(r) for r in conn.execute(
        'SELECT * FROM intents ' + where + ' ORDER BY id DESC LIMIT ? OFFSET ?',
        args + [size, offset]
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


def stats_intents():
    """Return dashboard statistics without changing the existing list contract."""
    active_statuses = ('submitted', 'confirmed', 'shipped', 'arrived')
    conn = get_conn()
    summary_row = conn.execute("""
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN status IN (?, ?, ?, ?) THEN 1 ELSE 0 END) AS active,
            SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed,
            SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled,
            SUM(CASE WHEN status = 'submitted' THEN 1 ELSE 0 END) AS submitted,
            SUM(CASE WHEN status = 'confirmed' THEN 1 ELSE 0 END) AS confirmed,
            SUM(CASE WHEN status = 'shipped' THEN 1 ELSE 0 END) AS shipped,
            SUM(CASE WHEN status = 'arrived' THEN 1 ELSE 0 END) AS arrived,
            SUM(CASE WHEN contacted = 0 THEN 1 ELSE 0 END) AS uncontacted,
            COALESCE(SUM(CASE WHEN status <> 'cancelled' THEN total_price ELSE 0 END), 0) AS amountAll,
            COALESCE(SUM(CASE WHEN status IN (?, ?, ?, ?) THEN total_price ELSE 0 END), 0) AS amountActive,
            SUM(CASE WHEN date(created_at) = date('now', 'localtime') THEN 1 ELSE 0 END) AS today,
            SUM(CASE WHEN date(created_at) >= date('now', 'localtime', '-6 day') THEN 1 ELSE 0 END) AS week
        FROM intents
    """, active_statuses + active_statuses).fetchone()

    goods_rows = conn.execute("""
        SELECT goods_id AS id, goods_name AS name,
               COUNT(*) AS orders,
               COALESCE(SUM(qty), 0) AS qty,
               COALESCE(SUM(total_price), 0) AS amount
        FROM intents
        GROUP BY goods_id, goods_name
        ORDER BY amount DESC
    """).fetchall()

    daily_rows = conn.execute("""
        SELECT date(created_at) AS date, COUNT(*) AS orders,
               COALESCE(SUM(total_price), 0) AS amount
        FROM intents
        WHERE date(created_at) >= date('now', 'localtime', '-13 day')
        GROUP BY date(created_at)
    """).fetchall()
    conn.close()

    daily_map = {row['date']: row for row in daily_rows}
    today = time.localtime()
    daily = []
    for days_ago in range(13, -1, -1):
        stamp = time.mktime((today.tm_year, today.tm_mon, today.tm_mday - days_ago,
                             0, 0, 0, 0, 0, -1))
        date_text = time.strftime('%Y-%m-%d', time.localtime(stamp))
        row = daily_map.get(date_text)
        daily.append({
            'date': date_text,
            'orders': int(row['orders']) if row else 0,
            'amount': round(float(row['amount']), 2) if row else 0.0,
        })

    return {
        'ok': True,
        'summary': {
            'total': int(summary_row['total'] or 0),
            'active': int(summary_row['active'] or 0),
            'completed': int(summary_row['completed'] or 0),
            'cancelled': int(summary_row['cancelled'] or 0),
            'submitted': int(summary_row['submitted'] or 0),
            'confirmed': int(summary_row['confirmed'] or 0),
            'shipped': int(summary_row['shipped'] or 0),
            'arrived': int(summary_row['arrived'] or 0),
            'uncontacted': int(summary_row['uncontacted'] or 0),
            'amountAll': round(float(summary_row['amountAll'] or 0), 2),
            'amountActive': round(float(summary_row['amountActive'] or 0), 2),
            'today': int(summary_row['today'] or 0),
            'week': int(summary_row['week'] or 0),
        },
        'goods': [{
            'id': row['id'] or '',
            'name': row['name'] or '',
            'orders': int(row['orders'] or 0),
            'qty': round(float(row['qty'] or 0), 2),
            'amount': round(float(row['amount'] or 0), 2),
        } for row in goods_rows],
        'daily': daily,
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
        'groupNo': (d['group_no'] if 'group_no' in d.keys() else '') or '',
        'reviewed': has_reviewed(d['id']),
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
    <p class="sub" style="margin-top:18px">
      账号被锁了？<a href="/unlock" style="color:#E8762C">用恢复码解锁</a>
    </p>
  </form>
</body>
</html>
"""


UNLOCK_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>解锁 · 山里红果园</title>
<style>
  * { box-sizing: border-box; }
  body { margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
         background:#FBF7F1; color:#2B2118;
         font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif; }
  .box { width:360px; padding:34px 30px; background:#fff; border-radius:16px;
         box-shadow:0 10px 40px rgba(88,60,30,.10); }
  h1 { margin:0 0 6px; font-size:20px; }
  .sub { margin:0 0 22px; font-size:13px; color:#9C8F82; line-height:1.6; }
  label { display:block; margin:14px 0 6px; font-size:13px; color:#5C5045; }
  input { width:100%; padding:11px 12px; font-size:16px; letter-spacing:1px;
          border:1px solid #E4DACD; border-radius:9px; outline:0; font-family:inherit; }
  input:focus { border-color:#E8762C; }
  button { width:100%; margin-top:22px; padding:12px; font-size:15px; font-weight:600;
           color:#fff; background:#E8762C; border:0; border-radius:9px; cursor:pointer;
           font-family:inherit; }
  button:hover { background:#D25F1B; }
  .err { margin-top:16px; padding:10px 12px; background:#FDECEA; color:#C0392B;
         font-size:13px; border-radius:8px; }
  .ok { margin-top:16px; padding:10px 12px; background:#EAF7EF; color:#2E8B57;
        font-size:13px; border-radius:8px; }
  .back { display:block; margin-top:18px; text-align:center; font-size:13px;
          color:#9C8F82; text-decoration:none; }
</style>
</head>
<body>
  <form class="box" method="post" action="/unlock">
    <h1>账号解锁</h1>
    <p class="sub">
      输入恢复码解除锁定。恢复码是首次启动时生成的那串字符，
      形如 ABCD-EFGH-IJKL-MNOP，写在服务器的 data/recovery_code.txt 里。
    </p>
    <label>恢复码</label>
    <input name="code" autocomplete="off" autofocus
           placeholder="ABCD-EFGH-IJKL-MNOP">
    <button type="submit">解锁</button>
    __ERROR__
    <a class="back" href="/login">返回登录</a>
  </form>
</body>
</html>
"""



ADMIN_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>山里红果园 · 管理后台</title>
  <style>
    * { box-sizing: border-box; }
    body { margin: 0; background: #f4f6fb; color: #1b2434; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif; }
    button, input, select { font: inherit; }
    button, a { cursor: pointer; }
    .app { min-height: 100vh; display: flex; }
    .side { position: fixed; inset: 0 auto 0 0; width: 200px; padding: 24px 14px; background: #fff; border-right: 1px solid #edf0f7; }
    .brand { display: flex; gap: 10px; align-items: center; padding: 0 8px 28px; }
    .brand-icon { width: 34px; height: 34px; display: grid; place-items: center; border-radius: 11px; background: #3b6ff5; color: #fff; }
    .brand strong, .brand small { display: block; }
    .brand small, .user, .meta, .empty { color: #7a8699; font-size: 12px; }
    .nav { display: grid; gap: 5px; }
    .nav a, .logout { color: #7a8699; text-decoration: none; font-size: 13px; }
    .nav a { display: block; padding: 11px 12px; border-radius: 10px; }
    .nav a:hover, .nav a.active { background: #eef3ff; color: #3b6ff5; }
    .logout { position: absolute; bottom: 22px; left: 26px; }
    .main { min-width: 0; flex: 1; margin-left: 200px; padding: 28px 34px 44px; }
    .topbar, .panel-head, .tools { display: flex; align-items: center; gap: 14px; }
    .topbar { margin-bottom: 26px; }
    .topbar h1 { margin: 0; font-size: 24px; }
    .tools { margin-left: auto; }
    .search { width: 220px; padding: 10px 13px; border: 1px solid #edf0f7; border-radius: 10px; background: #fff; }
    .btn { padding: 10px 15px; border: 0; border-radius: 10px; background: #3b6ff5; color: #fff; font-size: 13px; }
    .secondary { border: 1px solid #dce5ff; background: #fff; color: #3b6ff5; }
    .stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 16px; margin-bottom: 22px; }
    .stat-card, .panel { border-radius: 16px; background: #fff; box-shadow: 0 2px 12px rgba(20, 40, 80, .06); }
    .stat-card { padding: 20px 22px; }
    .stat-card .label { color: #7a8699; font-size: 13px; }
    .stat-card .num { margin-top: 9px; font-size: 32px; font-weight: 700; }
    .blue, .money { color: #3b6ff5; }
    .panel { overflow: hidden; margin-bottom: 22px; }
    .panel-head { padding: 20px 22px; border-bottom: 1px solid #edf0f7; }
    .panel-head h2 { margin: 0; font-size: 16px; }
    .meta { margin-left: auto; }
    .page-size { padding: 6px 8px; border: 1px solid #dce5ff; border-radius: 7px; color: #3b6ff5; }
    .goods-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; padding: 18px 22px 22px; }
    .goods-card { padding: 14px; border: 1px solid #edf0f7; border-radius: 12px; }
    .goods-meta { display: flex; justify-content: space-between; margin-top: 10px; color: #7a8699; font-size: 12px; }
    .progress { height: 6px; margin-top: 10px; border-radius: 6px; background: #edf0f7; }
    .progress i { display: block; height: 100%; border-radius: inherit; background: #3b6ff5; }
    .monitor-body { padding: 18px 22px 22px; }
    .trend { width: 100%; height: 220px; }
    .trend text { fill: #7a8699; font-size: 10px; }
    .trend rect { fill: #3b6ff5; opacity: .82; }
    .trend rect:hover { opacity: 1; }
    .status-row { display: flex; flex-wrap: wrap; gap: 8px; }
    .status-pill { padding: 6px 10px; border-radius: 999px; color: #fff; font-size: 12px; }
    .submitted { background: #8a94a6; } .confirmed { background: #3b6ff5; } .shipped { background: #e99938; } .arrived { background: #d66a26; } .completed { background: #2a9d62; } .cancelled { background: #d14c4c; }
    .table-wrap { overflow: auto; }
    table { width: 100%; min-width: 1110px; border-collapse: collapse; }
    th, td { padding: 14px 15px; border-bottom: 1px solid #edf0f7; text-align: left; white-space: nowrap; font-size: 12.5px; }
    th { background: #f8f9fc; color: #7a8699; font-size: 12px; }
    .addr { max-width: 180px; overflow: hidden; color: #7a8699; text-overflow: ellipsis; }
    .tag, .status-sel, .mark, .eta, .track { padding: 5px 8px; border: 1px solid #dce5ff; border-radius: 7px; background: #fff; color: #3b6ff5; font-size: 11px; }
    .tag { background: #eef3ff; }
    .mark.done { background: #e9f8f0; color: #218653; }
    .pager { display: flex; justify-content: center; gap: 12px; margin: 22px; font-size: 12px; }
    .pager button { padding: 7px 12px; border: 1px solid #dce5ff; border-radius: 8px; background: #fff; color: #3b6ff5; }
    .modal { position: fixed; inset: 0; display: none; align-items: center; justify-content: center; background: rgba(20, 35, 65, .38); z-index: 20; }
    .modal.show { display: flex; }
    .modal-box { width: 390px; padding: 25px; border-radius: 16px; background: #fff; }
    .modal-box label { display: block; margin: 14px 0 6px; color: #7a8699; font-size: 12px; }
    .modal-box input { width: 100%; padding: 10px 12px; border: 1px solid #dce2ed; border-radius: 9px; }
    .modal-err { min-height: 18px; margin-top: 10px; color: #d14c4c; font-size: 12px; }
    .modal-actions { display: flex; gap: 10px; margin-top: 15px; }
    .modal-actions button { flex: 1; }
    @media (max-width: 900px) { .app { display: block; } .side { position: relative; width: 100%; height: auto; } .main { margin-left: 0; padding: 22px 16px; } .stats { grid-template-columns: repeat(2, minmax(0, 1fr)); } .topbar { flex-wrap: wrap; } .tools { width: 100%; margin-left: 0; } .search { flex: 1; width: auto; } }
  </style>
</head>
<body>
  <div class="app"><aside class="side"><div class="brand"><div class="brand-icon">🍊</div><div><strong>山里红果园</strong><small>管理后台</small></div></div><nav class="nav"><a href="#overview" class="active">⌂ 总览</a><a href="#orders">▤ 订单</a><a href="/admin/goods">☰ 商品管理</a><a href="/admin/shop">⚙ 店铺设置</a><a href="#prices" onclick="openPrice();return false">¥ 价格管理</a><a href="/api/export.csv" id="csv">⇩ 导出 CSV</a><a href="#password" onclick="openPwd();return false">⚿ 修改密码</a></nav><a class="logout" href="/logout">↪ 退出登录</a></aside>
    <main class="main"><div class="topbar" id="overview"><div><h1>订单总览</h1><span class="user">欢迎，__USER__</span></div><div class="tools"><input id="search" class="search" placeholder="搜索订单号、姓名或手机号"><button class="btn secondary" onclick="load()">↻ 刷新</button></div></div>
      <section class="stats"><div class="stat-card"><div class="label">总订单数</div><div class="num blue" id="totalNum">—</div></div><div class="stat-card"><div class="label">进行中</div><div class="num" id="pendingNum">—</div></div><div class="stat-card"><div class="label">已完成</div><div class="num" id="doneNum">—</div></div><div class="stat-card"><div class="label">合计金额（¥）</div><div class="num" id="amountNum">—</div></div></section>
      <section class="panel"><div class="panel-head"><h2>品种汇总</h2></div><div id="goodsPanel" class="goods-grid"></div></section>
      <section class="panel"><div class="panel-head"><h2>数据监测</h2></div><div id="monitorPanel" class="monitor-body"></div></section>
      <section class="panel" id="orders"><div class="panel-head"><h2>订单列表</h2><label class="meta"><input type="checkbox" id="onlyUn" onchange="gotoPage(1)"> 只看未联系 <span id="stat"></span></label><select id="pageSize" class="page-size" onchange="state.page=1;PAGE_SIZE=Number(this.value);load()"><option>10</option><option selected>20</option><option>50</option><option>100</option></select></div><div id="content"></div></section><div class="pager" id="pager"></div></main></div>
  <div class="modal" id="pwdModal"><div class="modal-box"><h2>修改密码</h2><label>当前密码</label><input type="password" id="pwdOld"><label>新密码</label><input type="password" id="pwdNew"><label>确认新密码</label><input type="password" id="pwdNew2"><div class="modal-err" id="pwdErr"></div><div class="modal-actions"><button class="btn secondary" onclick="closePwd()">取消</button><button class="btn" onclick="submitPwd()">确认修改</button></div></div></div>
  <div class="modal" id="priceModal"><div class="modal-box"><h2>价格管理</h2><div id="priceRows"></div><div class="modal-err" id="priceErr"></div><div class="modal-actions"><button class="btn secondary" onclick="closePrice()">取消</button><button class="btn" onclick="savePrices()">保存</button></div></div></div>
  <script>
    var GOODS=__GOODS__, PAGE_SIZE=20, state={page:1,items:[]};
    var STATUS_LIST=[['submitted','已提交'],['confirmed','已确认'],['shipped','已发货'],['arrived','已到达'],['completed','已完成'],['cancelled','已取消']];
    function esc(s){return String(s==null?'':s).replace(/[&<>\"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;'}[c];});}
    function goodsEntries(){return Object.keys(GOODS||{}).map(function(k){return[k,GOODS[k]];});}
    function gotoPage(n){state.page=n;load();}
    function load(){var only=document.getElementById('onlyUn').checked?'1':'0';var q=document.getElementById('search').value.trim();document.getElementById('content').innerHTML='<div class="empty">加载中…</div>';fetch('/api/intents?page='+state.page+'&size='+PAGE_SIZE+'&onlyUn='+only+'&only='+only+'&q='+encodeURIComponent(q)).then(function(r){return r.json();}).then(function(d){if(!d.ok)throw Error(d.error||'加载失败');state.items=d.items||[];render(d);}).catch(function(e){document.getElementById('content').innerHTML='<div class="empty">'+esc(e.message)+'</div>';});}
    function loadStats(){fetch('/api/stats').then(function(r){return r.json();}).then(function(d){if(!d.ok)throw Error(d.error||'统计加载失败');var s=d.summary||{};document.getElementById('totalNum').textContent=s.total||0;document.getElementById('pendingNum').textContent=s.active||0;document.getElementById('doneNum').textContent=s.completed||0;document.getElementById('amountNum').textContent=Number(s.amountAll||0).toFixed(2);var max=Math.max.apply(null,(d.goods||[]).map(function(g){return Number(g.amount)||0;}).concat([1]));document.getElementById('goodsPanel').innerHTML=(d.goods||[]).map(function(g){return'<div class="goods-card"><b>'+esc(g.name)+'</b><div class="goods-meta"><span>'+g.orders+' 单 · '+Number(g.qty).toFixed(2)+' 斤</span><b>¥'+Number(g.amount).toFixed(2)+'</b></div><div class="progress"><i style="width:'+(Number(g.amount)/max*100).toFixed(1)+'%"></i></div></div>';}).join('')||'<div class="empty">暂无品种数据</div>';renderMonitor(d);}).catch(function(e){document.getElementById('monitorPanel').innerHTML='<div class="empty">'+esc(e.message)+'</div>';});}
    function renderMonitor(d){var daily=d.daily||[],width=760,bottom=156,gap=width/Math.max(daily.length,1),max=Math.max.apply(null,daily.map(function(x){return x.orders;}).concat([1])),bars='';daily.forEach(function(x,i){var bh=x.orders/max*125,xp=i*gap+gap*.22;bars+='<rect x="'+xp.toFixed(1)+'" y="'+(bottom-bh).toFixed(1)+'" width="'+(gap*.56).toFixed(1)+'" height="'+bh.toFixed(1)+'" rx="3"><title>'+esc(x.date)+' · '+x.orders+' 单 · ¥'+Number(x.amount).toFixed(2)+'</title></rect><text x="'+(xp+gap*.28).toFixed(1)+'" y="178" text-anchor="middle">'+esc(x.date.slice(5))+'</text>';});var pills=STATUS_LIST.map(function(x){return'<span class="status-pill '+x[0]+'">'+x[1]+' '+(d.summary[x[0]]||0)+'</span>';});document.getElementById('monitorPanel').innerHTML='<svg class="trend" viewBox="0 0 '+width+' 190"><line x1="0" y1="'+bottom+'" x2="'+width+'" y2="'+bottom+'" stroke="#dce2ed" />'+bars+'</svg><div class="status-row">'+pills.join('')+'</div>';}
    function statusOptions(cur){return STATUS_LIST.map(function(s){return'<option value="'+s[0]+'"'+(s[0]===cur?' selected':'')+'>'+s[1]+'</option>';}).join('');}
    function render(d){document.getElementById('stat').textContent=' · 共 '+d.total+' 单';var items=state.items;if(!items.length){document.getElementById('content').innerHTML='<div class="empty">'+(d.total?'没有匹配的订单':'还没有订单')+'</div>';renderPager(d);return;}var h='<div class="table-wrap"><table><thead><tr><th>订单号</th><th>品种</th><th>数量</th><th>金额</th><th>收货人</th><th>手机</th><th>地址</th><th>物流</th><th>状态</th><th>操作</th></tr></thead><tbody>';items.forEach(function(r){h+='<tr><td>#'+esc(r.id)+'</td><td><span class="tag">'+esc(r.goods_name||'')+'</span></td><td>'+esc(r.qty)+' '+esc(r.unit)+'</td><td class="money">¥'+(Number(r.total_price)||0).toFixed(2)+'</td><td>'+esc(r.name)+'</td><td>'+esc(r.phone)+'</td><td class="addr">'+esc(r.address||'—')+'</td><td><button class="track" data-id="'+r.id+'" data-tracking="'+esc(r.tracking||'')+'">'+esc(r.tracking||'填写单号')+'</button></td><td><select class="status-sel" data-id="'+r.id+'">'+statusOptions(r.status||'submitted')+'</select></td><td><button class="mark'+(r.contacted?' done':'')+'" data-id="'+r.id+'" data-c="'+(r.contacted?1:0)+'">'+(r.contacted?'✓ 已联系':'标记已联系')+'</button> <button class="eta" data-id="'+r.id+'" data-eta="'+esc(r.eta||'')+'">'+esc(r.eta||'设置到达时间')+'</button></td></tr>';});h+='</tbody></table></div>';var box=document.getElementById('content');box.innerHTML=h;box.onclick=function(e){var x=e.target.closest&&e.target.closest('.mark');if(x)return toggleContacted(x.dataset.id,x.dataset.c==='1'?0:1);x=e.target.closest&&e.target.closest('.eta');if(x)return editEta(x.dataset.id,x.dataset.eta);x=e.target.closest&&e.target.closest('.track');if(x)return editTracking(x.dataset.id,x.dataset.tracking);};box.onchange=function(e){if(e.target.classList.contains('status-sel'))updateStatus(e.target.dataset.id,e.target.value);};renderPager(d);}
    function renderPager(d){var el=document.getElementById('pager');if(d.pages<=1){el.innerHTML='';return;}el.innerHTML='<button '+(state.page<=1?'disabled':'')+' onclick="gotoPage('+(state.page-1)+')">上一页</button><span>第 '+state.page+' / '+d.pages+' 页</span><button '+(state.page>=d.pages?'disabled':'')+' onclick="gotoPage('+(state.page+1)+')">下一页</button>';}
    function updateStatus(id,status){fetch('/api/intents/status',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:Number(id),status:status})}).then(function(r){return r.json();}).then(function(d){if(d.ok){load();loadStats();}else alert(d.error||'更新失败');});}
    function editTracking(id,current){var v=prompt('请输入物流单号',current||'');if(v===null)return;fetch('/api/intents/status',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:Number(id),tracking:v})}).then(function(r){return r.json();}).then(function(d){if(d.ok)load();else alert(d.error||'保存失败');});}
    function editEta(id,current){var v=prompt('请输入预计到达时间',current||'');if(v===null)return;fetch('/api/intents/status',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:Number(id),eta:v})}).then(function(r){return r.json();}).then(function(d){if(d.ok)load();else alert(d.error||'保存失败');});}
    function toggleContacted(id,contacted){fetch('/api/intents/contacted',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:Number(id),contacted:!!contacted})}).then(function(r){return r.json();}).then(function(d){if(d.ok)load();else alert(d.error||'操作失败');});}
    function openPrice(){document.getElementById('priceErr').textContent='';document.getElementById('priceModal').classList.add('show');fetch('/api/prices').then(function(r){return r.json();}).then(function(d){var p=d.prices||{};document.getElementById('priceRows').innerHTML=goodsEntries().map(function(x){return'<div><span>'+esc(x[1])+'</span><input id="p_'+x[0]+'" type="number" step="0.1" value="'+(p[x[0]]||'')+'"></div>';}).join('');});}
    function closePrice(){document.getElementById('priceModal').classList.remove('show');}
    function savePrices(){var m={},bad=false;goodsEntries().forEach(function(x){var v=parseFloat(document.getElementById('p_'+x[0]).value);if(!isFinite(v)||v<=0)bad=true;else m[x[0]]=v;});if(bad){document.getElementById('priceErr').textContent='每一项都要填写大于 0 的数字';return;}fetch('/api/prices',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({prices:m})}).then(function(r){return r.json();}).then(function(d){if(d.ok){closePrice();load();}else document.getElementById('priceErr').textContent=d.error||'保存失败';});}
    function openPwd(){document.getElementById('pwdErr').textContent='';document.getElementById('pwdModal').classList.add('show');} function closePwd(){document.getElementById('pwdModal').classList.remove('show');}
    function submitPwd(){var o=document.getElementById('pwdOld').value,n=document.getElementById('pwdNew').value,n2=document.getElementById('pwdNew2').value,e=document.getElementById('pwdErr');if(!o)return e.textContent='请输入当前密码';if(n.length<12)return e.textContent='新密码至少 12 位';if(n!==n2)return e.textContent='两次输入的新密码不一致';fetch('/api/change-password',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({old:o,new:n})}).then(function(r){return r.json();}).then(function(d){if(d.ok)location.href='/login';else e.textContent=d.error||'修改失败';});}
    document.getElementById('search').addEventListener('input',function(){state.page=1;load();}); load(); loadStats();
  </script>
</body>
</html>
"""

# ---------------- HTTP 服务 ----------------
class Handler(BaseHTTPRequestHandler):
    server_version = 'ShanlihongServer/0.3'

    def log_message(self, fmt, *args):
        print('[%s] %s' % (time.strftime('%H:%M:%S'), fmt % args))

    # ---- 客户端 IP ----
    def client_ip(self):
        """取真实客户端 IP。

        经过 Cloudflare 隧道时，self.client_address 全是 127.0.0.1，
        真正的来源在 CF-Connecting-IP / X-Forwarded-For 里。
        """
        for header in ('CF-Connecting-IP', 'X-Forwarded-For'):
            value = self.headers.get(header)
            if value:
                return value.split(',')[0].strip()
        return self.client_address[0]

    def is_https(self):
        """判断这个请求在客户端看来是不是 HTTPS（决定 cookie 要不要加 Secure）。"""
        if isinstance(self.connection, ssl.SSLSocket):
            return True
        return (self.headers.get('X-Forwarded-Proto') or '').lower() == 'https'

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

        if path == '/unlock':
            self._send(200, UNLOCK_HTML.replace('__ERROR__', ''),
                       'text/html; charset=utf-8')
            return

        # 商品管理 / 店铺设置：独立 HTML 文件，方便改样式
        if path in ('/admin/goods', '/admin/shop'):
            user = self._current_user()
            if not user:
                self._redirect('/login')
                return
            fname = 'goods.html' if path == '/admin/goods' else 'shop.html'
            fp = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', fname)
            try:
                with open(fp, encoding='utf-8') as f:
                    html = f.read().replace('__USER__', user)
            except Exception as e:
                self._send(500, '页面文件读不到：%s' % e, 'text/plain; charset=utf-8')
                return
            self._send(200, html, 'text/html; charset=utf-8')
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

        # 商品列表（公开，小程序首页用）
        if path == '/api/goods':
            include_inactive = (qs.get('all', ['0'])[0] == '1')
            if include_inactive and not self._current_user():
                include_inactive = False
            rows = goods_rows(include_inactive)
            self._send(200, {'ok': True,
                             'items': [goods_public(g) for g in rows]})
            return

        # 店铺信息（公开）
        if path == '/api/shop':
            shop = get_shop()
            self._send(200, {'ok': True, 'shop': {
                'name': shop.get('name', ''),
                'owner': shop.get('owner', ''),
                'slogan': shop.get('slogan', ''),
                'desc': shop.get('intro', ''),
                'priceNote': shop.get('price_note', ''),
                'phone': shop.get('phone', ''),
                'wechat': shop.get('wechat', ''),
                'address': shop.get('address', ''),
                'shippingFee': shop.get('shipping_fee', 0),
                'minOrder': shop.get('min_order', 0),
                'notice': shop.get('notice', ''),
            }})
            return

        # 全部品种的星级汇总（首页显示用）
        if path == '/api/reviews/summary':
            summary = review_summary()
            self._send(200, {'ok': True, 'summary': summary})
            return

        # 某个品种的评价列表
        if path == '/api/reviews':
            goods_id = qs.get('goodsId', [''])[0].strip()
            if not goods_id:
                self._send(400, {'ok': False, 'error': '缺少 goodsId'})
                return
            rows = reviews_for_goods(goods_id)
            items = [{
                'rating': r['rating'],
                'content': r['content'] or '',
                'name': mask_name(r['name']),
                'createdAt': r['created_at'] or '',
            } for r in rows]
            avg = round(sum(r['rating'] for r in rows) / len(rows), 1) if rows else 0
            self._send(200, {
                'ok': True,
                'goodsId': goods_id,
                'avg': avg,
                'count': len(items),
                'items': items,
            })
            return

        # 收货地址列表（公开接口，凭用户 key）
        if path == '/api/addresses':
            owner = qs.get('key', [''])[0].strip()
            if not owner:
                self._send(400, {'ok': False, 'error': '缺少 key'})
                return
            rows = list_addresses(owner)
            items = [{
                'id': r['id'],
                'name': r['name'] or '',
                'phone': r['phone'] or '',
                'region': r['region'] or '',
                'detail': r['detail'] or '',
                'isDefault': bool(r['is_default']),
            } for r in rows]
            self._send(200, {'ok': True, 'items': items})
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

        # 按批次号取整单（购物车一次买多个品种）
        if path == '/api/order-group':
            group = qs.get('group', [''])[0].strip()
            key = qs.get('key', [''])[0].strip()
            phone = qs.get('phone', [''])[0].strip()
            name = qs.get('name', [''])[0].strip()

            rows = orders_by_group(group)
            if not rows:
                self._send(404, {'ok': False, 'error': '没有这个订单批次'})
                return
            if not order_matches(rows[0], key, phone, name):
                self._send(403, {'ok': False, 'error': '无权查看这个订单'})
                return

            items = [public_order(r) for r in rows]
            total = round(sum(float(r['total_price'] or 0) for r in rows), 2)
            qty_total = round(sum(float(r['qty'] or 0) for r in rows), 2)
            self._send(200, {
                'ok': True,
                'groupNo': group,
                'items': items,
                'total': total,
                'qtyTotal': qty_total,
                'flow': STATUS_FLOW,
                'version': ORDER_VERSION,
            })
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
            only = qs.get('only', qs.get('onlyUn', ['0']))[0] == '1'
            q = qs.get('q', [''])[0]
            try:
                data = list_intents(int(page), int(size), only, q)
            except ValueError:
                self._send(400, {'ok': False, 'error': 'page / size 必须是数字'})
                return
            data['ok'] = True
            self._send(200, data)
            return

        if path == '/api/stats':
            self._send(200, stats_intents())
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

        # 用恢复码解锁（账号被锁时的自救通道）
        if path == '/unlock':
            form = urllib.parse.parse_qs(raw_body.decode('utf-8', 'ignore'))
            code = (form.get('code', [''])[0] or '').strip()

            if not code:
                self._send(400, UNLOCK_HTML.replace(
                    '__ERROR__', '<div class="err">请输入恢复码</div>'),
                    'text/html; charset=utf-8')
                return

            if not verify_recovery_code(ADMIN_USERNAME, code):
                self._send(401, UNLOCK_HTML.replace(
                    '__ERROR__', '<div class="err">恢复码不正确</div>'),
                    'text/html; charset=utf-8')
                print('  恢复码验证失败（来源 %s）' % self.client_ip())
                return

            clear_failures(ADMIN_USERNAME)
            clear_failures('ip:' + self.client_ip())
            print('  %s 使用恢复码解锁成功' % ADMIN_USERNAME)
            self._send(200, UNLOCK_HTML.replace(
                '__ERROR__', '<div class="ok">已解锁，请返回登录页重新登录。</div>'),
                'text/html; charset=utf-8')
            return

        # 登录表单是 form-encoded，其余是 JSON
        if path == '/login':
            form = urllib.parse.parse_qs(raw_body.decode('utf-8', 'ignore'))
            username = (form.get('username', [''])[0] or '').strip()
            password = form.get('password', [''])[0] or ''
            ip_key = 'ip:' + self.client_ip()

            # 这个来源被封锁了吗？（按 IP 封，不连累你自己的账号）
            ip_left = lock_remaining(ip_key)
            if ip_left > 0:
                msg = ('这个网络地址尝试次数过多，已被暂时封锁。<br>请在 <b>%s</b> 后重试。'
                       % human_duration(ip_left))
                html = LOGIN_HTML.replace('__ERROR__', '<div class="err">%s</div>' % msg)
                self._send(429, html, 'text/html; charset=utf-8')
                return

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
                # 同时记到这个 IP 头上；超过阈值就封来源
                register_failure(ip_key, IP_LOCK_THRESHOLD, IP_LOCK_SECONDS)
                if locked:
                    msg = ('密码错误次数过多，账号已锁定 <b>%s</b>。<br>'
                           '如需立即解锁，请在服务器上运行 <b>python unlock_login.py</b>'
                           % human_duration(LOCK_SECONDS))
                else:
                    msg = '账号或密码不正确（还可尝试 %d 次）' % (LOCK_THRESHOLD - fails)
                html = LOGIN_HTML.replace('__ERROR__', '<div class="err">%s</div>' % msg)
                self._send(401, html, 'text/html; charset=utf-8')
                print('  登录失败：%s（%s）' % (username, '已锁定' if locked else '第 %d 次' % fails))
                return

            clear_failures(username)
            clear_failures(ip_key)
            token = create_session(username)
            # 走 HTTPS（或经过 Cloudflare 隧道）时给 cookie 加 Secure，
            # 防止被降级到 http 时把登录态带出去
            secure_flag = '; Secure' if self.is_https() else ''
            self._redirect('/admin', {
                'Set-Cookie': 'sid=%s; Path=/; HttpOnly; SameSite=Lax%s; Max-Age=%d'
                              % (token, secure_flag, SESSION_TTL)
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

            # ---- 购物车结算：一次买多个品种 ----
            items = data.get('items')
            if isinstance(items, list) and items:
                prices_now = get_prices()
                lines = []
                for it in items:
                    try:
                        gid = str(it.get('goodsId', ''))
                        q = float(it.get('qty', 0) or 0)
                    except Exception:
                        continue
                    if q <= 0 or gid not in prices_now:
                        continue
                    lines.append((gid, q, it))

                if not lines:
                    self._send(400, {'ok': False, 'error': '购物车是空的，或商品无效'})
                    return

                result = save_cart_order(data, self.client_ip(), lines, prices_now)
                print('  购物车下单 %s：%d 个品种，合计 ¥%.2f'
                      % (result['groupNo'], len(result['ids']), result['total']))
                if not result['duplicated']:
                    notify_new_order({
                        'type': 'new_order',
                        'groupNo': result['groupNo'],
                        'name': data.get('name', ''),
                        'phone': mask_phone(data.get('phone', '')),
                        'address': data.get('address', ''),
                        'total': result['total'],
                        'items': [{'goodsId': g, 'qty': q} for g, q, _ in lines],
                        'createdAt': time.strftime('%Y-%m-%d %H:%M:%S'),
                    })
                self._send(200, {
                    'ok': True,
                    'groupNo': result['groupNo'],
                    'ids': result['ids'],
                    'id': result['ids'][0] if result['ids'] else 0,
                    'total': result['total'],
                    'duplicated': result['duplicated'],
                })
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
                notify_new_order({
                    'type': 'new_order',
                    'id': rowid,
                    'name': data.get('name', ''),
                    'phone': mask_phone(phone),
                    'address': data.get('address', ''),
                    'goodsName': data.get('goodsName', ''),
                    'qty': data.get('qty', 0),
                    'total': total_price,
                    'createdAt': time.strftime('%Y-%m-%d %H:%M:%S'),
                })
                self._send(200, {'ok': True, 'id': rowid, 'duplicated': False})
            return

        # 微信登录：用 code 换 openid（没配置就返回 device 模式）
        if path == '/api/login':
            code = str(data.get('code', '') or '').strip()
            openid, err = wx_code_to_openid(code)
            if openid:
                self._send(200, {'ok': True, 'mode': 'wx', 'openid': openid})
            elif WX_APPID and WX_SECRET:
                self._send(200, {'ok': False, 'mode': 'wx', 'error': err})
            else:
                self._send(200, {'ok': True, 'mode': 'device',
                                 'reason': '服务端未配置 WX_APPID / WX_SECRET'})
            return

        # 保存收货地址
        if path == '/api/addresses':
            owner = str(data.get('key', '') or '').strip()
            if not owner:
                self._send(400, {'ok': False, 'error': '缺少 key'})
                return
            addr_id, err = save_address(owner, data)
            if err:
                self._send(400, {'ok': False, 'error': err})
                return
            self._send(200, {'ok': True, 'id': addr_id})
            return

        # 删除收货地址
        if path == '/api/addresses/delete':
            owner = str(data.get('key', '') or '').strip()
            try:
                addr_id = int(data.get('id'))
            except (TypeError, ValueError):
                self._send(400, {'ok': False, 'error': '地址 id 不合法'})
                return
            if not delete_address(owner, addr_id):
                self._send(404, {'ok': False, 'error': '地址不存在'})
                return
            self._send(200, {'ok': True})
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

        # 客户评价商品（订单必须已完成，每单一次）
        if path == '/api/review':
            try:
                oid = int(data.get('orderId'))
                rating = int(data.get('rating'))
            except Exception:
                self._send(400, {'ok': False, 'error': '订单号或评分不合法'})
                return

            key = str(data.get('key', '') or '').strip()
            row = get_order_by_id(oid)
            if not row:
                self._send(404, {'ok': False, 'error': '订单不存在'})
                return
            if not order_matches(row, key, None, None):
                self._send(403, {'ok': False, 'error': '无权评价这个订单'})
                return
            if (row['status'] or '') != 'completed':
                self._send(409, {'ok': False, 'error': '订单完成后才能评价'})
                return

            ok, err = create_review(
                oid, row['goods_id'], row['goods_name'], rating,
                str(data.get('content', '') or ''), key, row['name'] or '')
            if not ok:
                self._send(409, {'ok': False, 'error': err})
                return

            print('  收到评价 #%d %d 星' % (oid, rating))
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

        # 商品：新增 / 更新
        if path == '/api/admin/goods':
            ok, err = upsert_goods(data)
            if not ok:
                self._send(400, {'ok': False, 'error': err})
                return
            print('  商品已保存：%s' % data.get('id'))
            self._send(200, {'ok': True, 'id': data.get('id')})
            return

        # 商品：上架 / 下架
        if path == '/api/admin/goods/active':
            gid = str(data.get('id', '') or '').strip()
            if not set_goods_active(gid, bool(data.get('active'))):
                self._send(404, {'ok': False, 'error': '商品不存在'})
                return
            self._send(200, {'ok': True})
            return

        # 商品：删除
        if path == '/api/admin/goods/delete':
            gid = str(data.get('id', '') or '').strip()
            if not delete_goods(gid):
                self._send(404, {'ok': False, 'error': '商品不存在'})
                return
            print('  商品已删除：%s' % gid)
            self._send(200, {'ok': True})
            return

        # 店铺信息
        if path == '/api/admin/shop':
            ok, err = save_shop(data)
            if not ok:
                self._send(400, {'ok': False, 'error': err})
                return
            print('  店铺信息已保存')
            self._send(200, {'ok': True})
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
            if len(new) < MIN_PASSWORD_LEN:
                self._send(400, {'ok': False,
                                 'error': '新密码至少 %d 位' % MIN_PASSWORD_LEN})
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
