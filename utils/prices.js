// 价格：以服务端为准，本地缓存一份保证首屏能显示
const { API_BASE } = require('./config')

const CACHE_KEY = 'orange_prices'

function cached() {
  return wx.getStorageSync(CACHE_KEY) || {}
}

// 用本地缓存的价格覆盖（首次打开时列表不至于空白）
function withCachedPrices(goods) {
  const c = cached()
  return goods.map(function (g) {
    const p = c[g.id]
    return Object.assign({}, g, { price: p !== undefined ? String(p) : g.price })
  })
}

// 拉服务端最新价格；失败就退回缓存
function refresh(goods, done) {
  wx.request({
    url: API_BASE + '/api/prices',
    success: (res) => {
      if (res.statusCode === 200 && res.data && res.data.ok) {
        const list = res.data.prices || {}
        wx.setStorageSync(CACHE_KEY, list)
        done(null, goods.map(function (g) {
          const p = list[g.id]
          return Object.assign({}, g, { price: p !== undefined ? String(p) : g.price })
        }))
      } else {
        done(new Error('bad'), withCachedPrices(goods))
      }
    },
    fail: () => done(new Error('network'), withCachedPrices(goods))
  })
}

module.exports = { refresh, withCachedPrices }
