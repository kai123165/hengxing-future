import L from 'leaflet';

export function arrangeStopLabels(markers) {
  const occupied = [];
  const ordered = [...new Set(markers.values())].sort((a, b) => Number(b.getElement()?.classList.contains('is-selected')) - Number(a.getElement()?.classList.contains('is-selected')));
  for (const marker of ordered) {
    const element = marker.getElement(), label = element?.querySelector('.route-book-pin span');
    if (!label) continue;
    element.classList.remove('is-label-muted');
    let box = label.getBoundingClientRect();
    const badge = element.querySelector('.route-book-pin');
    const mapNode = element.closest('.route-book-map');
    const viewport = mapNode?.getBoundingClientRect();
    const controls = [...(mapNode?.parentElement.querySelectorAll('.leaflet-control-zoom, .route-book-fit') || [])].map(node => node.getBoundingClientRect());
    const collision = rect => controls.some(other => rect.left < other.right && rect.right > other.left && rect.top < other.bottom && rect.bottom > other.top);
    if (viewport && (box.left < viewport.left + 8 || box.right > viewport.right - 8 || collision(box))) {
      const anchor = badge.querySelector('b').getBoundingClientRect();
      const choices = ['left','right'].map(side => {
        const room = side === 'left' ? anchor.left - viewport.left - 10 : viewport.right - anchor.right - 10;
        const width = Math.max(45, Math.min(170, room - 20));
        badge.dataset.labelSide = side; label.style.maxWidth = width+'px';
        const rect = label.getBoundingClientRect();
        return {side, width, score: (collision(rect) ? 1000 : 0) + Math.max(0, viewport.left + 8 - rect.left) + Math.max(0, rect.right - viewport.right + 8) - width / 100};
      }).sort((a,b) => a.score - b.score);
      badge.dataset.labelSide = choices[0].side; label.style.maxWidth = choices[0].width+'px';
      box = label.getBoundingClientRect();
    }
    const overlaps = occupied.some(other => box.left < other.right + 5 && box.right > other.left - 5 && box.top < other.bottom + 4 && box.bottom > other.top - 4);
    if (overlaps) element.classList.add('is-label-muted');
    else occupied.push(box);
  }
}

export function addDirectionArrows(map, layer, path, color) {
  const points = path.map(point => map.latLngToLayerPoint(point));
  const lengths = points.slice(1).map((point, index) => point.distanceTo(points[index]));
  const total = lengths.reduce((sum, length) => sum + length, 0);
  if (total < 65) return;
  const count = Math.min(5, Math.max(1, Math.floor(total / 180)));
  for (let index = 1; index <= count; index++) {
    let distance = total * index / (count + 1), segment = 0;
    while (segment < lengths.length - 1 && distance > lengths[segment]) distance -= lengths[segment++];
    const start = points[segment], end = points[segment + 1];
    if (!lengths[segment]) continue;
    const fraction = distance / lengths[segment];
    const position = L.point(start.x + (end.x - start.x) * fraction, start.y + (end.y - start.y) * fraction);
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 20 20');
    svg.style.transform = `rotate(${Math.atan2(end.y - start.y, end.x - start.x) * 180 / Math.PI}deg)`;
    const shape = document.createElementNS(svg.namespaceURI, 'path');
    shape.setAttribute('d', 'M4 3 L16 10 L4 17 L7 10 Z');
    shape.setAttribute('fill', color);
    shape.setAttribute('stroke', 'white');
    shape.setAttribute('stroke-width', '1.7');
    shape.setAttribute('stroke-linejoin', 'round');
    svg.append(shape);
    L.marker(map.layerPointToLatLng(position), {interactive: false, keyboard: false, zIndexOffset: -1000,
      icon: L.divIcon({html: svg, className: 'route-book-direction', iconSize: [20, 20], iconAnchor: [10, 10]}),
    }).addTo(layer);
  }
}
