const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };
const out = {};
for (const d of ['U1','R1','J1']) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...id, designator: d });
  out[d] = g && g.ok ? (g.value.pins || []).slice(0, 3) : 'get fail';
}
let geo = null, geoErr = null;
try {
  const g1 = await eda.sch_SourcePrimitiveComponent.get({ ...id, designator: 'R1' });
  geo = await eda.sch_SourcePin.getGeometry({ ...id, pinId: g1.value.pins[0].pinId });
} catch (e) { geoErr = String(e).slice(0, 100); }
return { pins: out, geo, geoErr };
