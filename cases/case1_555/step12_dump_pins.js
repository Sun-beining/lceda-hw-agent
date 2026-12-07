const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };
const out = {};
for (const d of ['U1','U2','J1','D1','R1','R2','R3','R4','C1','C2','C3','BT1']) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...id, designator: d });
  out[d] = g && g.ok ? (g.value.pins || []).map(p => [p.pinNumber, p.pinName, p.x, p.y]) : 'fail';
}
return out;
