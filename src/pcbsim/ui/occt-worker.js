// Lê ficheiros STEP fora da thread da interface (Open CASCADE em WebAssembly).
importScripts("/vendor/occt-import-js.js");
const occtPronto = occtimportjs({ locateFile: (p) => "/vendor/" + p });
const PARAMS = { linearUnit: "millimeter", linearDeflectionType: "bounding_box_ratio", linearDeflection: 0.004, angularDeflection: 0.5 };

onmessage = async (ev) => {
  const { id, buffer } = ev.data;
  let res;
  try {
    const occt = await occtPronto;
    res = occt.ReadStepFile(new Uint8Array(buffer), PARAMS);
  } catch (e) {
    res = { success: false, erro: String(e) };
  }
  postMessage({ id, res });
};
