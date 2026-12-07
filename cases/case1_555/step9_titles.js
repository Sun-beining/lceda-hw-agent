// step9: add module section titles (visual grouping)
const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };

const TITLES = [
  ['A · 电源输入 (Type-C)', 140, 730],
  ['B · 充电 (TP4056)',     380, 730],
  ['C · 电池',              580, 730],
  ['D · 振荡 (NE555)',      800, 730],
  ['E · 输出 (LED)',       1020, 730],
];
const ok = [], bad = [];
for (const [text, x, y] of TITLES) {
  const r = await eda.sch_SourcePrimitiveText.add({ ...id, text, x, y });
  (r && r.ok ? ok : bad).push(text);
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: cur.uuid, timeoutMs: 60000 }).catch(() => {});
return { added: ok.length, failed: bad };
