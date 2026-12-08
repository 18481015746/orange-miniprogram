const { SHOP, GOODS } = require('../../utils/goods')
const { API_BASE } = require('../../utils/config')
const queue = require('../../utils/queue')
const device = require('../../utils/device')
const prices = require('../../utils/prices')

Page({
  data: {
    shop: SHOP,
    goodsList: prices.withCachedPrices(GOODS),
    goodsIndex: 0,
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
    if (options.goodsId) {
      const idx = GOODS.findIndex(g => g.id === options.goodsId)
      if (idx >= 0) {
        this.setData({ goodsIndex: idx })
      }
    }
    this.recompute()

    // 价格以服务端为准
    prices.refresh(GOODS, (err, list) => {
      if (!err) this.setData({ goodsList: list }, () => this.recompute())
    })
  },

  // 单价 × 数量 = 合计（运费包邮）
  recompute() {
    const goods = this.data.goodsList[this.data.goodsIndex]
    const unit = Number(goods && goods.price) || 0
    const qty = Number(this.data.form.qty) || 0
    this.setData({
      unitPrice: unit,
      totalPrice: (unit * qty).toFixed(2)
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
    if (!f.qty || Number(f.qty) <= 0) return '请填写预订数量'
    return ''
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
      clientKey: device.getKey(),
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
    wx.navigateTo({ url: '/pages/orders/orders' })
  }
})
