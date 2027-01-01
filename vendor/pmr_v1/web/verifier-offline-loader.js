(async () => {
  const sources = JSON.parse(document.getElementById('offline-reader-modules').textContent);
  const urls = new Map();
  function moduleUrl(name) {
    if (urls.has(name)) return urls.get(name);
    if (!Object.hasOwn(sources, name)) throw new Error('Missing embedded module: ' + name);
    // Resolve the workbench's local static imports to embedded modules.
    const source = sources[name].replace(
      /^(import[^\n'"]*['"])\.\/([a-z][a-z0-9-]*\.js)(['"])/gm,
      (_, before, dependency, after) => before + moduleUrl(dependency) + after
    );
    const url = URL.createObjectURL(new Blob([source], {type:'text/javascript'}));
    urls.set(name, url);
    return url;
  }
  await import(moduleUrl('verifier-offline.js'));
})().catch(error => {
  const target = document.getElementById('tab-content');
  target.textContent = '离线阅读界面未能打开。' + error.message;
});
