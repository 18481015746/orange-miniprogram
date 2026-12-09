const device = require('../../utils/device')
const auth = require('../../utils/auth')
const { API_BASE } = require('../../utils/config')

Page({
  data: {
    items: [],
    showForm: false,
    editing: null,
    from: '',
    form: { name: '', phone: '', region: [], detail: '', isDefault: false },
    error: '',
    loading: true,
    submitting: false
  },

  onLoad(options) {
    this.setData({ from: options && options.from === 'order' ? 'order' : '' })
    this.loadList()
  },

  onShow() {
    this.loadList()
  },

  loadList() {
    this.setData({ loading: true, error: '' })
    wx.request({
      url: API_BASE + '/api/addresses?key=' + encodeURIComponent(auth.getUserKey()),
      method: 'GET',
      success: (res) => {
        if (res.statusCode === 200 && res.data && res.data.ok) {
          this.setData({ items: res.data.items || [], loading: false })
        } else {
          this.setData({ loading: false, error: (res.data && res.data.error) || '地址加载失败，请重试' })
        }
      },
      fail: () => {
        this.setData({ loading: false, error: '无法连接服务器，请稍后重试' })
      }
    })
  },

  retry() {
    this.loadList()
  },

  addAddress() {
    this.setData({
      showForm: true,
      editing: null,
      error: '',
      form: { name: '', phone: '', region: [], detail: '', isDefault: false }
    })
  },

  editAddress(e) {
    const addr = this.data.items[Number(e.currentTarget.dataset.index)]
    if (!addr) return
    this.setData({
      showForm: true,
      editing: addr,
      error: '',
      form: {
        name: addr.name || '',
        phone: addr.phone || '',
        region: this.toRegion(addr.region),
        detail: addr.detail || '',
        isDefault: !!addr.isDefault
      }
    })
  },

  toRegion(region) {
    if (Array.isArray(region)) return region
    return region ? String(region).split(' ').filter(Boolean) : []
  },

  cancelForm() {
    this.setData({ showForm: false, editing: null, error: '' })
  },

  onInput(e) {
    const field = e.currentTarget.dataset.field
    this.setData({ ['form.' + field]: e.detail.value, error: '' })
  },

  onRegionChange(e) {
    this.setData({ 'form.region': e.detail.value, error: '' })
  },

  onDefaultChange(e) {
    this.setData({ 'form.isDefault': !!e.detail.value, error: '' })
  },

  validate() {
    const form = this.data.form
    if (!form.name.trim()) return '请填写收货人姓名'
    if (!/^1\d{10}$/.test(form.phone.trim())) return '请输入正确的 11 位手机号'
    if (!form.region || form.region.length !== 3) return '请选择所在地区'
    if (!form.detail || form.detail.trim().length < 3) return '请填写至少 3 个字的详细地址'
    return ''
  },

  saveAddress() {
    if (this.data.submitting) return
    const message = this.validate()
    if (message) {
      this.setData({ error: message })
      return
    }

    const form = this.data.form
    const data = {
      key: auth.getUserKey(),
      name: form.name.trim(),
      phone: form.phone.trim(),
      region: form.region.join(' '),
      detail: form.detail.trim(),
      isDefault: !!form.isDefault
    }
    if (this.data.editing && this.data.editing.id) data.id = this.data.editing.id

    this.setData({ submitting: true, error: '' })
    wx.request({
      url: API_BASE + '/api/addresses',
      method: 'POST',
      header: { 'content-type': 'application/json' },
      data,
      success: (res) => {
        if (res.statusCode === 200 && res.data && res.data.ok) {
          this.setData({ submitting: false, showForm: false, editing: null })
          wx.showToast({ title: '保存成功', icon: 'success' })
          this.loadList()
        } else {
          this.setData({ submitting: false, error: (res.data && res.data.error) || '保存失败，请重试' })
        }
      },
      fail: () => {
        this.setData({ submitting: false, error: '无法连接服务器，请稍后重试' })
      }
    })
  },

  deleteAddress(e) {
    const addr = this.data.items[Number(e.currentTarget.dataset.index)]
    if (!addr) return
    wx.showModal({
      title: '删除地址',
      content: '确定要删除这个收货地址吗？',
      success: (result) => {
        if (!result.confirm) return
        wx.request({
          url: API_BASE + '/api/addresses/delete',
          method: 'POST',
          header: { 'content-type': 'application/json' },
          data: { key: auth.getUserKey(), id: addr.id },
          success: (res) => {
            if (res.statusCode === 200 && res.data && res.data.ok) {
              this.loadList()
            } else {
              wx.showToast({ title: (res.data && res.data.error) || '删除失败', icon: 'none' })
            }
          },
          fail: () => wx.showToast({ title: '无法连接服务器', icon: 'none' })
        })
      }
    })
  },

  maskPhone(phone) {
    const value = String(phone || '')
    return value.length === 11 ? value.slice(0, 3) + '****' + value.slice(-4) : value
  },

  selectAddress(e) {
    if (this.data.from !== 'order') return
    const addr = this.data.items[Number(e.currentTarget.dataset.index)]
    if (!addr) return
    const pages = getCurrentPages()
    const prev = pages[pages.length - 2]
    if (prev && prev.setData) {
      prev.setData({
        'form.name': addr.name,
        'form.phone': addr.phone,
        'form.region': this.toRegion(addr.region),
        'form.detail': addr.detail
      })
    }
    wx.navigateBack()
  }
})
