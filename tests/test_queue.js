/**
 * 待上传队列的自动化测试
 *
 * 用 Node 直接跑，不需要开发者工具：
 *     node tests/test_queue.js
 *
 * 原理：把小程序里的 wx 对象模拟出来，就能在电脑上测队列逻辑。
 */
const path = require('path')

// ---------- 模拟小程序环境 ----------
let storage = {}
let serverUp = false
let requestCount = 0

global.wx = {
  getStorageSync(key) {
    return storage[key]
  },
  setStorageSync(key, value) {
    storage[key] = JSON.parse(JSON.stringify(value))
  },
  removeStorageSync(key) {
    delete storage[key]
  },
  request(options) {
    requestCount++
    setTimeout(function () {
      if (serverUp) {
        options.success({ statusCode: 200, data: { ok: true, id: requestCount } })
      } else {
        options.fail({ errMsg: 'request:fail connect ECONNREFUSED' })
      }
    }, 1)
  }
}

const queue = require(path.join(__dirname, '..', 'utils', 'queue.js'))

// ---------- 极简断言 ----------
let passed = 0
let failed = 0

function check(name, actual, expected) {
  const ok = JSON.stringify(actual) === JSON.stringify(expected)
  if (ok) {
    passed++
    console.log('  ✓ ' + name)
  } else {
    failed++
    console.log('  ✗ ' + name)
    console.log('      期望: ' + JSON.stringify(expected))
    console.log('      实际: ' + JSON.stringify(actual))
  }
}

function flushAsync() {
  return new Promise(function (resolve) {
    queue.flush(resolve)
  })
}

// ---------- 用例 ----------
async function main() {
  console.log('\n=== 断线重传队列测试 ===\n')

  console.log('场景 1：服务器关闭时提交两单')
  serverUp = false
  queue.addPending({ id: 'a1', name: '甲', phone: '13800000001', qty: 1 })
  queue.addPending({ id: 'a2', name: '乙', phone: '13800000002', qty: 2 })
  check('队列里有 2 条', queue.readPending().length, 2)
  let r = await flushAsync()
  check('补发 0 条', r.sent, 0)
  check('剩余 2 条', r.left, 2)

  console.log('\n场景 2：服务器恢复后自动补发')
  serverUp = true
  r = await flushAsync()
  check('补发 2 条', r.sent, 2)
  check('队列清空', r.left, 0)
  check('队列确实是空的', queue.readPending().length, 0)

  console.log('\n场景 3：部分成功（第 2 条失败就停）')
  serverUp = true
  requestCount = 0
  let callCount = 0
  const originRequest = global.wx.request
  global.wx.request = function (options) {
    callCount++
    setTimeout(function () {
      if (callCount === 1) options.success({ statusCode: 200, data: { ok: true } })
      else options.fail({ errMsg: 'boom' })
    }, 1)
  }
  queue.addPending({ id: 'b1', name: '丙', phone: '13800000003', qty: 1 })
  queue.addPending({ id: 'b2', name: '丁', phone: '13800000004', qty: 1 })
  queue.addPending({ id: 'b3', name: '戊', phone: '13800000005', qty: 1 })
  r = await flushAsync()
  check('只发出 1 条', r.sent, 1)
  check('还剩 2 条', r.left, 2)
  check('失败即停止，未继续发第 3 条', callCount, 2)
  global.wx.request = originRequest

  console.log('\n场景 4：旧数据自动迁移')
  storage = { orange_intents: [{ id: 'legacy1', name: '旧', phone: '13800000009', qty: 1 }] }
  check('迁移后读到 1 条', queue.readPending().length, 1)
  check('旧键已删除', storage.orange_intents, undefined)

  console.log('\n----------------------------------------')
  console.log('通过 ' + passed + ' 项，失败 ' + failed + ' 项')
  console.log('----------------------------------------\n')
  process.exit(failed === 0 ? 0 : 1)
}

main()
