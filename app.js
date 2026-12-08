const { flush, readPending } = require('./utils/queue')

App({
  globalData: {
    version: '0.2.0',
    shopName: '山里红果园'
  },

  onLaunch() {
    console.log('山里红果园 启动')

    // 启动时尝试补发上次没上传成功的订单
    setTimeout(() => {
      if (!readPending().length) return
      flush((r) => {
        if (r.sent > 0) {
          wx.showToast({
            title: '已补发 ' + r.sent + ' 条预订',
            icon: 'none',
            duration: 2500
          })
        }
      })
    }, 800)
  }
})
