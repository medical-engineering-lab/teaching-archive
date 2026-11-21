/**
 * 一次性修：中文/空格项目路径下 `URL.pathname` 是百分号编码的，
 * `readFileSync(fileUrl.pathname)` / `existsSync(...)` 直接 ENOENT。
 *
 * 只做三处机械替换，不动别的（已修过的文件因 `decodeURIComponent(` 包裹后
 * 文本是 `pathname).replace(`，不会命中 `pathname.replace(`，不会二次包裹）。
 */
const fs = require('node:fs')
const path = require('node:path')

const ROOT = process.argv[2]
const files = []
;(function walk(dir) {
  for (const name of fs.readdirSync(dir)) {
    const full = path.join(dir, name)
    const stat = fs.statSync(full)
    if (stat.isDirectory()) walk(full)
    else if (name.endsWith('.spec.ts')) files.push(full)
  }
})(ROOT)

let changed = 0
for (const file of files) {
  const before = fs.readFileSync(file, 'utf-8')
  let after = before
  // 1) fileUrl.pathname.replace(  ->  decodeURIComponent(fileUrl.pathname).replace(
  after = after.split('fileUrl.pathname.replace(').join('decodeURIComponent(fileUrl.pathname).replace(')
  // 2) new URL(rel, import.meta.url).pathname.replace(
  after = after
    .split('new URL(rel, import.meta.url).pathname.replace(')
    .join('decodeURIComponent(new URL(rel, import.meta.url).pathname).replace(')
  // 3) 直接内联 new URL('./X', import.meta.url).pathname（含 .replace 与裸取 pathname）
  after = after.replace(
    /(?<!decodeURIComponent\()new URL\(('[^']+'), import\.meta\.url\)\.pathname/g,
    'decodeURIComponent(new URL($1, import.meta.url).pathname)',
  )
  if (after !== before) {
    fs.writeFileSync(file, after, 'utf-8')
    changed += 1
  }
}
console.log(`spec 文件总数 ${files.length}，本次修改 ${changed} 个`)
