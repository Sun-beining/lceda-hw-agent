const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };

// 清掉两根实验导线
for (const w of ['73e653fc76e015e3', 'df75f718846856e8']) {
  await eda.sch_SourcePrimitiveWire.remove({ ...id, primitiveId: w }).catch(() => {});
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: cur.uuid, timeoutMs: 60000 }).catch(() => {});

const pins = {};
for (const d of ['U1','U2','J1','D1','R1','R2','R3','R4','C1','C2','C3','BT1']) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...id, designator: d });
  pins[d] = g && g.ok ? (g.value.pins || []).map(p => [p.pinNumber, p.pinName, p.x, p.y]) : 'fail';
}
return pins;
