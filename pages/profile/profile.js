const device = require('../../utils/device')
const auth = require('../../utils/auth')
const { API_BASE } = require('../../utils/config')
const { SHOP } = require('../../utils/goods')

const EMPTY_COUNTS = {
  unpaid: 0,
  toShip: 0,
  toReceive: 0,
  toReview: 0,
  afterSale: 0
}

function maskPhone(phone) {
  const value = String(phone || '').trim()
  if (!value) return '未登录'
  if (value.length < 7) return value
  return value.slice(0, 3) + '****' + value.slice(-4)
}

Page({
  data: {
    counts: EMPTY_COUNTS,
    phone: '未登录'
  },

  onShow() {
    this.loadOrders()
  },

  loadOrders() {
    wx.request({
      url: API_BASE + '/api/my-orders?key=' + auth.getUserKey(),
      success: (res) => {
        const items = res && res.data && Array.isArray(res.data.items)
          ? res.data.items
          : []
        const counts = Object.assign({}, EMPTY_COUNTS)

        items.forEach((it) => {
          if (it.status === 'submitted' || it.status === 'confirmed') counts.toShip++
          else if (it.status === 'shipped' || it.status === 'arrived') counts.toReceive++
          else if (it.status === 'completed' && !it.reviewed) counts.toReview++
          else if (it.status === 'cancelled') counts.afterSale++
        })

        const latest = items.reduce((current, item) => {
          if (!current) return item
          const currentTime = new Date(current.createdAt || current.updatedAt || 0).getTime()
          const itemTime = new Date(item.createdAt || item.updatedAt || 0).getTime()
          return itemTime > currentTime ? item : current
        }, null)

        this.setData({
          counts,
          phone: maskPhone(latest && latest.phone)
        })
      },
      fail: () => {
        this.setData({ counts: Object.assign({}, EMPTY_COUNTS), phone: '未登录' })
      }
    })
  },

  goOrders(e) {
    const filter = (e && e.currentTarget && e.currentTarget.dataset.filter) || 'all'
    wx.navigateTo({ url: '/pages/orders/orders?filter=' + filter })
  },

  manageAddress() {
    wx.navigateTo({ url: '/pages/address/address' })
  },

  contactShop() {
    wx.makePhoneCall({ phoneNumber: SHOP.phone })
  },

  showAbout() {
    wx.showModal({
      title: '关于山里红果园',
      content: '山里红果园坚持产地直发，为你挑选新鲜、安心的山野果品。',
      showCancel: false
    })
  }
})
