/**
 * test_generator.js —— 生成器 + 追问流程的功能测试（无需浏览器）
 *
 * 为什么要这么测：
 *   前端最容易「看着能跑」——页面打开了，但点生成什么都不出。
 *   这里用最小 DOM 桩把 index.html 里的脚本跑起来，直接断言结果。
 *
 * 用法：
 *   node web/test_generator.js            # 跑断言
 *   node web/test_generator.js --dump     # 另外导出示例到 docs/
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
global.location = { protocol: "file:" };      // 让脚本走"本地规则"分支
global.fetch = () => Promise.reject(new Error("no backend in test"));

// eslint-disable-next-line no-eval
eval(m[1]);

let pass = 0, fail = 0;
function check(name, cond, extra) {
  if (cond) { pass++; console.log(`  OK   ${name}`); }
  else { fail++; console.log(`  x    ${name}${extra ? "  <- " + extra : ""}`); }
}

/* ── 1. 模块识别 ── */
console.log("\n[1] 模块识别");
const CASES = [
  ["锂电池供电的 555 呼吸灯板，Type-C 充电", ["usbc", "battery", "analog"]],
  ["USB 转 I²C 的温湿度传感器小板，3.3V 供电", ["usbdata", "i2c", "ldo"]],
  ["24V 输入的继电器驱动板，带光耦隔离", ["relay", "buck"]],
  ["随便一块板", ["mcu"]],
];
for (const [req, want] of CASES) {
  const model = buildDoc(req);
  const md = toMarkdown(model);
  check(req.slice(0, 18), want.every(k => model.mods.includes(k)) &&
    ["阻抗控制", "信号干扰", "回流路径"].every(k => md.includes(k)) &&
    model.sections.length === 5, model.mods.join(","));
}

/* ── 2. 追问：缺什么就问什么 ── */
console.log("\n[2] S1 追问（缺参数才问）");
const req1 = "锂电池供电的 555 呼吸灯板，Type-C 充电";
const miss1 = missingSlots(req1, {});
const keys1 = miss1.map(s => s.k).sort().join(",");
check("Type-C 已从文本读出 → 不再问供电", !miss1.some(s => s.k === "supply"), keys1);
check("层数/电流/板框/高速 仍要问", ["layers", "current", "size", "hs"].every(k => miss1.some(s => s.k === k)), keys1);

const miss2 = missingSlots("4 层板，Type-C 供电，最大 800mA，20×30mm，没有高速信号", {});
check("全部写在文本里 → 一个问题都不问", miss2.length === 0, miss2.map(s => s.k).join(","));

// 只缺"电从哪来"时必须问 —— 这是上一版测试的错误期望：3.3V 不等于知道来源
const miss2b = missingSlots("4 层板，3.3V，最大 800mA，20×30mm，没有高速信号", {});
check("只说了 3.3V 没说来源 → 仍要问供电", miss2b.some(s => s.k === "supply"), miss2b.map(s => s.k).join(","));

const miss3 = missingSlots("一块小板", { layers: "4 层（能控阻抗 + 完整地平面）" });
check("已答过的槽位不再重复问", !miss3.some(s => s.k === "layers"), miss3.map(s => s.k).join(","));

/* ── 3. 可测性判定（搬旧框架 check_requirement 的思路）── */
console.log("\n[3] 可测性判定");
check("「4 层」可判", evaluateSpec("4 层").ok);
check("「< 300mA」可判", evaluateSpec("< 300mA").ok);
check("「Type-C」按存在性可判", evaluateSpec("Type-C").ok);
check("「还没定」不可判", !evaluateSpec("还没定").ok);
check("空值不可判", !evaluateSpec("").ok);

/* ── 4. 答完之后：规格表齐、第五节改口 ── */
console.log("\n[4] 答完后的文档");
const slots = { layers: "4 层（能控阻抗 + 完整地平面）", current: "< 300mA", size: "20~50mm 见方", hs: "没有（GPIO/I²C/按键）" };
const full = buildDoc(req1, slots);
check("待确认项归零", full.unanswered.length === 0, full.unanswered.map(s => s.k).join(","));
check("第五节改成「诚实清单」", full.sections[4].h.includes("不包含什么"), full.sections[4].h);
check("规格表里 5 个参数都在", (full.sections[0].html.match(/<tr>/g) || []).length === 6, "表格行数不符");

const half = buildDoc(req1, { layers: "4 层（能控阻抗 + 完整地平面）" });
check("只答一半 → 仍报待确认", half.unanswered.length > 0, half.unanswered.map(s => s.k).join(","));
check("第五节仍是「还没确认」", half.sections[4].h.includes("还没确认"), half.sections[4].h);

/* ── 5. 导出 ── */
if (process.argv.includes("--dump")) {
  const sample = toMarkdown(buildDoc(req1, slots));
  const out = path.join(__dirname, "..", "docs", "示例_原理图设计指导_555.md");
  fs.writeFileSync(out, sample, "utf8");
  const lines = sample.split("\n");
  const codeBlockArtifacts = lines.filter(l => l.startsWith("    ")).length;
  check("导出 md 无 4 空格缩进伪影", codeBlockArtifacts === 0, codeBlockArtifacts + " 行");
  console.log(`\n  已导出：docs/示例_原理图设计指导_555.md（${lines.length} 行 / ${sample.length}B）`);
}

console.log(`\n  ==> ${fail === 0 ? "PASS" : "FAIL"}  （${pass} 通过 / ${fail} 失败）`);
process.exit(fail === 0 ? 0 : 1);
