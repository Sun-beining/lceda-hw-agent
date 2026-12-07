const cur = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady(cur.uuid, 20000).catch(() => {});
const sche = (await eda.dmt_Schematic.getAllSchematicsInfo())[0];
const page = (sche.page || [])[0];
const tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000).catch(() => {});
await eda.dmt_EditorControl.activateDocument(tabId).catch(() => {});
await eda.dmt_EditorControl.zoomToAllPrimitives(tabId).catch(() => {});
const blob = await eda.dmt_EditorControl.getCurrentRenderedAreaImage(tabId);
const dataUrl = await new Promise((res, rej) => {
  const fr = new FileReader(); fr.onload = () => res(fr.result); fr.onerror = () => rej(new Error('fr'));
  fr.readAsDataURL(blob);
});
return { dataUrl };
