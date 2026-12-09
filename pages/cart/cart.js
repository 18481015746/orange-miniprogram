const cart = require('../../utils/cart')

Page({
  data: {
    items: [],
    total: '0.00',
    count: 0,
    empty: true,
    checking: false
  },

  onShow() {
    this.refresh()
  },

  onPullDownRefresh() {
    this.refresh()
    wx.stopPullDownRefresh()
  },

  refresh() {
    const items = cart.getItems()
    this.setData({
      items: items,
      total: cart.total().toFixed(2),
      count: cart.count(),
      empty: items.length === 0
    })
    cart.syncBadge()
  },

  onInc(e) {
    cart.inc(e.currentTarget.dataset.id)
    this.refresh()
  },

  onDec(e) {
    cart.dec(e.currentTarget.dataset.id)
    this.refresh()
  },

  onRemove(e) {
    const id = e.currentTarget.dataset.id
    const name = e.currentTarget.dataset.name || '这个商品'
    wx.showModal({
      title: '移除商品',
      content: '把「' + name + '」从购物车移除？',
      confirmText: '移除',
      success: (r) => {
        if (!r.confirm) return
        cart.remove(id)
        this.refresh()
      }
    })
  },

  onClear() {
    if (this.data.empty) return
    wx.showModal({
      title: '清空购物车',
      content: '确定清空所有商品吗？',
      confirmText: '清空',
      success: (r) => {
        if (!r.confirm) return
        cart.clear()
        this.refresh()
      }
    })
  },

  goShopping() {
    wx.switchTab({ url: '/pages/index/index' })
  },

  goDetail(e) {
    wx.navigateTo({
      url: '/pages/detail/detail?id=' + e.currentTarget.dataset.id
    })
  },

  goCheckout() {
    if (this.data.empty) {
      wx.showToast({ title: '购物车是空的', icon: 'none' })
      return
    }
    if (this.data.checking) return
    this.setData({ checking: true })
    wx.navigateTo({
      url: '/pages/order/order?from=cart',
      complete: () => this.setData({ checking: false })
    })
  }
})
