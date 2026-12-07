// step10: 对照组 —— 调官方 autoLayout()，看它怎么排
const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000).catch(() => {});
await eda.dmt_EditorControl.activateDocument(tabId).catch(() => {});

// 记录布局前坐标，便于对比与回退
const DES = ['U1','U2','J1','D1','R1','R2','R3','R4','C1','C2','C3','BT1'];
const before = {};
for (const d of DES) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ projectId: cur.uuid, schematicName: sche.name, pageName: page.name, designator: d });
  if (g && g.ok) before[d] = [g.value.x, g.value.y];
}

let res = null, err = null;
try { res = await eda.sch_Document.autoLayout(); } catch (e) { err = String(e).slice(0, 120); }
await eda.sch_SourceDocument.waitForPersistReady({ projectId: cur.uuid, timeoutMs: 90000 }).catch(() => {});
await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 30000 }).catch(() => {});

const after = {};
for (const d of DES) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ projectId: cur.uuid, schematicName: sche.name, pageName: page.name, designator: d });
  if (g && g.ok) after[d] = [g.value.x, g.value.y];
}
return { ok: res && res.ok, value: res && res.ok ? res.value : null, err, before, after };
