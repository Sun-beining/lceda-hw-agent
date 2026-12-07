// step22: 跑原理图 ERC（SCH_Drc.check）
const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000).catch(() => {});
await eda.dmt_EditorControl.activateDocument(tabId).catch(() => {});
await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 30000 }).catch(() => {});

let r = null, err = null;
try { r = await eda.sch_Drc.check(false, false, true); }
catch (e) { err = String(e).slice(0, 120); }

const arr = Array.isArray(r) ? r : (r && r.value) || null;
return {
  err,
  type: Array.isArray(r) ? 'array' : typeof r,
  n: Array.isArray(arr) ? arr.length : null,
  sample: Array.isArray(arr) && arr.length ? JSON.stringify(arr.slice(0, 5), null, 1).slice(0, 1200) : null,
  raw: Array.isArray(arr) ? null : JSON.stringify(r).slice(0, 600)
};
