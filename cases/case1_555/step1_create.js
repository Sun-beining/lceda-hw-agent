// step1: create a project with one schematic page
const stamp = Date.now();
const friendly = '555呼吸灯_练习_' + stamp;
const pid = await eda.dmt_Project.createProject(
  friendly, 'case1-555-' + stamp, undefined, undefined, 'competition practice: 555 breathe LED, Li-ion + Type-C'
);
if (!pid) throw new Error('createProject returned undefined');
await eda.dmt_Project.waitForReady(pid, 60000);

const su = await eda.dmt_Schematic.createSchematic();
if (!su) throw new Error('createSchematic returned undefined');
const page = await eda.dmt_Schematic.createSchematicPage(su);
if (!page) throw new Error('createSchematicPage returned undefined');
await eda.dmt_Project.waitForReady(pid, 60000);

const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const pg = sche.page[0];
return { projectId: pid, friendlyName: friendly, schematicName: sche.name, pageName: pg.name,
         schematicUuid: sche.uuid, pageUuid: pg.uuid };
