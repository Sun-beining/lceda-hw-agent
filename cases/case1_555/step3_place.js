// step3: place components (search by name -> add via Source API)
const cur = await eda.dmt_Project.getCurrentProjectInfo();
const pid = cur.uuid;
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = sche.page[0];
const identity = { projectId: pid, schematicName: sche.name, pageName: page.name };

const BOM = [
  ['U1',  'NE555',        'NE555'],
  ['U2',  'TP4056',       'TP4056'],
  ['J1',  'TYPE-C-16PIN', 'TYPE-C-16PIN'],
  ['D1',  'LED0603-R',    'LED0603-R'],
  ['R1',  'RMC06031K1%N',    'RMC06031K1%N'],
  ['R2',  'RMC060310K1%N',   'RMC060310K1%N'],
  ['R3',  'RMC0603100K5%N',  'RMC0603100K5%N'],
  ['R4',  'RMC06031.2K1%N',  'RMC06031.2K1%N'],
  ['C1',  'CC0805KKX7R6BB106','CC0805KKX7R6BB106'],
  ['C2',  'CC0603KRX7R9BB104','CC0603KRX7R9BB104'],
  ['C3',  'CC0603KRX7R9BB105','CC0603KRX7R9BB105'],
  ['BT1', 'XH2.54-2P贴片卧式','XH2.54-2P贴片卧式'],
];

const placed = [], failed = [];
let col = 0;
for (const [des, query, want] of BOM) {
  try {
    const r = await eda.lib_Device.search(query, undefined, undefined, undefined, 20, 1);
    const arr = Array.isArray(r) ? r : [];
    const hit = arr.find(d => d.name === want) || arr[0];
    if (!hit) { failed.push([des, 'not found: ' + query]); continue; }
    const x = 40 + (col % 6) * 45;
    const y = 60 + Math.floor(col / 6) * 60;
    const res = await eda.sch_SourcePrimitiveComponent.add({
      ...identity, libraryUuid: hit.libraryUuid, name: hit.name,
      x, y, designator: des
    });
    if (!res || !res.ok) { failed.push([des, (res && res.error && res.error.code) || 'add failed']); continue; }
    placed.push({ des, name: hit.name, x, y });
    col++;
  } catch (e) {
    failed.push([des, String(e).slice(0, 60)]);
  }
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid, timeoutMs: 60000 }).catch(() => {});
return { placed: placed.length, failed: failed.length, list: placed, fails: failed };
