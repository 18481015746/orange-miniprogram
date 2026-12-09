// 购物车：本地存储 + 加减删
// 存储结构：[{ id, name, price, unit, image, qty }]

const KEY = 'orange_cart'

function getItems() {
  try {
    const v = wx.getStorageSync(KEY)
    return Array.isArray(v) ? v : []
  } catch (e) {
    return []
  }
}

function save(items) {
  try {
    wx.setStorageSync(KEY, items)
  } catch (e) {
    // 存储满了也不能崩，静默失败
  }
}

// 加入购物车：已有就 +1，没有就新增 1 件
function add(goods) {
  if (!goods || !goods.id) return getItems()
  const items = getItems()
  const found = items.filter(i => i.id === goods.id)[0]
  if (found) {
    found.qty = (Number(found.qty) || 0) + 1
  } else {
    items.push({
      id: goods.id,
      name: goods.name || '',
      price: String(goods.price || '0'),
      unit: goods.unit || '斤',
      image: goods.image || '',
      qty: 1
    })
  }
  save(items)
  return items
}

function inc(id) {
  const items = getItems()
  const found = items.filter(i => i.id === id)[0]
  if (found) {
    found.qty = (Number(found.qty) || 0) + 1
    save(items)
  }
  return items
}

// 减到 0 就自动移除
function dec(id) {
  let items = getItems()
  const found = items.filter(i => i.id === id)[0]
  if (found) {
    found.qty = (Number(found.qty) || 0) - 1
    if (found.qty <= 0) {
      items = items.filter(i => i.id !== id)
    }
    save(items)
  }
  return items
}

function remove(id) {
  const items = getItems().filter(i => i.id !== id)
  save(items)
  return items
}

function clear() {
  save([])
  return []
}

function count() {
  return getItems().reduce((a, i) => a + (Number(i.qty) || 0), 0)
}

function total() {
  const sum = getItems().reduce(
    (a, i) => a + (Number(i.price) || 0) * (Number(i.qty) || 0), 0)
  return Math.round(sum * 100) / 100
}

// 更新 tabBar 上的购物车角标（购物车是第 2 个 tab，index 为 1）
function syncBadge() {
  const n = count()
  try {
    if (n > 0) {
      wx.setTabBarBadge({ index: 1, text: String(n) })
    } else {
      wx.removeTabBarBadge({ index: 1 })
    }
  } catch (e) {
    // 非 tabBar 页面调用会失败，忽略
  }
}

module.exports = {
  getItems,
  add,
  inc,
  dec,
  remove,
  clear,
  count,
  total,
  syncBadge
}
