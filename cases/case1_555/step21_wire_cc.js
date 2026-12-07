// step21: 给 CC1/CC2 与两颗 5.1k 连线（同一机制：Wire.add + net）
const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };

const W = [
  // CC1: J1 pin3 向下，R5 pin1 向左
  [[130, 560], [130, 540], 'CC1'],
  [[230, 560], [210, 560], 'CC1'],
  // CC2: J1 pin11 向上，R6 pin1 向左
  [[160, 660], [160, 680], 'CC2'],
  [[230, 660], [210, 660], 'CC2'],
  // GND: R5/R6 的另一端向右
  [[270, 560], [290, 560], 'GND'],
  [[270, 660], [290, 660], 'GND'],
];
const ok = [], bad = [];
for (const [p1, p2, net] of W) {
  const r = await eda.sch_SourcePrimitiveWire.add({ ...id, line: [p1, p2], net });
  (r && r.ok ? ok : bad).push([p1, net, r && r.error && r.error.code]);
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: cur.uuid, timeoutMs: 60000 }).catch(() => {});
return { wires: ok.length, failed: bad.length, bad };
