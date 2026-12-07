const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };
const out = {};
for (const d of ['C1','C2','C3']) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...id, designator: d });
  const pr = g && g.ok ? (g.value.properties || {}) : {};
  out[d] = { name: pr['Name'], dev: pr['Device'], sym: pr['Symbol'], part: pr['Supplier Part'], uid: pr['Unique ID'] };
}
return out;
