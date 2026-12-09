const { SHOP, GOODS } = require('../../utils/goods')
const { API_BASE } = require('../../utils/config')
const catalog = require('../../utils/catalog')
const cart = require('../../utils/cart')

Page({
  data: {
    goods: null,
    shop: catalog.getShop(),
    reviews: [],
    reviewAvg: 0,
    reviewCount: 0
  },

  onLoad(options) {
    const goods = catalog.findGoods(options.id) || GOODS.filter(g => g.id === options.id)[0]
    if (!goods) {
      wx.showToast({ title: '没有找到这个品种', icon: 'none' })
      return
    }
    wx.setNavigationBarTitle({ title: goods.name })
    this.setData({ goods })

    // 拉最新商品信息（商家可能在后台改过）
    catalog.refresh((r) => {
      if (r.goods) {
        const latest = r.goods.filter(g => g.id === options.id)[0]
        if (latest) this.setData({ goods: latest })
      }
      if (r.shop) this.setData({ shop: r.shop })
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
