const { SHOP, GOODS } = require('../../utils/goods')
const { API_BASE } = require('../../utils/config')
const queue = require('../../utils/queue')
const device = require('../../utils/device')
const auth = require('../../utils/auth')
const catalog = require('../../utils/catalog')
const cart = require('../../utils/cart')

Page({
  data: {
    shop: catalog.getShop(),
    goodsList: catalog.getGoods(),
    goodsIndex: 0,
    cartMode: false,
    cartItems: [],
    cartTotal: '0.00',
    form: {
      name: '',
      phone: '',
      region: [],
      detail: '',
      qty: '',
      date: '',
      note: ''
    },
    submitted: false,
    submitting: false,
    offline: false,
    offlineReason: '',
    pendingCount: 0,
    unitPrice: 0,
    totalPrice: '0.00',
    error: ''
  },

  onLoad(options) {
    // 从购物车进来：结算多件商品
    if (options.from === 'cart') {
      const items = cart.getItems()
      this.setData({
        cartMode: true,
        cartItems: items,
        cartTotal: cart.total().toFixed(2),
        totalPrice: cart.total().toFixed(2)
      })
    }

    if (options.goodsId) {
      const idx = catalog.getGoods().findIndex(g => g.id === options.goodsId)
      if (idx >= 0) {
        this.setData({ goodsIndex: idx })
      }
    }
    this.recompute()

    // 商品和店铺信息以服务端为准
    catalog.refresh((r) => {
      const patch = {}
      if (r.goods) patch.goodsList = r.goods
      if (r.shop) patch.shop = r.shop
      if (Object.keys(patch).length) {
        this.setData(patch, () => this.recompute())
      }
    })
  },

  // 单价 × 数量 = 合计（运费包邮）
  recompute() {
    if (this.data.cartMode) {
      const items = this.data.cartItems || []
      const sum = items.reduce(
        (a, i) => a + (Number(i.price) || 0) * (Number(i.qty) || 0), 0)
      const total = Math.round(sum * 100) / 100
      this.setData({ cartTotal: total.toFixed(2), totalPrice: total.toFixed(2) })
      return
    }
    const goods = this.data.goodsList[this.data.goodsIndex]
    const unit = Number(goods && goods.price) || 0
    const qty = Number(this.data.form.qty) || 0
    this.setData({
      unitPrice: unit,
      totalPrice: (unit * qty).toFixed(2)
    })
  },

  // 购物车里加减，直接改本地购物车再刷新
  onCartInc(e) {
    cart.inc(e.currentTarget.dataset.id)
    this.setData({ cartItems: cart.getItems() }, () => this.recompute())
  },

  onCartDec(e) {
    cart.dec(e.currentTarget.dataset.id)
    const items = cart.getItems()
    this.setData({ cartItems: items }, () => {
      this.recompute()
      if (!items.length) {
        wx.showToast({ title: '购物车空了', icon: 'none' })
      }
    })
  },

  onShow() {
    // 每次回到这个页面，先试着补发积压的订单
    if (!queue.readPending().length) return
    queue.flush((r) => {
      if (r.sent > 0) {
        wx.showToast({ title: '已补发 ' + r.sent + ' 条预订', icon: 'none' })
      }
    })
  },

  onGoodsChange(e) {
    this.setData({ goodsIndex: Number(e.detail.value) }, () => this.recompute())
  },

  onRegionChange(e) {
    this.setData({ 'form.region': e.detail.value, error: '' })
  },

  // 去地址簿挑一个
  chooseAddress() {
    wx.navigateTo({ url: '/pages/address/address?from=order' })
  },

  onDateChange(e) {
    this.setData({ 'form.date': e.detail.value })
  },

  onInput(e) {
    const field = e.currentTarget.dataset.field
    const value = e.detail.value
    this.setData({
      ['form.' + field]: value,
      error: ''
    }, () => {
      if (field === 'qty') this.recompute()
    })
  },

  validate() {
    const f = this.data.form
    if (!f.name.trim()) return '请填写收货人姓名'
    if (!/^1\d{10}$/.test(f.phone.trim())) return '请填写 11 位手机号'
    if (!f.region || f.region.length < 3) return '请选择所在地区'
    if (!f.detail || f.detail.trim().length < 3) return '请填写详细地址（街道、门牌号）'
    if (this.data.cartMode) {
      if (!this.data.cartItems.length) return '购物车是空的'
    } else if (!f.qty || Number(f.qty) <= 0) {
      return '请填写预订数量'
    }
    return ''
  },

  // 购物车模式：一次提交多个品种
  submitCart() {
    const f = this.data.form
    // 发给后端的只带 goodsId + qty，价格由服务端算
    const items = this.data.cartItems.map(i => ({
      goodsId: i.id,
      qty: Number(i.qty)
    }))
    // 页面上展示用（带名称和单价）
    const displayItems = this.data.cartItems.map(i => ({
      goodsId: i.id,
      goodsName: i.name,
      qty: Number(i.qty),
      unit: i.unit,
      price: i.price
    }))
    if (!items.length) {
      this.setData({ submitting: false, error: '购物车是空的' })
      return
    }

    const record = {
      id: 'c' + Date.now(),
      items: displayItems,
      name: f.name.trim(),
      phone: f.phone.trim(),
      date: f.date,
      note: f.note.trim(),
      address: (f.region || []).join(' ') + ' ' + (f.detail || '').trim(),
      totalPrice: Number(this.data.cartTotal),
      clientKey: auth.getUserKey(),
      createdAt: new Date().toISOString()
    }

    wx.showLoading({ title: '提交中', mask: true })
    wx.request({
      url: API_BASE + '/api/intents',
      method: 'POST',
      header: { 'content-type': 'application/json' },
      data: {
        id: record.id,
        items: items,
        name: record.name,
        phone: record.phone,
        date: record.date,
        note: record.note,
        address: record.address,
        clientKey: record.clientKey
      },
      success: (res) => {
        wx.hideLoading()
        this.setData({ submitting: false })
        if (res.statusCode === 200 && res.data && res.data.ok) {
          cart.clear()
          cart.syncBadge()
          this.setData({
            submitted: true,
            offline: false,
            record: Object.assign({ isCart: true }, record),
            cartItems: []
          })
        } else {
          this.setData({
            error: (res.data && res.data.error) || ('服务器返回 ' + res.statusCode)
          })
        }
      },
      fail: () => {
        wx.hideLoading()
        this.setData({ submitting: false, error: '没连上服务器，请稍后重试' })
      }
    })
  },

  submit() {
    // 防连点：提交中直接忽略后续点击
    if (this.data.submitting) return

    const msg = this.validate()
    if (msg) {
      this.setData({ error: msg })
      return
    }

    this.setData({ submitting: true })

    if (this.data.cartMode) {
      this.submitCart()
      return
    }

    const goods = this.data.goodsList[this.data.goodsIndex]
    const record = {
      id: 'o' + Date.now(),
      goodsId: goods.id,
      goodsName: goods.name,
      name: this.data.form.name.trim(),
      phone: this.data.form.phone.trim(),
      qty: Number(this.data.form.qty),
      unit: goods.unit,
      date: this.data.form.date,
      note: this.data.form.note.trim(),
      address: (this.data.form.region || []).join(' ') + ' ' + (this.data.form.detail || '').trim(),
      unitPrice: this.data.unitPrice,
      totalPrice: Number(this.data.totalPrice),
      clientKey: auth.getUserKey(),
      createdAt: new Date().toISOString()
    }

    // 提交到后端；失败则退回到本地缓存，保证不丢单
    wx.showLoading({ title: '提交中', mask: true })

    wx.request({
      url: API_BASE + '/api/intents',
      method: 'POST',
      header: { 'content-type': 'application/json' },
      data: record,
      success: (res) => {
        wx.hideLoading()
        this.setData({ submitting: false })
        if (res.statusCode === 200 && res.data && res.data.ok) {
          this.setData({ submitted: true, offline: false, record, goods })
          queue.flush() // 顺手把积压的补发掉
        } else {
          const reason = (res.data && res.data.error) || ('服务器返回 ' + res.statusCode)
          this.saveLocal(record, goods, reason)
        }
      },
      fail: () => {
        wx.hideLoading()
        this.setData({ submitting: false })
        this.saveLocal(record, goods, '没连上服务器')
      }
    })
  },

  // 兜底：后端不可用时先存进待上传队列，联网后自动补发
  saveLocal(record, goods, reason) {
    const left = queue.addPending(record)
    this.setData({
      submitted: true,
      offline: true,
      offlineReason: reason,
      pendingCount: left,
      record,
      goods
    })
  },

  reset() {
    if (this.data.cartMode) {
      // 购物车结算完，回首页重新逛
      wx.switchTab({ url: '/pages/index/index' })
      return
    }
    this.setData({
      submitted: false,
      submitting: false,
      offline: false,
      offlineReason: '',
      error: '',
      totalPrice: '0.00',
      form: { name: '', phone: '', region: [], detail: '', qty: '', date: '', note: '' }
    })
  },

  callPhone() {
    wx.makePhoneCall({ phoneNumber: SHOP.phone })
  },

  goMyOrders() {
    // orders 已经是 tabBar 页面，只能用 switchTab
    wx.switchTab({ url: '/pages/orders/orders' })
  }
})
