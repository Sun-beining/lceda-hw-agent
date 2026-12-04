const cur = await eda.dmt_Project.getCurrentProjectInfo();
const pid = cur.uuid;
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = sche.page[0];
const id = { projectId: pid, schematicName: sche.name, pageName: page.name };

const g = await eda.sch_SourcePrimitiveComponent.get({ ...id, designator: 'R2' });
const comp = g && g.ok ? g.value : null;
const wrongName = comp && comp.name;
let removed = null;
if (comp && (comp.primitiveId || comp.uuid)) {
  const r = await eda.sch_SourcePrimitiveComponent.remove({ ...id, primitiveId: comp.primitiveId || comp.uuid });
  removed = r && r.ok;
}
// add the correct 10K
const s = await eda.lib_Device.search('RMC060310KFN', undefined, undefined, undefined, 5, 1);
const hit = (Array.isArray(s) ? s : []).find(d => d.name === 'RMC060310KFN');
let added = null;
if (hit) {
  const a = await eda.sch_SourcePrimitiveComponent.add({
    ...id, libraryUuid: hit.libraryUuid, name: hit.name, x: 265, y: 120, designator: 'R2'
  });
  added = { name: hit.name, ok: a && a.ok };
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid, timeoutMs: 60000 }).catch(() => {});
const back = await eda.sch_SourcePrimitiveComponent.get({ ...id, designator: 'R2' });
return { wrong: wrongName, removed, added, nowR2: back && back.ok ? back.value.name : null };
