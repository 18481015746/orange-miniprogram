// 设备标识：第一次打开小程序时生成，存在本地，用来认领"我的订单"
const KEY = 'orange_device_key'

function getKey() {
  let k = wx.getStorageSync(KEY)
  if (!k) {
    k = 'd' + Date.now().toString(36) + Math.random().toString(36).slice(2, 10)
    wx.setStorageSync(KEY, k)
  }
  return k
}

module.exports = { getKey }
