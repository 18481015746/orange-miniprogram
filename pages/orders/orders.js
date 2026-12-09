const { API_BASE } = require('../../utils/config')
const device = require('../../utils/device')
const auth = require('../../utils/auth')

const STATUS_COLOR = {
  submitted: '#8A97A6',
  confirmed: '#2F6FB3',
  shipped: '#C2762C',
  arrived: '#E8762C',
  completed: '#3FA776',
  cancelled: '#B3423A'
}

const CLOSED = ['completed', 'cancelled']

const FILTERS = ['all', 'toShip', 'toReceive', 'toReview', 'afterSale']

function matchFilter(order, filter) {
  const st = order.status
  if (filter === 'toShip') return st === 'submitted' || st === 'confirmed'
  if (filter === 'toReceive') return st === 'shipped' || st === 'arrived'
  if (filter === 'toReview') return st === 'completed' && !order.reviewed
  if (filter === 'afterSale') return st === 'cancelled'
  return true
}

Page({
  data: {
    orders: [],
    shown: [],
    filter: 'all',
    counts: { all: 0, toShip: 0, toReceive: 0, toReview: 0, afterSale: 0 },
    loading: true,
    error: '',
    showFind: false,
    findPhone: '',
    findName: ''
  },

  onLoad(options) {
    const f = (options && options.filter) || 'all'
    if (FILTERS.indexOf(f) >= 0) {
      this.setData({ filter: f })
    }
  },

  onShow() {
    this.load()
  },

  onPullDownRefresh() {
    this.load(() => wx.stopPullDownRefresh())
  },

  load(done) {
    wx.request({
      url: API_BASE + '/api/my-orders?key=' + auth.getUserKey(),
      success: (res) => {
        if (res.statusCode === 200 && res.data && res.data.ok) {
          const list = res.data.items.map(function (it) {
            return Object.assign({}, it, { color: STATUS_COLOR[it.status] || '#8A97A6' })
          })
          this.setData({ orders: list, loading: false, error: '' }, () => this.applyTab())
        } else {
          this.setData({ loading: false, error: (res.data && res.data.error) || '加载失败' })
        }
      },
      fail: () => {
        this.setData({ loading: false, error: '没连上服务器' })
      },
      complete: () => { if (done) done() }
    })
  },

  // 按状态筛选，并统计每个分类的数量
  applyTab() {
    const all = this.data.orders || []
    const counts = { all: all.length }
    FILTERS.slice(1).forEach(function (f) {
      counts[f] = all.filter(function (o) { return matchFilter(o, f) }).length
    })
    const shown = all.filter(function (o) {
      return matchFilter(o, this.data.filter)
    }.bind(this))
    this.setData({ counts: counts, shown: shown })
  },

  onTab(e) {
    this.setData({ filter: e.currentTarget.dataset.tab }, () => this.applyTab())
  },

  goTrack(e) {
    wx.navigateTo({ url: '/pages/track/track?id=' + e.currentTarget.dataset.id })
  },

  goShopping() {
    wx.navigateBack({
      fail: () => wx.reLaunch({ url: '/pages/index/index' })
    })
  },

  toggleFind() {
    this.setData({ showFind: !this.data.showFind })
  },

  onFindInput(e) {
    const field = e.currentTarget.dataset.field
    this.setData({ [field]: e.detail.value })
  },

  // 换设备找回订单：手机号 + 下单时的称呼
  doFind() {
    const phone = (this.data.findPhone || '').trim()
    const name = (this.data.findName || '').trim()

    if (!/^1\d{10}$/.test(phone)) {
      wx.showToast({ title: '请填 11 位手机号', icon: 'none' })
      return
    }
    if (!name) {
      wx.showToast({ title: '请填下单时的称呼', icon: 'none' })
      return
    }

    wx.showLoading({ title: '查询中', mask: true })
    wx.request({
      url: API_BASE + '/api/orders/by-phone',
      method: 'POST',
      header: { 'content-type': 'application/json' },
      data: { phone, name },
      success: (res) => {
        wx.hideLoading()
        if (res.statusCode === 200 && res.data && res.data.ok) {
          const list = res.data.items.map(function (it) {
            return Object.assign({}, it, { color: STATUS_COLOR[it.status] || '#8A97A6' })
          })
          if (!list.length) {
            wx.showToast({ title: '没找到匹配的订单', icon: 'none' })
            return
          }
          this.setData({ orders: list, error: '', showFind: false }, () => this.applyTab())
          wx.showToast({ title: '找到 ' + list.length + ' 条', icon: 'none' })
        } else {
          wx.showToast({ title: (res.data && res.data.error) || '查询失败', icon: 'none' })
        }
      },
      fail: () => {
        wx.hideLoading()
        wx.showToast({ title: '网络错误', icon: 'none' })
      }
    })
  }
})
