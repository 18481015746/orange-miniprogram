# -*- coding: utf-8 -*-
"""
全流程回归测试

用法（在 server 目录下执行，需先启动 server.py）：
    python smoke_test.py

覆盖：价格、下单、订单查询、状态流转、长轮询推送、确认收货、
      取消规则、防重复、后台登录、分页、CSV、权限。
"""
import json
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import http.cookiejar

BASE = 'https://127.0.0.1:8443'
HTTP_BASE = 'http://127.0.0.1:8000'
ADMIN_USER = '18481015746'
ADMIN_PASS = 'ghy13308128856'
KEY = 'smoke-device-1'
PREFIX = 'smoke-'

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

passed = 0
failed = 0


def check(name, ok, detail=''):
    global passed, failed
    if ok:
        passed += 1
        print('  ✓ %s' % name)
    else:
        failed += 1
        print('  ✗ %s   %s' % (name, detail))


def new_session():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ctx),
        urllib.request.HTTPCookieProcessor(jar)), jar


def request(opener, method, path, payload=None, base=BASE, timeout=40):
    url = base + path
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read().decode('utf-8', 'ignore')
            try:
                return resp.status, json.loads(body)
            except Exception:
                return resp.status, body
    except urllib.error.HTTPError as e:
        body = e.read().decode('utf-8', 'ignore')
        try:
            return e.code, json.loads(body)
        except Exception:
            return e.code, body


def login(opener):
    data = urllib.parse.urlencode({'username': ADMIN_USER, 'password': ADMIN_PASS}).encode()
    req = urllib.request.Request(BASE + '/login', data=data,
                                 headers={'Content-Type': 'application/x-www-form-urlencoded'},
                                 method='POST')
    with opener.open(req, timeout=15) as resp:
        return resp.status


