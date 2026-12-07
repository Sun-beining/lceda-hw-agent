const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };
const tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000).catch(() => {});
await eda.dmt_EditorControl.activateDocument(tabId).catch(() => {});

const region = { minX: -2000, minY: -2000, maxX: 4000, maxY: 3000 };
let wires = null, wErr = null, labels = null, lErr = null;
try { wires = await eda.sch_Document.getElementsInRegion({ ...id, region, types: ['WIRE'] }); }
catch (e) { wErr = String(e).slice(0, 80); }
try { labels = await eda.sch_Document.getElementsInRegion({ ...id, region, types: ['NET_LABEL'] }); }
catch (e) { lErr = String(e).slice(0, 80); }

const unwrap = (r) => {
  if (!r) return null;
  if (r.ok === false) return { err: r.error };
  const v = r.value;
  if (Array.isArray(v)) return { n: v.length, sample: v[0] && Object.keys(v[0]), first: v[0] ? JSON.stringify(v[0]).slice(0, 300) : null };
  return { keys: v && Object.keys(v), n: v && (v.elements || v.list || []).length };
};
return { wires: unwrap(wires), wErr, labels: unwrap(labels), lErr };
