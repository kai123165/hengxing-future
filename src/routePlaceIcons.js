const shapes = {
  station: ['M6 3h12v13H6z', 'M6 9h12', 'M9 19l-3 3m9-3 3 3', 'M9 13h.01M15 13h.01'],
  hotel: ['M3 18V8m18 10V8', 'M3 12h18v6H3z', 'M6 12V6h12v6', 'M12 6v6'],
  driving: ['M4 11l2-6h12l2 6M3 11h18v8H3z', 'M6 19v3m12-3v3M6 15h2m8 0h2'],
  meal: ['M5 3v7m3-7v7m-6-7v7h6m-3 0v11', 'M18 3v18m0-18c-5 4-5 9 0 9'],
  sight: ['M3 21h18M5 21V9m7 12V9m7 12V9', 'M2 9l10-6 10 6z'],
  stop: ['M20 10c0 6-8 12-8 12S4 16 4 10a8 8 0 0 1 16 0z', 'M9 10a3 3 0 1 0 6 0 3 3 0 1 0-6 0'],
};

export function placeIcon(kind) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  for (const d of shapes[kind] || shapes.stop) {
    const path = document.createElementNS(svg.namespaceURI, 'path');
    path.setAttribute('d', d); path.setAttribute('fill', 'none');
    path.setAttribute('stroke', 'currentColor'); path.setAttribute('stroke-width', '1.8');
    path.setAttribute('stroke-linecap', 'round'); path.setAttribute('stroke-linejoin', 'round');
    svg.append(path);
  }
  return svg;
}