def main():
    print('\n===== 全流程回归测试 =====\n')
    pub, _ = new_session()
    admin, _ = new_session()

    # ---------- 1. 服务可用 ----------
    print('[1] 服务可用性')
    try:
        s, d = request(pub, 'GET', '/api/health', base=HTTP_BASE + '', timeout=6)
    except Exception:
        s, d = 0, {}
    check('HTTP 8000 健康检查', s == 200, str(s))
    s, d = request(pub, 'GET', '/api/health')
    check('HTTPS 8443 健康检查', s == 200, str(s))

    # ---------- 2. 价格 ----------
    print('\n[2] 价格（公开读取）')
    s, d = request(pub, 'GET', '/api/prices')
    check('读取价格成功', s == 200 and d.get('ok'), str(s))
    prices = d.get('prices', {}) if isinstance(d, dict) else {}
    # 商家可以自己加商品，所以这里只要求默认的 5 个品种都在
    base_goods = ['wogan', 'shatangju', 'papagan', 'aiyuan', 'nanfeng']
    missing = [g for g in base_goods if g not in prices]
    check('默认五个品种都有价', not missing, '缺少 ' + ','.join(missing) if missing else '')
    wogan_price = prices.get('wogan', 0)
    check('沃柑价格 > 0', wogan_price > 0, str(wogan_price))

    # ---------- 3. 下单校验 ----------
    print('\n[3] 提交订单的校验')
    common = {
        'goodsId': 'wogan', 'goodsName': '武鸣沃柑',
        'name': '回归测试', 'phone': '13900001234',
        'qty': 4, 'unit': '斤', 'clientKey': KEY,
    }
    s, d = request(pub, 'POST', '/api/intents', dict(common, id=PREFIX + 'noaddr'))
    check('不填地址被拒', s == 400, str(s))
    s, d = request(pub, 'POST', '/api/intents',
                   dict(common, id=PREFIX + 'badphone', phone='123'))
    check('手机号格式错误被拒', s == 400, str(s))

    # ---------- 4. 正常下单 ----------
    print('\n[4] 正常下单与金额')
    payload = dict(common,
                   id=PREFIX + 'main',
                   address='广东省 深圳市 南山区 科技园南路 8 号 3 栋 1201')
    s, d = request(pub, 'POST', '/api/intents', payload)
    check('下单成功', s == 200 and d.get('ok'), str(d))
    oid = d.get('id')

    s, d = request(pub, 'GET', '/api/order?id=%d&key=%s' % (oid, KEY))
    order = d.get('order', {}) if isinstance(d, dict) else {}
    expect_total = round(wogan_price * 4, 2)
    check('金额 = 单价 × 数量', abs(order.get('totalPrice', -1) - expect_total) < 0.01,
          '%s vs %s' % (order.get('totalPrice'), expect_total))
    check('运费包邮（0）', order.get('shippingFee', -1) == 0, str(order.get('shippingFee')))
    check('地址已保存', '科技园南路' in (order.get('address') or ''), order.get('address', ''))
    check('手机号已脱敏', '****' in (order.get('phone') or ''), order.get('phone', ''))

    # ---------- 5. 防重复 ----------
    print('\n[5] 防重复提交')
    s, d = request(pub, 'POST', '/api/intents', payload)
    check('同一个 id 重复提交不新增', s == 200 and d.get('duplicated') is True, str(d))

    # ---------- 6. 权限 ----------
    print('\n[6] 订单访问权限')
    s, d = request(pub, 'GET', '/api/order?id=%d' % oid)
    check('无凭据查订单被拒', s == 403, str(s))
    s, d = request(pub, 'GET', '/api/order?id=%d&key=wrong-key' % oid)
    check('错误 key 被拒', s == 403, str(s))

    # ---------- 7. 我的订单 ----------
    print('\n[7] 我的订单')
    s, d = request(pub, 'GET', '/api/my-orders?key=' + KEY)
    check('能查到本机订单', s == 200 and len(d.get('items', [])) >= 1, str(s))

    # ---------- 8. 后台登录 ----------
    print('\n[8] 后台登录')
    s, d = request(admin, 'GET', '/api/intents')
    check('未登录读列表被拒', s == 401, str(s))
    check('登录成功', login(admin) == 200)

    # ---------- 9. 分页 ----------
    print('\n[9] 分页')
    s, d = request(admin, 'GET', '/api/intents?page=1&size=5')
    check('分页返回', s == 200 and d.get('ok'), str(s))
    check('每页不超过 5 条', len(d.get('items', [])) <= 5, str(len(d.get('items', []))))
    check('返回总数字段', 'all' in d and 'pages' in d, str(list(d.keys()))[:80])

    # ---------- 10. 长轮询 ----------
    print('\n[10] 长轮询推送')
    s, d = request(pub, 'GET', '/api/order?id=%d&key=%s' % (oid, KEY))
    ver = d.get('version', 0)
    box = {}

    def watcher():
        t0 = time.time()
        op, _ = new_session()
        s2, d2 = request(op, 'GET',
                         '/api/order/watch?id=%d&key=%s&v=%d' % (oid, KEY, ver),
                         timeout=35)
        box['elapsed'] = time.time() - t0
        box['status'] = s2
        box['order'] = d2.get('order', {}) if isinstance(d2, dict) else {}

    th = threading.Thread(target=watcher)
    th.start()
    time.sleep(1.5)
    request(admin, 'POST', '/api/intents/status', {'id': oid, 'status': 'confirmed'})
    th.join(timeout=30)
    check('状态变化后 5 秒内推送', box.get('elapsed', 99) < 5,
          '%.2fs' % box.get('elapsed', -1))
    check('推送内容是最新状态',
          box.get('order', {}).get('status') == 'confirmed',
          str(box.get('order', {}).get('status')))

    # ---------- 11. 状态流转 ----------
    print('\n[11] 状态流转与物流单号')
    s, d = request(admin, 'POST', '/api/intents/status',
                   {'id': oid, 'status': 'shipped', 'tracking': '顺丰 SF0000111122'})
    check('发货并填单号', s == 200, str(s))
    s, d = request(pub, 'GET', '/api/order?id=%d&key=%s' % (oid, KEY))
    check('客户能看到物流单号', 'SF0000111122' in (d['order'].get('tracking') or ''),
          d['order'].get('tracking', ''))

    s, d = request(admin, 'POST', '/api/intents/status', {'id': oid, 'status': 'flying'})
    check('非法状态被拒', s == 400, str(s))

    # ---------- 12. 取消规则 ----------
    print('\n[12] 取消规则')
    s, d = request(pub, 'POST', '/api/order/cancel', {'id': oid, 'key': KEY})
    check('已发货不能取消', s == 409, str(s))

    s, d = request(pub, 'POST', '/api/intents',
                   dict(payload, id=PREFIX + 'cancel', qty=1))
    oid2 = d.get('id')
    s, d = request(pub, 'POST', '/api/order/cancel', {'id': oid2, 'key': KEY})
    check('未发货可以取消', s == 200, str(s))
    s, d = request(pub, 'GET', '/api/order?id=%d&key=%s' % (oid2, KEY))
    check('取消后状态正确', d['order'].get('status') == 'cancelled',
          d['order'].get('status', ''))

    # ---------- 13. 确认收货 ----------
    print('\n[13] 确认收货')
    s, d = request(pub, 'POST', '/api/order/confirm', {'id': oid, 'key': KEY})
    check('未到达不能确认', s == 409, str(s))
    request(admin, 'POST', '/api/intents/status', {'id': oid, 'status': 'arrived'})
    s, d = request(pub, 'POST', '/api/order/confirm', {'id': oid, 'key': KEY})
    check('到达后客户可确认', s == 200, str(s))
    s, d = request(pub, 'GET', '/api/order?id=%d&key=%s' % (oid, KEY))
    check('完成方式记为 customer', d['order'].get('completedBy') == 'customer',
          d['order'].get('completedBy', ''))
    s, d = request(pub, 'POST', '/api/order/confirm', {'id': oid, 'key': KEY})
    check('重复确认被拒', s == 409, str(s))

    # ---------- 14. 改价 ----------
    print('\n[14] 改价权限')
    s, d = request(pub, 'POST', '/api/prices', {'prices': {'wogan': 0.01}})
    check('未登录不能改价', s == 401, str(s))
    s, d = request(admin, 'POST', '/api/prices', {'prices': {'wogan': 9.99}})
    check('登录后可改价', s == 200 and d.get('ok'), str(s))
    s, d = request(pub, 'GET', '/api/prices')
    check('改价后客户能读到新价', abs(d['prices']['wogan'] - 9.99) < 0.001,
          str(d['prices'].get('wogan')))
    request(admin, 'POST', '/api/prices', {'prices': {'wogan': wogan_price}})
    s, d = request(pub, 'GET', '/api/prices')
    check('改回原价', abs(d['prices']['wogan'] - wogan_price) < 0.001,
          str(d['prices'].get('wogan')))

    # ---------- 15. CSV ----------
    print('\n[15] 导出 CSV')
    req = urllib.request.Request(BASE + '/api/export.csv')
    with admin.open(req, timeout=20) as resp:
        text = resp.read().decode('utf-8-sig')
    header = text.split('\n')[0]
    check('CSV 含收货地址列', '收货地址' in header, header[:60])
    check('CSV 含金额列', '总价' in header, header[:60])
    check('CSV 含物流列', '物流' in header, header[:60])

    # ---------- 结果 ----------
    print('\n' + '=' * 44)
    print('  通过 %d 项，失败 %d 项' % (passed, failed))
    print('=' * 44 + '\n')
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
