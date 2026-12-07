let cur = null;
for (let i = 0; i < 20; i++) {
  cur = await eda.dmt_Project.getCurrentProjectInfo();
  if (cur && cur.uuid) break;
  await new Promise(r => eda.sys_Timer.setTimeoutTimer('wait-' + i, 500, r));
}
if (!cur || !cur.uuid) return { err: 'no current project after 10s' };
await eda.dmt_Project.waitForReady(cur.uuid, 30000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo()) || [];
const s0 = sche[0];
const page = s0 && (s0.page || [])[0];
const comps = [];
if (s0 && page) {
  for (const d of ['U1','U2','J1','D1','R1','R2','R3','R4','C1','C2','C3','BT1']) {
    const g = await eda.sch_SourcePrimitiveComponent.get({ projectId: cur.uuid, schematicName: s0.name, pageName: page.name, designator: d });
    if (g && g.ok) comps.push([d, g.value.x, g.value.y]);
  }
}
return { project: cur.friendlyName, schematic: s0 && s0.name, page: page && page.name, comps, n: comps.length };
