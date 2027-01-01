// Only fixed drawing primitives are used here. Manuscript text never enters SVG markup.
const mpvUI = (() => {
  const paths = {
    layers:'M3 7l9-5 9 5-9 5z M3 12l9 5 9-5 M3 17l9 5 9-5',
    shield:'M12 2l8 3v6q0 7-8 11-8-4-8-11V5z M8.5 11.5L11 14l5-5',
    box:'M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10 M7.5 4.5l9 5',
    graph:'M5 3h5v5H5z M15 16h5v5h-5z M3 16h5v5H3z M7.5 8v4H18v4 M5.5 16v-4h2',
    code:'M8 6l-6 6 6 6 M16 6l6 6-6 6 M14 3l-4 18',
    book:'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14',
    check:'M5 4h14v17H5z M9 2h6v4H9z M8 13l3 3 5-6',
    spark:'M10 3q.8 8 8 9-7 .8-8 9-1-8-8-9 7-1 8-9z M19 2v6 M16 5h6',
    clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0z M12 7v5l3 2',
    pulse:'M2 12h5l3-9 4 18 3-9h5',search:'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0z M15 15l6 6',
    expand:'M4 9V4h5 M15 4h5v5 M20 15v5h-5 M9 20H4v-5',
    shrink:'M9 4v5H4 M20 9h-5V4 M15 20v-5h5 M4 15h5v5',
    file:'M5 2h9l5 5v15H5z M14 2v6h5 M9 12h6 M9 16h4',
    plus:'M12 4v16 M4 12h16', arrow:'M4 12h16 M14 6l6 6-6 6',back:'M20 12H4 M10 6l-6 6 6 6',
    list:'M8 5h13 M8 12h13 M8 19h13 M3 5h.5 M3 12h.5 M3 19h.5',
    upload:'M4 15v5h16v-5 M12 15V3 M6 9l6-6 6 6',
    grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z'
  };
  const icon=name=>'<svg aria-hidden="true" focusable="false" class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[name]+'"/></svg>';
  // Folded paper and a verification mark, shared across both surfaces.
  const mark='<svg aria-hidden="true" viewBox="0 0 40 40"><path fill="#173fcc" d="M3 9L18 2l18 8-16 27L3 29z"/><path fill="#4285ff" d="M3 9l17 8v20L3 29z"/><path fill="#74dfdb" d="M18 2l18 8-16 7-17-8z"/><path fill="#2958ef" d="M20 17l16-7v19l-16 8z"/><path d="M9 17l10 11L36 7" fill="none" stroke="white" stroke-width="4.1" stroke-linejoin="round" stroke-linecap="round"/></svg>';
  document.querySelectorAll('.brand').forEach(el=>el.insertAdjacentHTML('afterbegin',mark));
  document.querySelectorAll('[data-icon]').forEach(el=>el.insertAdjacentHTML('afterbegin',icon(el.dataset.icon)));
  // Keep run metadata available without putting it in the paper heading.
  function paperTitle(value) {
    return String(value ?? '').replace(/\s+· MPV \d+\.\d+\.\d+ · \d+(?: · Phase \d+)?$/, '');
  }
  const compact = new Intl.NumberFormat('en', {notation:'compact', maximumFractionDigits:1});
  return {icon, paperTitle, compact};
})();
