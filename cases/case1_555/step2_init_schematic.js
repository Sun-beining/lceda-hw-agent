// step2: current project is open; create schematic + page
const cur = await eda.dmt_Project.getCurrentProjectInfo();
if (!cur) throw new Error('no current project');
const pid = cur.uuid;

let sche = await eda.dmt_Schematic.getAllSchematicsInfo();
if (!sche || sche.length === 0) {
  const su = await eda.dmt_Schematic.createSchematic();
  if (!su) throw new Error('createSchematic undefined');
  await eda.dmt_Project.waitForReady(pid, 60000);
  sche = await eda.dmt_Schematic.getAllSchematicsInfo();
}
const s0 = sche[0];
let pages = s0.page || [];
if (pages.length === 0) {
  const pu = await eda.dmt_Schematic.createSchematicPage(s0.uuid);
  if (!pu) throw new Error('createSchematicPage undefined');
  await eda.dmt_Project.waitForReady(pid, 60000);
  const s2 = await eda.dmt_Schematic.getSchematicInfo(s0.uuid);
  pages = (s2 && s2.page) || [];
}
return { projectId: pid, friendlyName: cur.friendlyName,
         schematicName: s0.name, schematicUuid: s0.uuid,
         pageName: pages[0] && pages[0].name, pageUuid: pages[0] && pages[0].uuid,
         pageCount: pages.length };
