// 用户身份：优先微信 openid，退回到设备 key
// 说明：
//   服务端没配置 WX_APPID / WX_SECRET 时，/api/login 会返回 mode='device'，
//   此时仍然用设备 key —— 功能和以前完全一样，只是换设备不同步。

const { API_BASE } = require('./config')
const device = require('./device')

const KEY_OPENID = 'orange_openid'

// 当前用户标识（所有需要"我的数据"的接口都用它）
function getUserKey() {
  try {
    const openid = wx.getStorageSync(KEY_OPENID)
    if (openid) return openid
  } catch (e) {
    // 忽略
  }
  return device.getKey()
}

// 用 wx.login 的 code 换 openid，成功则记住
function login(cb) {
  if (typeof wx.login !== 'function') {
    if (cb) cb(null)
    return
  }
  wx.login({
    success(res) {
      if (!res || !res.code) {
        if (cb) cb(null)
        return
      }
      wx.request({
        url: API_BASE + '/api/login',
        method: 'POST',
        header: { 'content-type': 'application/json' },
        data: { code: res.code },
        success(r) {
          const d = (r && r.data) || {}
          if (d.ok && d.mode === 'wx' && d.openid) {
            try {
              wx.setStorageSync(KEY_OPENID, d.openid)
            } catch (e) {
              // 忽略
            }
            if (cb) cb(d.openid)
          } else {
            if (cb) cb(null)
          }
        },
        fail() {
          if (cb) cb(null)
        }
      })
    },
    fail() {
      if (cb) cb(null)
    }
  })
}

function clearLogin() {
  try {
    wx.removeStorageSync(KEY_OPENID)
  } catch (e) {
    // 忽略
  }
}

module.exports = { login, getUserKey, clearLogin }
