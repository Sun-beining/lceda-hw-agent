// step23: ERC 结果按"规则 + 涉及引脚"汇总
const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000).catch(() => {});
await eda.dmt_EditorControl.activateDocument(tabId).catch(() => {});
await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 30000 }).catch(() => {});

const arr = await eda.sch_Drc.check(false, false, true);
const list = Array.isArray(arr) ? arr : [];
const out = list.map(v => ({
  rule: v.rule, type: v.type,
  items: (v.primitives || []).map(p => (p.designator ? p.designator + '.' + p.name : (p.name || p.primitiveId)))
}));
return { n: out.length, out };
