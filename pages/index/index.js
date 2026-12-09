const { SHOP, GOODS } = require('../../utils/goods')
const { API_BASE } = require('../../utils/config')
const catalog = require('../../utils/catalog')
const cart = require('../../utils/cart')

Page({
  data: {
    shop: catalog.getShop(),
    goods: catalog.getGoods(),
    qtyMap: {},
    cartItems: [],
    cartCount: 0,
    cartTotal: '0.00',
    showSheet: false
  },

  onLoad() {
    this.refreshCart()
    this.refreshCatalog()
  },

  onShow() {
    this.refreshCart()
    this.refreshCatalog()
  },

  // 商品和店铺信息都从服务端拉，商家改了后台不用发版
  refreshCatalog() {
    catalog.refresh((r) => {
      const patch = {}
      if (r.goods) patch.goods = r.goods
      if (r.shop) patch.shop = r.shop
      if (Object.keys(patch).length) {
        this.setData(patch, () => this.refreshReviews())
      } else {
        this.refreshReviews()
      }
    })
  },

  // 拉每个品种的平均星级，显示在商品旁边
  refreshReviews() {
    wx.request({
      url: API_BASE + '/api/reviews/summary',
      success: (res) => {
        if (res.statusCode !== 200 || !res.data || !res.data.ok) return
        const summary = res.data.summary || {}
        const goods = this.data.goods.map(g => Object.assign({}, g, {
          avgRating: summary[g.id] ? summary[g.id].avg : 0,
          reviewCount: summary[g.id] ? summary[g.id].count : 0
        }))
        this.setData({ goods })
      }
    })
  },

  refreshCart() {
    const items = cart.getItems()
    const qtyMap = {}
    items.forEach(item => {
      qtyMap[item.id] = Number(item.qty) || 0
    })
    this.setData({
      qtyMap,
      cartItems: items,
      cartCount: cart.count(),
      cartTotal: cart.total().toFixed(2)
    })
    cart.syncBadge()
  },

  findGoods(id) {
    return catalog.findGoods(id) || GOODS.filter(item => item.id === id)[0]
  },

  onAdd(e) {
    const id = e.currentTarget.dataset.id
    const goods = this.findGoods(id) || this.data.cartItems.filter(item => item.id === id)[0]
    if (!goods) return
    cart.add(goods)
    this.refreshCart()
  },

  onDec(e) {
    cart.dec(e.currentTarget.dataset.id)
    this.refreshCart()
  },

  addToCart(e) {
    this.onAdd(e)
  },

  openSheet() {
    this.setData({ showSheet: true })
  },

  closeSheet() {
    this.setData({ showSheet: false })
  },

  noop() {},

  clearCart() {
    cart.clear()
    this.refreshCart()
  },

  goCartOrder() {
    wx.navigateTo({ url: '/pages/order/order?from=cart' })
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
    wx.switchTab({ url: '/pages/profile/profile' })
  },

  showSearchTip() {
    wx.showToast({ title: '搜索功能即将开放', icon: 'none' })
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
