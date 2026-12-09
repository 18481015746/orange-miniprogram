const { SHOP, GOODS } = require('../../utils/goods')
const { API_BASE } = require('../../utils/config')
const prices = require('../../utils/prices')
const cart = require('../../utils/cart')

Page({
  data: {
    goods: null,
    shop: SHOP,
    reviews: [],
    reviewAvg: 0,
    reviewCount: 0
  },

  onLoad(options) {
    const goods = GOODS.filter(g => g.id === options.id)[0]
    if (!goods) {
      wx.showToast({ title: '没有找到这个品种', icon: 'none' })
      return
    }
    wx.setNavigationBarTitle({ title: goods.name })

    // 先用缓存价格显示，再拉服务端最新
    this.setData({ goods: prices.withCachedPrices([goods])[0] })
    prices.refresh([goods], (err, list) => {
      if (!err) this.setData({ goods: list[0] })
    })

    this.loadReviews(goods.id)
  },

  // 拉这个品种的评价
  loadReviews(goodsId) {
    wx.request({
      url: API_BASE + '/api/reviews?goodsId=' + encodeURIComponent(goodsId),
      success: (res) => {
        if (res.statusCode !== 200 || !res.data || !res.data.ok) return
        const items = (res.data.items || []).map(it => Object.assign({}, it, {
          stars: '★'.repeat(it.rating) + '☆'.repeat(5 - it.rating)
        }))
        this.setData({
          reviews: items,
          reviewAvg: res.data.avg || 0,
          reviewCount: res.data.count || 0
        })
      }
    })
  },

  goOrder() {
    const goods = this.data.goods
    wx.navigateTo({
      url: '/pages/order/order?goodsId=' + goods.id + '&goodsName=' + encodeURIComponent(goods.name)
    })
  },

  addToCart() {
    const goods = this.data.goods
    if (!goods) return
    cart.add(goods)
    cart.syncBadge()
    wx.showToast({ title: '已加入购物车', icon: 'success', duration: 700 })
  },

  callPhone() {
    wx.makePhoneCall({ phoneNumber: SHOP.phone })
  },

  onShareAppMessage() {
    const g = this.data.goods
    return {
      title: g ? g.name + ' · ' + g.origin : SHOP.name,
      path: '/pages/detail/detail?id=' + (g ? g.id : '')
    }
  }
})
