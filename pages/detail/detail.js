const { SHOP, GOODS } = require('../../utils/goods')
const prices = require('../../utils/prices')

Page({
  data: {
    goods: null,
    shop: SHOP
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
  },

  goOrder() {
    const goods = this.data.goods
    wx.navigateTo({
      url: '/pages/order/order?goodsId=' + goods.id + '&goodsName=' + encodeURIComponent(goods.name)
    })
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
