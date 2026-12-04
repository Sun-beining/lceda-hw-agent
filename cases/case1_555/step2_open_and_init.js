// step2: find the practice project, open it, then create schematic + page
const uuids = await eda.dmt_Project.getAllProjectsUuid();
let target = null, best = '';
for (const u of uuids) {
  const info = await eda.dmt_Project.getProjectInfo(u);
  const fn = info && info.friendlyName ? info.friendlyName : '';
  if (fn.startsWith('555呼吸灯_练习_') && fn > best) { best = fn; target = u; }
}
if (!target) throw new Error('no practice project found; total=' + uuids.length);

const opened = await eda.dmt_Project.openProject(target);
await eda.dmt_Project.waitForReady(target, 60000);

let sche = (await eda.dmt_Schematic.getAllSchematicsInfo());
if (!sche || sche.length === 0) {
  const su = await eda.dmt_Schematic.createSchematic();
  if (!su) throw new Error('createSchematic returned undefined after open');
  await eda.dmt_Project.waitForReady(target, 60000);
  sche = await eda.dmt_Schematic.getAllSchematicsInfo();
}
const s0 = sche[0];
let pages = s0.page || [];
if (pages.length === 0) {
  const pu = await eda.dmt_Schematic.createSchematicPage(s0.uuid);
  if (!pu) throw new Error('createSchematicPage returned undefined');
  await eda.dmt_Project.waitForReady(target, 60000);
  const s2 = await eda.dmt_Schematic.getSchematicInfo(s0.uuid);
  pages = (s2 && s2.page) || [];
}
return { projectId: target, friendlyName: best, opened,
         schematicName: s0.name, pageName: pages[0] && pages[0].name,
         schematicUuid: s0.uuid, pageUuid: pages[0] && pages[0].uuid, pageCount: pages.length };
