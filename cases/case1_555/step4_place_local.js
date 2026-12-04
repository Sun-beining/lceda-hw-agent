// step4: on the LOCAL .eprj3 project — clean duplicate schematic, then place BOM
const cur = await eda.dmt_Project.getCurrentProjectInfo();
const pid = cur.uuid;

let scheList = await eda.dmt_Schematic.getAllSchematicsInfo();
// keep the one with pages; delete empty duplicates
let keeper = null;
for (const s of scheList) {
  const pages = s.page || [];
  if (pages.length > 0 && !keeper) keeper = s;
}
const deleted = [];
for (const s of scheList) {
  if (keeper && s.uuid === keeper.uuid) continue;
  try {
    const r = await eda.dmt_Schematic.deleteSchematic(s.uuid);
    deleted.push([s.name, r && r.ok !== false]);
  } catch (e) { deleted.push([s.name, 'err']); }
}
if (keeper) { await eda.dmt_Project.waitForReady(pid, 60000); }
scheList = await eda.dmt_Schematic.getAllSchematicsInfo();
keeper = (scheList.find(s => (s.page || []).length > 0)) || scheList[0];
const page = (keeper.page || [])[0];
const identity = { projectId: pid, schematicName: keeper.name, pageName: page.name };

const BOM = [
  ['U1',  'NE555'], ['U2', 'TP4056'], ['J1', 'TYPE-C-16PIN'], ['D1', 'LED0603-R'],
  ['R1',  'RMC06031K1%N'], ['R2', 'RMC060310KFN'], ['R3', 'RMC0603100K5%N'],
  ['R4',  'RMC06031.2K1%N'], ['C1', 'CC0805KKX7R6BB106'],
  ['C2',  'CC0603KRX7R9BB104'], ['C3', 'CC0603KRX7R9BB105'],
  ['BT1', 'XH2.54-2P贴片卧式'],
];
const placed = [], failed = [];
let i = 0;
for (const [des, name] of BOM) {
  try {
    const r = await eda.lib_Device.search(name, undefined, undefined, undefined, 10, 1);
    const arr = Array.isArray(r) ? r : [];
    const hit = arr.find(d => d.name === name);
    if (!hit) { failed.push([des, 'not found: ' + name]); continue; }
    const x = 40 + (i % 6) * 45, y = 60 + Math.floor(i / 6) * 60;
    const res = await eda.sch_SourcePrimitiveComponent.add({
      ...identity, libraryUuid: hit.libraryUuid, name: hit.name, x, y, designator: des });
    if (!res || !res.ok) { failed.push([des, (res && res.error && res.error.code) || 'add failed']); continue; }
    placed.push([des, hit.name]); i++;
  } catch (e) { failed.push([des, String(e).slice(0, 50)]); }
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid, timeoutMs: 90000 }).catch(() => {});
return { project: cur.friendlyName, schematic: keeper.name, page: page.name,
         deleted, placed: placed.length, failed };
