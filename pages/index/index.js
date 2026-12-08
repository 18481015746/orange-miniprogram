const { SHOP, GOODS } = require('../../utils/goods')
const prices = require('../../utils/prices')

Page({
  data: {
    shop: SHOP,
    goods: prices.withCachedPrices(GOODS)
  },

  onLoad() {
    // 拉服务端最新价格，失败就继续用本地缓存
    prices.refresh(GOODS, (err, list) => {
      if (!err) this.setData({ goods: list })
    })
  },

  onShow() {
    prices.refresh(GOODS, (err, list) => {
      if (!err) this.setData({ goods: list })
    })
  },

  goDetail(e) {
    wx.navigateTo({
      url: '/pages/detail/detail?id=' + e.currentTarget.dataset.id
    })
  },

  goOrder() {
    wx.navigateTo({ url: '/pages/order/order' })
  },

  goOrders() {
    wx.navigateTo({ url: '/pages/orders/orders' })
  },

  callPhone() {
    wx.makePhoneCall({
      phoneNumber: SHOP.phone,
      fail() {
        wx.showToast({ title: '拨号已取消', icon: 'none' })
      }
    })
  },

  copyWechat() {
    wx.setClipboardData({
      data: SHOP.wechat,
      success() {
        wx.showToast({ title: '微信号已复制', icon: 'none' })
      }
    })
  },

  onShareAppMessage() {
    return {
      title: SHOP.name + ' · ' + SHOP.slogan,
      path: '/pages/index/index'
    }
  }
})
