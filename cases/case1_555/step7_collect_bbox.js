const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };

const DES = ['U1','U2','J1','D1','R1','R2','R3','R4','C1','C2','C3','BT1'];
const out = [];
for (const d of DES) {
  const r = await eda.sch_SourcePrimitiveComponent.get({ ...id, designator: d });
  if (!r || !r.ok) { out.push({ des: d, err: true }); continue; }
  const v = r.value;
  const pins = v.pins || [];
  const xs = pins.map(p => p.x), ys = pins.map(p => p.y);
  out.push({
    des: d, x: v.x, y: v.y, rot: v.rotation, mirror: v.mirror,
    pinCount: pins.length,
    pinBox: pins.length ? { minX: Math.min(...xs), maxX: Math.max(...xs),
                            minY: Math.min(...ys), maxY: Math.max(...ys) } : null,
    part: (v.properties || {})['Supplier Part'] || '',
    fp: (v.properties || {})['Supplier Footprint'] || ''
  });
}
return out;
