// 待上传队列：断网时把订单存这里，联网后自动补发
const { API_BASE } = require('./config')

const PENDING_KEY = 'orange_pending'
const LEGACY_KEY = 'orange_intents' // 旧版本用的键，自动迁移过来


function readPending() {
  let list = wx.getStorageSync(PENDING_KEY)
  if (!Array.isArray(list)) list = []

  // 迁移：把老数据并进来，迁移完删掉旧键
  const legacy = wx.getStorageSync(LEGACY_KEY)
  if (Array.isArray(legacy) && legacy.length) {
    list = list.concat(legacy)
    wx.removeStorageSync(LEGACY_KEY)
    wx.setStorageSync(PENDING_KEY, list)
  }
  return list
}


function writePending(list) {
  wx.setStorageSync(PENDING_KEY, list)
}


function addPending(record) {
  const list = readPending()
  list.push(record)
  writePending(list)
  return list.length
}


function removePending(id) {
  const list = readPending().filter(function (r) { return r.id !== id })
  writePending(list)
  return list.length
}


function postOne(record, callback) {
  wx.request({
    url: API_BASE + '/api/intents',
    method: 'POST',
    header: { 'content-type': 'application/json' },
    data: record,
    success: function (res) {
      callback(res.statusCode === 200 && res.data && res.data.ok)
    },
    fail: function () {
      callback(false)
    }
  })
}


/**
 * 尝试把队列里的记录逐条补发。
 * 一条失败就停（多半是服务器还没起来，继续试没意义）。
 * 返回 { sent: 发出几条, left: 还剩几条 }
 */
function flush(done) {
  const list = readPending()
  if (!list.length) {
    if (done) done({ sent: 0, left: 0 })
    return
  }

  let i = 0
  let sent = 0

  function next() {
    if (i >= list.length) {
      if (done) done({ sent: sent, left: readPending().length })
      return
    }
    const rec = list[i]
    i++
    postOne(rec, function (ok) {
      if (ok) {
        removePending(rec.id)
        sent++
        next()
      } else {
        if (done) done({ sent: sent, left: readPending().length })
      }
    })
  }

  next()
}


module.exports = { readPending, addPending, removePending, flush }
