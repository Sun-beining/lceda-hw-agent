/**
 * test_generator.js —— 生成器的功能测试（无需浏览器）
 *
 * 为什么要有：
 *   前端最容易"看起来能跑"——页面打开了，但点生成什么都没出。
 *   这个测试用最小 DOM 桩把 index.html 里的脚本跑起来，直接断言生成结果。
 *
 * 用法：
 *   node web/test_generator.js            # 跑断言
 *   node web/test_generator.js --dump     # 额外把 555 案例导出到 docs/
 */
const fs = require("fs");
const path = require("path");

const HTML = path.join(__dirname, "index.html");
const src = fs.readFileSync(HTML, "utf8");
const m = src.match(/<script>([\s\S]*)<\/script>/);
if (!m) { console.error("x 找不到 <script> 块"); process.exit(2); }

// ── 最小 DOM 桩 ──
const el = () => ({
  onclick: null, oninput: null, textContent: "", value: "", innerHTML: "",
  style: {}, dataset: {}, classList: { add() {}, remove() {}, toggle() {} },
  addEventListener() {}, appendChild() {}, querySelector: () => el(),
  querySelectorAll: () => [], scrollTop: 0, scrollHeight: 0,
});
global.document = { getElementById: () => el(), querySelectorAll: () => [], createElement: () => el() };
global.navigator = { clipboard: { writeText: async () => {} } };

// eslint-disable-next-line no-eval
eval(m[1]);

const CASES = [
  ["锂电池供电的 555 呼吸灯板，Type-C 充电", ["usbc", "battery", "analog"]],
  ["USB 转 I²C 的温湿度传感器小板，3.3V 供电", ["usbdata", "i2c", "ldo"]],
  ["24V 输入的继电器驱动板，带光耦隔离", ["relay", "buck"]],
  ["随便一块板", ["mcu"]],
];

let bad = 0;
for (const [req, want] of CASES) {
  const model = buildDoc(req);
  const md = toMarkdown(model);
  const gotMods = model.mods.join(",");
  const modOk = want.every(k => model.mods.includes(k));
  const has3 = ["阻抗控制", "信号干扰", "回流路径"].every(k => md.includes(k));
  const secOk = model.sections.length === 5;
  const ok = modOk && has3 && secOk;
  if (!ok) bad++;
  console.log(`  ${ok ? "OK " : "x  "} ${req}`);
  console.log(`       模块 ${gotMods}（期望含 ${want.join(",")}）· 章节 ${model.sections.length} · 三大主题 ${has3 ? "齐" : "缺"} · md ${md.length}B`);
}

if (process.argv.includes("--dump")) {
  const sample = toMarkdown(buildDoc(CASES[0][0]));
  const out = path.join(__dirname, "..", "docs", "示例_原理图设计指导_555.md");
  fs.writeFileSync(out, sample, "utf8");
  console.log(`\n  已导出示例：${path.relative(path.join(__dirname, ".."), out)}（${sample.length}B）`);
}

console.log(`\n  ==> ${bad === 0 ? "PASS" : "FAIL(" + bad + ")"}`);
process.exit(bad === 0 ? 0 : 1);
