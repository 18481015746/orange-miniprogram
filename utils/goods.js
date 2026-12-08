// 山里红果园 —— 数据层
// 价格区间：1.5–3 元/斤（按品种与规格不同）

const SHOP = {
  name: '山里红果园',
  owner: '关关',
  slogan: '产地直发 · 当日采摘 · 坏果包赔',
  desc: '自有果园，主产沃柑、砂糖橘、耙耙柑。支持整箱发货与一件代发，可开产地证明。',
  priceNote: '1.5–3 元/斤，按品种与规格不同',
  phone: '18481015746',
  wechat: 'gv18481015746',
  address: '广西南宁市武鸣区双桥镇',
  features: [
    { icon: '园', title: '产地直发', text: '果园现摘现发，不经过中间商' },
    { icon: '鲜', title: '当日采摘', text: '下单后 24 小时内采摘打包' },
    { icon: '赔', title: '坏果包赔', text: '签收 48 小时内，坏果按个赔付' }
  ]
}

const GOODS = [
  {
    id: 'wogan',
    name: '武鸣沃柑',
    alias: '晚熟杂交柑',
    origin: '广西南宁 · 武鸣',
    season: '12 月 — 次年 2 月',
    price: '2.2',
    unit: '斤',
    spec: '单果 65–75mm，5 斤 / 10 斤装',
    tag: '主推',
    image: '/images/wogan.jpg',
    desc: '皮薄易剥，果肉细嫩化渣，糖度普遍在 13–15 度。挂树期长，越到后期越甜。',
    highlights: [
      '糖度高、酸度低，适合直接鲜食',
      '果皮薄，剥皮不脏手',
      '耐储运，常温可放 7–10 天'
    ],
    storage: '阴凉通风处存放，避免暴晒。冷藏可延长至 20 天左右。'
  },
  {
    id: 'shatangju',
    name: '四会砂糖橘',
    alias: '十月橘',
    origin: '广东肇庆 · 四会',
    season: '11 月 — 次年 1 月',
    price: '1.8',
    unit: '斤',
    spec: '单果 35–45mm，5 斤 / 10 斤装',
    tag: '经典',
    image: '/images/shatangju.jpg',
    desc: '个头小、皮极薄、甜度高，是最有"橘子味"的品种。剥开有一股清冽的香气。',
    highlights: [
      '甜度高，几乎无酸',
      '果皮薄，剥时容易沾手',
      '不耐存放，建议 5 天内吃完'
    ],
    storage: '常温 3–5 天，冷藏不超过 10 天。'
  },
  {
    id: 'papagan',
    name: '春见耙耙柑',
    alias: '春见',
    origin: '四川眉山 · 丹棱',
    season: '1 月 — 3 月',
    price: '2.8',
    unit: '斤',
    spec: '单果 70–85mm，5 斤 / 8 斤装',
    tag: '高端',
    image: '/images/papagan.jpg',
    desc: '果皮松软好剥，果肉饱满多汁，囊瓣易分离，入口几乎不用嚼。',
    highlights: [
      '汁水足，适合老人小孩',
      '皮松易剥，不脏手',
      '果肉细腻，化渣性好'
    ],
    storage: '常温 5–7 天，冷藏可放 15 天。'
  },
  {
    id: 'aiyuan',
    name: '爱媛 38 号果冻橙',
    alias: '果冻橙',
    origin: '四川眉山 · 仁寿',
    season: '11 月 — 次年 1 月',
    price: '3.0',
    unit: '斤',
    spec: '单果 70–80mm，5 斤装',
    tag: '特色',
    image: '/images/aiyuan.jpg',
    desc: '果肉细嫩如果冻，可以用吸管吸，也可以像橙子一样切着吃。',
    highlights: [
      '果肉呈果冻状，入口即化',
      '汁水极多，可插吸管饮用',
      '皮薄，运输中需防挤压'
    ],
    storage: '冷藏保存，建议 10 天内食用。'
  },
  {
    id: 'nanfeng',
    name: '南丰蜜橘',
    alias: '贡橘',
    origin: '江西抚州 · 南丰',
    season: '10 月 — 12 月',
    price: '1.5',
    unit: '斤',
    spec: '单果 40–50mm，5 斤 / 10 斤装',
    tag: '历史名种',
    image: '/images/nanfeng.jpg',
    desc: '栽培历史逾千年，果小皮薄，甜中带一点清酸，风味层次比纯甜品种更丰富。',
    highlights: [
      '甜中带酸，风味有层次',
      '果小易食，适合待客',
      '产量有限，上市期短'
    ],
    storage: '常温 5 天，冷藏 10 天左右。'
  }
]

// 列表缩略图用的首字（WXML 里不要直接对字符串取下标，兼容性差）
GOODS.forEach(g => { g.initial = g.name.charAt(0) })

module.exports = { SHOP, GOODS }
