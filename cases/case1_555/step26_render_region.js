// step26: 局部高倍渲染（视觉细查用）
const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };
const tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000).catch(() => {});
await eda.dmt_EditorControl.activateDocument(tabId).catch(() => {});

const r = await eda.sch_Document.renderRegion({
  ...id, region: { minX: 50, minY: 520, maxX: 310, maxY: 710 }, width: 1300, format: 'png' });
let url = null;
if (r && r.ok) {
  const v = r.value;
  if (typeof v === 'string') url = v;
  else if (v instanceof Blob) {
    url = await new Promise((res, rej) => { const fr = new FileReader(); fr.onload = () => res(fr.result); fr.onerror = rej; fr.readAsDataURL(v); });
  } else if (v && v.dataUrl) url = v.dataUrl;
}
return { ok: r && r.ok, err: r && !r.ok ? r.error : null, len: url ? url.length : 0, dataUrl: url };
