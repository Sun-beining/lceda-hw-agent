// step16_cleanup_wires.js —— 清掉上一版全部导线（含其 NET 属性）
const IDS = ["9f2c163165d5de97", "710921788c169e19", "9a9fc30104eae91c", "9c837fa3f60f978a", "9c79eeabb8f3fcb7", "5413767dd257a9f4", "f53ba57bbc7ff614", "e51239e8a19533f1", "b3ed878ae8da1eb8", "0bd09db7b2206fb2", "d7c8583e145bb222", "f7076a4362ec970d", "9ddaecfdbd0faab1", "bfbf05d222fee10d", "5eb11e96e75fb8b9", "f4121548ce29ae59", "2441f6604c1e3ad7", "74c42a668e6cb0ee", "80d59695613ec549", "b7307a9ac9f7562d", "1fbd19f911766e46", "775504b92ffcf300", "0dd4893304b77960", "0de18b6ef7812d64", "5e4e055515430478", "a55f57039c10d339", "520c8e92c34f9deb", "e581d4fde648f281", "8a7ed9d6d4304798", "f1adf18fbb051641", "56ed8c820afeab71", "1c416f58a6d9c902", "30203933a16a0d56", "efc4bb41a2f94f7d", "b5db1e57b9a377ca", "4d451e8a555530a7", "a3b63c2a4742cff6", "47024d57792c2e22", "6e15d0b06289500c", "e62615937d4e6bea", "43ae951b789c4128"];
const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const id = { projectId: cur.uuid, schematicName: sche.name, pageName: page.name };
const ok = [], bad = [];
for (const w of IDS) {
  const r = await eda.sch_SourcePrimitiveWire.remove({ ...id, primitiveId: w });
  (r && r.ok ? ok : bad).push(w);
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: cur.uuid, timeoutMs: 90000 }).catch(() => {});
return { removed: ok.length, failed: bad.length, firstFail: bad[0] };
