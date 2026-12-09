// 商品与店铺数据：从服务端拉，失败用本地兜底
// 这样商家在后台改商品，小程序不用发版就能看到

const { API_BASE } = require('./config')
const { SHOP, GOODS } = require('./goods')

const KEY_GOODS = 'orange_goods_cache'
const KEY_SHOP = 'orange_shop_cache'

function readCache(key) {
  try {
    const v = wx.getStorageSync(key)
    return v || null
  } catch (e) {
    return null
  }
}

function writeCache(key, value) {
  try {
    wx.setStorageSync(key, value)
  } catch (e) {
    // 忽略
  }
}

// 当前商品列表：优先缓存，没有再退回代码里的默认值
function getGoods() {
  const cached = readCache(KEY_GOODS)
  if (Array.isArray(cached) && cached.length) return cached
  return GOODS
}

// 当前店铺信息：和代码里的默认值合并，缺字段也能用
function getShop() {
  const cached = readCache(KEY_SHOP)
  return Object.assign({}, SHOP, cached || {})
}

// 找单个商品
function findGoods(id) {
  return getGoods().filter(g => g.id === id)[0] || null
}

// 拉最新数据。cb({goods, shop})，失败时对应字段为 undefined
function refresh(cb) {
  let pending = 2
  const out = {}

  function finish() {
    pending -= 1
    if (pending > 0) return
    if (cb) cb(out)
  }

  wx.request({
    url: API_BASE + '/api/goods',
    success(r) {
      if (r.statusCode === 200 && r.data && r.data.ok &&
          Array.isArray(r.data.items) && r.data.items.length) {
        writeCache(KEY_GOODS, r.data.items)
        out.goods = r.data.items
      }
      finish()
    },
    fail: finish
  })

  wx.request({
    url: API_BASE + '/api/shop',
    success(r) {
      if (r.statusCode === 200 && r.data && r.data.ok && r.data.shop) {
        writeCache(KEY_SHOP, r.data.shop)
        out.shop = Object.assign({}, SHOP, r.data.shop)
      }
      finish()
    },
    fail: finish
  })
}

module.exports = { getGoods, getShop, findGoods, refresh }
