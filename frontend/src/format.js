// 统一的数字、大小、日期格式（Intl，跟随界面语言 zh-CN）。
const LOCALE = 'zh-CN'
const num1 = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 1 })
const int = new Intl.NumberFormat(LOCALE)
const full = new Intl.DateTimeFormat(LOCALE, { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
const short = new Intl.DateTimeFormat(LOCALE, { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })

export const count = (n) => int.format(n ?? 0)
// 文件大小：数字和单位之间用不换行空格，避免「7.3 / MB」被拆到两行
export function size(n) {
  if (!n) return '0 KB'
  return n > 1048576 ? `${num1.format(n / 1048576)} MB` : `${int.format(Math.ceil(n / 1024))} KB`
}
export const dateTime = (t) => full.format(new Date(t * 1000))
export const dateShort = (t) => short.format(new Date(t * 1000))
export const isoTime = (t) => new Date(t * 1000).toISOString()
// 大模型费用（美元）：小额保留到 3–4 位小数
export const usd = (n, digits = 3) => new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: digits, maximumFractionDigits: digits }).format(n ?? 0)
