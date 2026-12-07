// step25: 修 ERC —— C2 属性错 + 浮空脚（8 个标 NC，3 个接 GND）
const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };

// 1) C2: Name 属性从硬编码改成公式（与 C1/C3 一致）
let c2 = { ok: false };
{
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...id, designator: 'C2' });
  if (g && g.ok) {
    const u = await eda.sch_SourcePrimitiveComponent.update({
      ...id, primitiveId: g.value.primitiveId, properties: { Name: '={Value}' } });
    c2 = { ok: u && u.ok, err: u && !u.ok ? u.error : null };
  }
}

// 2) 取引脚 id
const pinId = {};
for (const d of ['U2', 'J1', 'BT1']) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...id, designator: d });
  if (g && g.ok) for (const p of (g.value.pins || [])) pinId[d + '.' + p.pinNumber] = p.pinId;
}

// 3) 悬空脚标 NC（不用的 USB 数据脚 / 充电状态脚）
const NC = ['U2.7', 'U2.6', 'J1.5', 'J1.4', 'J1.13', 'J1.12', 'J1.6', 'J1.14'];
const ncOK = [], ncBad = [];
for (const k of NC) {
  const pid = pinId[k];
  if (!pid) { ncBad.push([k, 'no pinId']); continue; }
  const r = await eda.sch_SourcePin.setNoConnect({ ...id, primitiveId: pid.split('-')[0], pinId: pid, noConnect: true });
  (r && r.ok ? ncOK : ncBad).push([k, r && r.error && r.error.code]);
}

// 4) EH / BT1 机械脚接 GND（屏蔽与固定焊盘应接地，不是悬空）
const GNDW = [
  [[70, 610], [50, 610]],     // J1.17 EH
  [[565, 670], [545, 670]],   // BT1.3
  [[565, 620], [545, 620]],   // BT1.4
];
const wOK = [], wBad = [];
for (const [p1, p2] of GNDW) {
  const r = await eda.sch_SourcePrimitiveWire.add({ ...id, line: [p1, p2], net: 'GND' });
  (r && r.ok ? wOK : wBad).push([p1, r && r.error && r.error.code]);
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: cur.uuid, timeoutMs: 90000 }).catch(() => {});
return { c2, ncOK: ncOK.length, ncBad, gnd: wOK.length, gndBad: wBad };
