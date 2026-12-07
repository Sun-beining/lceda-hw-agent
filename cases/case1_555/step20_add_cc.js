// step20: 补 Type-C 受电必需的 CC 下拉电阻 R5/R6 = 5.1k
const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };

const r = await eda.lib_Device.search('RMC06035.1K1%N', undefined, undefined, undefined, 10, 1);
const hit = (Array.isArray(r) ? r : []).find(d => d.name === 'RMC06035.1K1%N')
         || (Array.isArray(r) ? r[0] : null);
if (!hit) throw new Error('5.1k 0603 not found');

const out = [];
for (const [des, x, y] of [['R5', 250, 560], ['R6', 250, 660]]) {
  const a = await eda.sch_SourcePrimitiveComponent.add({
    ...id, libraryUuid: hit.libraryUuid, name: hit.name, x, y, designator: des });
  out.push([des, a && a.ok]);
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: cur.uuid, timeoutMs: 60000 }).catch(() => {});

const pins = {};
for (const d of ['R5', 'R6', 'J1']) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...id, designator: d });
  pins[d] = g && g.ok ? (g.value.pins || []).map(p => [p.pinNumber, p.pinName, p.x, p.y]) : 'fail';
}
return { added: out, part: hit.name, pins };
