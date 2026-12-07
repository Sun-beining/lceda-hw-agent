// 实验：Wire.add 是否自带 NET 属性？
const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };

// A: 不传 net
const a = await eda.sch_SourcePrimitiveWire.add({ ...id, line: [[300, 780], [340, 780]] });
// B: 传 net，不额外加标号
const b = await eda.sch_SourcePrimitiveWire.add({ ...id, line: [[300, 760], [340, 760]], net: 'PROBE_B' });
await eda.sch_SourceDocument.waitForPersistReady({ projectId: cur.uuid, timeoutMs: 60000 }).catch(() => {});
return { a_ok: a && a.ok, a_val: a && a.ok ? a.value : a && a.error,
         b_ok: b && b.ok, b_val: b && b.ok ? b.value : b && b.error };
