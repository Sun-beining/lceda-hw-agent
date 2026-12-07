// step8_apply_layout.js —— 应用布局规划（由 plan_layout.py 生成，勿手改）
const PLAN = {"BT1": [580, 650], "C1": [380, 450], "C2": [800, 370], "C3": [140, 450], "D1": [1020, 580], "J1": [140, 610], "R1": [1020, 670], "R2": [800, 550], "R3": [800, 460], "R4": [380, 540], "U1": [800, 660], "U2": [380, 650]};
const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };

const moved = [], failed = [];
for (const [des, xy] of Object.entries(PLAN)) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...id, designator: des });
  if (!g || !g.ok) { failed.push([des, 'get failed']); continue; }
  const pid = g.value.primitiveId;
  const u = await eda.sch_SourcePrimitiveComponent.update({ ...id, primitiveId: pid, x: xy[0], y: xy[1] });
  if (!u || !u.ok) { failed.push([des, (u && u.error && u.error.code) || 'update failed']); continue; }
  moved.push([des, xy]);
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: cur.uuid, timeoutMs: 90000 }).catch(() => {});
return { moved: moved.length, failed };
