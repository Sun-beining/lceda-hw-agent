const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 30000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };

let off = null, offErr = null;
try { off = await eda.sch_Document.checkComponentOverlaps(); } catch (e) { offErr = String(e).slice(0, 90); }
const offVal = off && off.ok ? off.value : off;

let els = null, elsErr = null;
try {
  els = await eda.sch_Document.getElementsInRegion({
    ...id, region: { minX: -2000, minY: -2000, maxX: 4000, maxY: 3000 }, types: ['COMPONENT'] });
} catch (e) { elsErr = String(e).slice(0, 90); }
const elsVal = els && els.ok ? els.value : els;
const arr = Array.isArray(elsVal) ? elsVal : (elsVal && (elsVal.elements || elsVal.list)) || [];

return {
  page: page.name,
  official: { ok: off && off.ok, err: offErr,
              checked: offVal && offVal.checkedCount,
              overlaps: offVal && offVal.overlaps ? offVal.overlaps.length : null,
              unchecked: offVal && offVal.uncheckedComponents ? offVal.uncheckedComponents.length : null,
              sample: offVal && offVal.overlaps ? offVal.overlaps[0] : null },
  elements: { ok: els && els.ok, err: elsErr, n: arr.length,
              keys: arr[0] ? Object.keys(arr[0]) : null,
              first: arr[0] ? JSON.stringify(arr[0]).slice(0, 500) : null }
};
