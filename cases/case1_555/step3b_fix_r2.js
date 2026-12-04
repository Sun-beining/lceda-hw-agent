const cur = await eda.dmt_Project.getCurrentProjectInfo();
const pid = cur.uuid;
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = sche.page[0];
const identity = { projectId: pid, schematicName: sche.name, pageName: page.name };

const r = await eda.lib_Device.search('RMC0603', undefined, undefined, undefined, 120, 1);
const arr = Array.isArray(r) ? r : [];
const cands = arr.map(d => d.name).filter(n => /10K/i.test(n));
const pick = cands[0];
let added = null;
if (pick) {
  const hit = arr.find(d => d.name === pick);
  const res = await eda.sch_SourcePrimitiveComponent.add({
    ...identity, libraryUuid: hit.libraryUuid, name: hit.name, x: 265, y: 120, designator: 'R2'
  });
  added = { name: hit.name, ok: res && res.ok };
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid, timeoutMs: 60000 }).catch(() => {});

// read back
let comps = [];
try {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity });
  const list = g && g.ok ? (g.data || g.value || []) : [];
  comps = list.map(c => ({ des: c.designator || c.designatorName, name: c.name }));
} catch (e) { comps = ['readback err: ' + String(e).slice(0, 40)]; }
return { tenK_candidates: cands.slice(0, 4), added, count: comps.length, comps };
