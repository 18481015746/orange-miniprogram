const { API_BASE } = require('../../utils/config')
const { SHOP } = require('../../utils/goods')
const device = require('../../utils/device')
const auth = require('../../utils/auth')

// 这两种状态客户可以自己取消
const CANCELABLE = ['submitted', 'confirmed']

Page({
  data: {
    shop: SHOP,
    order: null,
    steps: [],
    loading: true,
    error: '',
    cancelled: false,
    canCancel: false,
    canConfirm: false,
    canReview: false,
    reviewed: false,
    lastRefresh: ''
  },

  onLoad(options) {
    this.id = options.id
    this.version = 0
    this.alive = false
    this.task = null
  },

  onShow() {
    this.alive = true
    this.loadThenWatch()
  },

  onHide() {
    this.stop()
  },

  onUnload() {
    this.stop()
  },

  stop() {
    this.alive = false
    if (this.task) {
      try { this.task.abort() } catch (e) { /* 忽略 */ }
      this.task = null
    }
  },

  // 先拉一次完整数据，然后进入长轮询
  loadThenWatch() {
    wx.request({
      url: API_BASE + '/api/order?id=' + this.id + '&key=' + auth.getUserKey(),
      success: (res) => {
        if (res.statusCode === 200 && res.data && res.data.ok) {
          this.apply(res.data)
          this.watch()
        } else {
          this.setData({
            loading: false,
            error: (res.data && res.data.error) || '加载失败'
          })
        }
      },
      fail: () => this.setData({ loading: false, error: '没连上服务器' })
    })
  },

  // 长轮询：请求挂起在服务器上，订单一变就返回
  watch() {
    if (!this.alive) return
    this.task = wx.request({
      url: API_BASE + '/api/order/watch?id=' + this.id +
           '&key=' + auth.getUserKey() + '&v=' + this.version,
      timeout: 30000,
      success: (res) => {
        this.task = null
        if (!this.alive) return
        if (res.statusCode === 200 && res.data && res.data.ok) {
          this.apply(res.data)
          this.watch()                    // 立刻挂起下一次
        } else {
          setTimeout(() => this.watch(), 3000)
        }
      },
      fail: () => {
        this.task = null
        if (this.alive) setTimeout(() => this.watch(), 3000)
      }
    })
  },

  apply(data) {
    const flow = data.flow
    const order = data.order
    this.version = data.version || 0

    const idx = flow.findIndex(f => f[0] === order.status)
    const steps = flow.map(function (f, i) {
      return {
        key: f[0],
        label: f[1],
        desc: f[2],
        done: idx >= 0 && i < idx,
        active: i === idx,
        pending: idx >= 0 && i > idx
      }
    })

    const now = new Date()
    this.setData({
      order,
      steps,
      loading: false,
      error: '',
      cancelled: order.status === 'cancelled',
      canCancel: CANCELABLE.indexOf(order.status) >= 0,
      canConfirm: order.status === 'arrived',
      canReview: order.status === 'completed' && !order.reviewed,
      reviewed: !!order.reviewed,
      lastRefresh: ('0' + now.getHours()).slice(-2) + ':' + ('0' + now.getMinutes()).slice(-2)
    })
  },

  // 去评价
  goReview() {
    const o = this.data.order
    if (!o) return
    wx.navigateTo({
      url: '/pages/review/review?orderId=' + o.id +
        '&goodsId=' + encodeURIComponent(o.goodsId || '') +
        '&goodsName=' + encodeURIComponent(o.goodsName || '')
    })
  },

  // 客户确认收货：只有「已到达」才能点
  confirmOrder() {
    wx.showModal({
      title: '确认收货',
      content: '确认已经收到货了吗？确认后订单完成。',
      confirmText: '确认收货',
      success: (r) => {
        if (!r.confirm) return
        wx.showLoading({ title: '提交中', mask: true })
        wx.request({
          url: API_BASE + '/api/order/confirm',
          method: 'POST',
          header: { 'content-type': 'application/json' },
          data: { id: Number(this.id), key: auth.getUserKey() },
          success: (res) => {
            wx.hideLoading()
            if (res.statusCode === 200 && res.data && res.data.ok) {
              wx.showToast({ title: '已确认收货', icon: 'success' })
              // 长轮询会把「已完成」推回来
            } else {
              wx.showModal({
                title: '无法确认',
                content: (res.data && res.data.error) || '操作失败',
                showCancel: false
              })
            }
          },
          fail: () => {
            wx.hideLoading()
            wx.showToast({ title: '网络错误', icon: 'none' })
          }
        })
      }
    })
  },

  cancelOrder() {
    wx.showModal({
      title: '取消订单',
      content: '确定要取消这个订单吗？取消后需要重新下单。',
      confirmText: '确定取消',
      confirmColor: '#B3423A',
      success: (r) => {
        if (!r.confirm) return
        wx.showLoading({ title: '处理中', mask: true })
        wx.request({
          url: API_BASE + '/api/order/cancel',
          method: 'POST',
          header: { 'content-type': 'application/json' },
          data: { id: Number(this.id), key: auth.getUserKey() },
          success: (res) => {
            wx.hideLoading()
            if (res.statusCode === 200 && res.data && res.data.ok) {
              wx.showToast({ title: '订单已取消', icon: 'none' })
            } else {
              wx.showModal({
                title: '无法取消',
                content: (res.data && res.data.error) || '操作失败',
                showCancel: false
              })
            }
          },
          fail: () => {
            wx.hideLoading()
            wx.showToast({ title: '网络错误', icon: 'none' })
          }
        })
      }
    })
  },

  refresh() {
    this.stop()
    this.alive = true
    wx.showLoading({ title: '刷新中', mask: true })
    this.loadThenWatch()
    setTimeout(() => wx.hideLoading(), 500)
  },

  copyTracking() {
    const t = this.data.order && this.data.order.tracking
    if (!t) return
    wx.setClipboardData({
      data: t,
      success: () => wx.showToast({ title: '单号已复制', icon: 'none' })
    })
  },

  callPhone() {
    wx.makePhoneCall({ phoneNumber: SHOP.phone })
  }
})
