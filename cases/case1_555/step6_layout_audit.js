// step6: activate the page, then run the official overlap checker + element query
const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 30000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };

const tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
if (tabId) {
  await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000).catch(() => {});
  await eda.dmt_EditorControl.activateDocument(tabId).catch(() => {});
}
const bounds = await eda.dmt_EditorControl.zoomToAllPrimitives(tabId).catch(() => null);

const off = await eda.sch_Document.checkComponentOverlaps();
const offVal = off && off.ok ? off.value : off;

const els = await eda.sch_Document.getElementsInRegion({
  ...id, region: { minX: -4000, minY: -4000, maxX: 8000, maxY: 6000 }, types: ['COMPONENT'] });
const elsVal = els && els.ok ? els.value : els;
const arr = Array.isArray(elsVal) ? elsVal : (elsVal && (elsVal.elements || elsVal.list)) || [];

return {
  tabId, page: page.name, bounds,
  official: { ok: off && off.ok, err: off && !off.ok ? off.error : null,
              checked: offVal && offVal.checkedCount,
              nOverlap: offVal && offVal.overlaps ? offVal.overlaps.length : null,
              nUnchecked: offVal && offVal.uncheckedComponents ? offVal.uncheckedComponents.length : null,
              sample: offVal && offVal.overlaps ? offVal.overlaps[0] : null },
  elements: { ok: els && els.ok, n: arr.length, keys: arr[0] ? Object.keys(arr[0]) : null,
              first: arr[0] ? JSON.stringify(arr[0]).slice(0, 420) : null }
};
