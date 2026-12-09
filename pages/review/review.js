const { API_BASE } = require('../../utils/config')
const device = require('../../utils/device')
const auth = require('../../utils/auth')

Page({
  data: {
    orderId: '',
    goodsId: '',
    goodsName: '',
    rating: 5,
    content: '',
    submitting: false,
    error: ''
  },

  onLoad(options) {
    this.orderId = options.orderId || ''
    this.goodsId = options.goodsId || ''

    this.setData({
      orderId: this.orderId,
      goodsId: this.goodsId,
      goodsName: options.goodsName ? decodeURIComponent(options.goodsName) : ''
    })
  },

  selectRating(event) {
    const rating = Number(event.currentTarget.dataset.rating)
    this.setData({ rating, error: '' })
  },

  onContentInput(event) {
    this.setData({ content: event.detail.value })
  },

  submitReview() {
    if (this.data.submitting) return

    this.setData({ submitting: true, error: '' })

    wx.request({
      url: API_BASE + '/api/review',
      method: 'POST',
      header: { 'content-type': 'application/json' },
      data: {
        orderId: Number(this.orderId),
        key: auth.getUserKey(),
        rating: this.data.rating,
        content: this.data.content.trim()
      },
      success: (res) => {
        if (res.statusCode === 200 && res.data && res.data.ok) {
          wx.showToast({ title: '评价成功', icon: 'success' })
          setTimeout(() => wx.navigateBack(), 800)
        } else {
          this.setData({
            submitting: false,
            error: (res.data && res.data.error) || '评价提交失败，请稍后重试'
          })
        }
      },
      fail: () => {
        this.setData({ submitting: false, error: '网络错误，请检查网络后重试' })
      }
    })
  }
})
