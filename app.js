const { flush, readPending } = require('./utils/queue')
const auth = require('./utils/auth')

App({
  globalData: {
    version: '0.2.0',
    shopName: '山里红果园',
    loginMode: 'device'
  },

  onLaunch() {
    console.log('山里红果园 启动')

    // 先尝试微信登录（服务端没配 AppSecret 时会自动退回设备 key）
    auth.login((openid) => {
      this.globalData.loginMode = openid ? 'wx' : 'device'
      if (openid) console.log('已通过微信登录')
    })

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
