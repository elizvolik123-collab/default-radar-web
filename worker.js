'use strict';
importScripts('python/pyodide.js');

async function openMarket() {
  self.postMessage({startup:'Загружаем архив рынка…'});
  const response = await fetch('market.zip');
  if (!response.ok) throw Error('Не удалось загрузить опубликованные данные.');
  self.postMessage({startup:"Запускаем движок аналитики…"});
  const runtime = await loadPyodide({indexURL: new URL('python/', self.location.href).href});
  await runtime.loadPackage('sqlite3');
  self.postMessage({startup:'Открываем каталог и документы…'});
  runtime.unpackArchive(await response.arrayBuffer(), 'zip', {extractDir: '/radar'});
  runtime.runPython("import sys; sys.path.insert(0, '/radar'); from browser_api import dispatch");
  return {runtime, dispatch:runtime.globals.get('dispatch')};
}

const ready = openMarket();
let registryModule;
async function loadRegistry(runtime) {
  const response = await fetch('registry_chat.py');
  if (!response.ok) throw Error('Реестр недоступен.');
  runtime.FS.writeFile('/radar/registry_chat.py', await response.text());
  return runtime.runPython('from registry_chat import registry_request\nregistry_request');
}
self.onmessage = async ({data}) => {
  try {
    const {runtime,dispatch} = await ready;
    if(data.url==='/api/registry-defaults'){
      registryModule ??= loadRegistry(runtime).catch(error=>{registryModule=undefined;throw error;});
      const lookup=await registryModule;
      self.postMessage({id:data.id,result:JSON.parse(lookup(JSON.stringify(data.body)))});
      return;
    }
    if(data.url==="/api/chat")self.postMessage({id:data.id,stage:"Анализ документов и показателей"});
    const result = JSON.parse(dispatch(JSON.stringify(data)));
    self.postMessage({id: data.id, result});
  } catch (error) {
    console.error(error);
    self.postMessage({id: data.id, error: data.url==='/api/registry-defaults'?'Не удалось прочитать реестр Мосбиржи. Проверить список выпусков сейчас не удалось.':'Не удалось прочитать данные. Проверьте соединение, дату среза и обновите страницу.'});
  }
};
