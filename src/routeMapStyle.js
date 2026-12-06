const source = 'travel';
const zoomWidth = (small, large) => ['interpolate', ['linear'], ['zoom'], 10, small, 17, large];
const localName = ['coalesce', ['get', 'name:zh'], ['get', 'name:nonlatin'], ['get', 'name']];
const line = (id, filter, color, width, minzoom = 10) => ({
  id, type: 'line', source, 'source-layer': 'transportation', minzoom, filter,
  layout: {'line-cap': 'round', 'line-join': 'round'},
  paint: {'line-color': color, 'line-width': width},
});
const label = (id, layer, filter, size, color, minzoom) => ({
  id, type: 'symbol', source, 'source-layer': layer, minzoom, filter,
  layout: {'text-field': localName, 'text-font': ['Noto Sans Regular'], 'text-size': size,
    'text-padding': 30, 'text-max-width': 7, 'text-letter-spacing': .08},
  paint: {'text-color': color, 'text-halo-color': '#fafcf5', 'text-halo-width': 1.8},
});

// A small, deliberately quiet travel map. Business POIs, road shields and
// building numbers are omitted so the user's itinerary stays in the foreground.
export const routeMapStyle = {
  version: 8,
  name: '衡行 · 晴日地图',
  glyphs: 'https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf',
  sources: {travel: {type: 'vector', url: 'https://tiles.openfreemap.org/planet',
    attribution: '<a href="https://openfreemap.org/">OpenFreeMap</a> · © <a href="https://openmaptiles.org/">OpenMapTiles</a> · © <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'}},
  layers: [
    {id: 'paper', type: 'background', paint: {'background-color': '#f4f2ea'}},
    {id: 'meadow', type: 'fill', source, 'source-layer': 'landcover',
      filter: ['match', ['get', 'class'], ['wood', 'grass', 'farmland'], true, false],
      paint: {'fill-color': '#dceac8', 'fill-opacity': .85}},
    {id: 'gardens', type: 'fill', source, 'source-layer': 'landuse',
      filter: ['match', ['get', 'class'], ['park', 'recreation_ground', 'cemetery', 'forest', 'garden', 'grass'], true, false],
      paint: {'fill-color': '#d1e8b5'}},
    {id: 'parks', type: 'fill', source, 'source-layer': 'park', paint: {'fill-color': '#c8e4aa', 'fill-opacity': .8}},
    {id: 'sand', type: 'fill', source, 'source-layer': 'landcover', filter: ['==', ['get', 'subclass'], 'beach'],
      paint: {'fill-color': '#f6ebc9'}},
    {id: 'water', type: 'fill', source, 'source-layer': 'water', paint: {'fill-color': '#a1deea'}},
    {id: 'streams', type: 'line', source, 'source-layer': 'waterway', minzoom: 10,
      paint: {'line-color': '#a1deea', 'line-width': zoomWidth(.7, 4)}},
    {id: 'building-wash', type: 'fill', source, 'source-layer': 'building', minzoom: 15,
      paint: {'fill-color': '#e6e5db', 'fill-opacity': .6}},
    line('road-outline', ['match', ['get', 'class'], ['motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'minor', 'service'], true, false], '#e7e5dc', zoomWidth(1.4, 11)),
    line('streets', ['match', ['get', 'class'], ['tertiary', 'minor', 'service'], true, false], '#ffffff', zoomWidth(.6, 7.5), 12),
    line('avenues', ['match', ['get', 'class'], ['primary', 'secondary'], true, false], '#fffdf6', zoomWidth(1.2, 9)),
    line('main-roads', ['match', ['get', 'class'], ['motorway', 'trunk'], true, false], '#f6eacb', zoomWidth(1.5, 10), 6),
    line('footpaths', ['match', ['get', 'class'], ['path', 'track'], true, false], '#fbfcf5', zoomWidth(.4, 2), 14),
    label('city-names', 'place', ['==', ['get', 'class'], 'city'], zoomWidth(16, 23), '#3f5b50', 3),
    label('district-names', 'place', ['match', ['get', 'class'], ['suburb', 'quarter'], true, false], 13, '#7d8d7b', 12),
    label('water-names', 'water_name', ['==', ['geometry-type'], 'Point'], 13, '#4e95a8', 8),
    label('park-names', 'park', ['has', 'name'], 11, '#688657', 12),
  ],
};
