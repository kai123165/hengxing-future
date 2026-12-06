import coordinates from 'coordtransform';

export const DAY_COLORS = [
  '#0788f5', '#17a254', '#e59a20', '#9360c5', '#d65d78', '#208f9b', '#b26b39',
  '#596bc0', '#718a25', '#b8529e', '#447c96', '#986e4f', '#8d718c', '#527f65',
];

export function validPoint(point) {
  return Array.isArray(point) && point.length === 2 && point.every(Number.isFinite)
    && Math.abs(point[0]) <= 180 && Math.abs(point[1]) <= 85;
}

export function mapPoint(point, system = 'gcj02') {
  if (!validPoint(point)) return null;
  const [longitude, latitude] = system === 'gcj02'
    ? coordinates.gcj02towgs84(...point) : point;
  return [latitude, longitude];
}

export function routeDays(data) {
  return (Array.isArray(data?.days) ? data.days : []).map((day, index) => ({
    ...day,
    key: day.date || String(index),
    color: DAY_COLORS[index % DAY_COLORS.length],
    stops: (Array.isArray(day.stops) ? day.stops : [])
      .filter(stop => stop.map_visible !== false)
      .map((stop, position) => ({
        ...stop, number: position + 1, key: `${day.date || index}:${stop.id}:${position}`,
        latlng: mapPoint(stop.point, data.coordinate_system || 'gcj02'),
        placeKind: stop.place_kind || (stop.kind === 'lodging' ? 'hotel' : ['breakfast','lunch','dinner'].includes(stop.kind) ? 'meal' : stop.kind === 'transit' ? 'station' : 'sight'),
        displayTitle: stop.display_title || stop.title || stop.name,
      })),
  }));
}

export function routeSegments(stops) {
  const segments = [];
  for (let index = 1; index < stops.length; index++) {
    if (stops[index - 1].latlng && stops[index].latlng) {
      segments.push([stops[index - 1].latlng, stops[index].latlng]);
    }
  }
  return segments;
}

export function routePaths(stops, system = 'gcj02') {
  return stops.flatMap((stop, index) => {
    const previous = stops[index - 1];
    if (!previous?.latlng || !stop.latlng) return [];
    if (previous.latlng.every((value, index) => value === stop.latlng[index])) return [];
    const route = stop.route_from_previous;
    const parts = route?.from_id === previous.id ? (route.parts || []).map(part => ({
      kind: part.kind, points: (part.points || []).map(point => mapPoint(point, system)),
    })).filter(part => part.points.length > 1 && part.points.every(Boolean)) : [];
    return parts.length ? parts : [{kind: 'order', points: [previous.latlng, stop.latlng]}];
  });
}

export function routeMarkerGroups(days) {
  const groups = new Map();
  for (const day of days) for (const stop of day.stops) {
    if (!stop.latlng) continue;
    const key = stop.latlng.map(value => value.toFixed(6)).join(',');
    if (!groups.has(key)) groups.set(key, {key, latlng: stop.latlng, visits: [], name: stop.name, placeKind: stop.placeKind});
    const group = groups.get(key);
    group.visits.push({...stop, dayKey: day.key, dayIndex: day.index, color: day.color});
    const priority = {hotel: 4, station: 3, sight: 2, meal: 1, stop: 0};
    if (priority[stop.placeKind] > priority[group.placeKind]) { group.name = stop.name; group.placeKind = stop.placeKind; }
  }
  return [...groups.values()].map(group => {
    const dayCount = new Set(group.visits.map(visit => visit.dayKey)).size;
    const numbers = group.visits.map(visit => visit.number).join('/');
    return {...group, numbers: dayCount > 1 ? '↺' : numbers, dayCount};
  });
}

export function navigationUrl(stop) {
  if (!validPoint(stop.point)) return null;
  const mode = {walking: 'walk', transit: 'bus', driving: 'car'}[stop.travel_mode] || 'walk';
  return 'https://uri.amap.com/navigation?' + new URLSearchParams({
    to: stop.point.join(','), name: stop.name, mode, coordinate: 'gaode',
    src: 'hengxing_future', callnative: '0',
  });
}
