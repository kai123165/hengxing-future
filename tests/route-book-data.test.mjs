import {test} from 'node:test';
import assert from 'node:assert/strict';
import {mapPoint, navigationUrl, routeDays, routeSegments, routePaths, routeMarkerGroups, DAY_COLORS} from '../src/routeBookData.js';

test('full itinerary includes station and meals and breaks lines at unlocated stops', () => {
  const data = {days: [{date: '2026-12-03', index: 1, stops: [
    {id: 'train', kind: 'transit'},
    {id: 'a', kind: 'outdoor', point: [120.36, 36.06]},
    {id: 'meal', kind: 'lunch'},
    {id: 'b', kind: 'indoor', point: null},
    {id: 'c', kind: 'activity', point: [120.38, 36.08]},
    {id: 'd', kind: 'outdoor', point: [120.39, 36.09]},
  ]}]};
  const [day] = routeDays(data);
  assert.deepEqual(day.stops.map(s => s.id), ['train', 'a', 'meal', 'b', 'c', 'd']);
  assert.deepEqual(day.stops.map(s => s.number), [1, 2, 3, 4, 5, 6]);
  assert.equal(day.stops[3].latlng, null);
  assert.deepEqual(routeSegments(day.stops), [[day.stops[4].latlng, day.stops[5].latlng]]);
});

test('OSM points use WGS84 while navigation keeps original Gaode coordinates', () => {
  const point = [116.41024449916938, 39.91640428150164];
  const converted = mapPoint(point);
  assert.ok(Math.abs(converted[1] - 116.404) < .0001);
  assert.ok(Math.abs(converted[0] - 39.915) < .0001);
  assert.deepEqual(mapPoint(point, 'wgs84'), [point[1], point[0]]);
  for (const bad of [null, ['120', 36], [NaN, 36], [181, 36], [120, 90]]) assert.equal(mapPoint(bad), null);
  const url = new URL(navigationUrl({point, name: '故宫', travel_mode: 'transit'}));
  assert.equal(url.searchParams.get('to'), point.join(','));
  assert.equal(url.searchParams.get('mode'), 'bus');
  assert.equal(navigationUrl({point: null}), null);
});

test('legacy labels, per-day colors, and repeat activity ids remain distinct', () => {
  const days = routeDays({days: [1,2,3].map(index => ({index, date: `2026-12-0${index}`, stops: [
    {id: 'a', kind_label: '户外活动', point: null}, {id: 'b', kind_label: '午餐'},
  ]}))});
  assert.deepEqual(days.map(d => d.color), DAY_COLORS.slice(0, 3));
  assert.equal(new Set(days.flatMap(d => d.stops.map(s => s.key))).size, 6);
  assert.deepEqual(routeDays(null), []);
});

test('road geometry keeps bends and ferry segments, and rejects a mismatched predecessor', () => {
  const [day] = routeDays({coordinate_system: 'wgs84', days: [{stops: [
    {id: 'a', kind: 'outdoor', point: [118, 24]},
    {id: 'b', kind: 'outdoor', point: [118.03, 24.03], route_from_previous: {from_id: 'a', parts: [
      {kind: 'road', points: [[118, 24], [118.01, 24], [118.01, 24.01]]},
      {kind: 'ferry', points: [[118.01, 24.01], [118.03, 24.03]]},
    ]}},
  ]}]});
  const paths = routePaths(day.stops, 'wgs84');
  assert.deepEqual(paths.map(p => p.kind), ['road', 'ferry']);
  assert.deepEqual(paths[0].points, [[24, 118], [24, 118.01], [24.01, 118.01]]);
  day.stops[1].route_from_previous.from_id = 'another-sight';
  assert.deepEqual(routePaths(day.stops), [{kind: 'order', points: [day.stops[0].latlng, day.stops[1].latlng]}]);
});

test('repeated hotel visits and meals share a marker without losing event numbers', () => {
  const days=routeDays({days:[{index:1,date:'2026-12-04',stops:[
    {id:'station',name:'洛阳龙门站',kind:'transit',point:[112.46,34.59]},
    {id:'lunch',name:'四海宾馆',kind:'lunch',place_kind:'hotel',point:[112.43,34.68]},
    {id:'visit',name:'龙门石窟',kind:'outdoor',point:[112.48,34.55]},
    {id:'dinner',name:'龙门石窟',kind:'dinner',point:[112.48,34.55]},
    {id:'hotel',name:'四海宾馆',kind:'lodging',point:[112.43,34.68]},
  ]}]});
  const groups=routeMarkerGroups(days);
  assert.equal(groups.length,3);
  assert.equal(groups.find(g=>g.name==='四海宾馆').numbers,'2/5');
  assert.equal(groups.find(g=>g.name==='龙门石窟').numbers,'3/4');
  assert.equal(routePaths(days[0].stops).length,3);
  assert.equal(days[0].stops.length,5);
});
