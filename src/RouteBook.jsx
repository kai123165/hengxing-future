import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import L from 'leaflet';
import {BedDouble, CarFront, ChevronDown, Compass, Footprints, Landmark, LocateFixed, LoaderCircle, MapPin, Navigation, RotateCw, TrainFront, Utensils} from 'lucide-react';
import {navigationUrl, routeDays, routePaths, routeMarkerGroups} from './routeBookData';
import {placeIcon} from './routePlaceIcons';
import {addRouteBasemap} from './routeBasemap';
import {addDirectionArrows, arrangeStopLabels} from './routeMapOverlays';
import {api} from './services/api';
import 'leaflet/dist/leaflet.css';
import './route-book.css';

const modes = {
  walking: [Footprints, '步行'], driving: [CarFront, '驾车'], transit: [TrainFront, '公共交通'],
};
const placeTypes = {station: [TrainFront, '车站'], hotel: [BedDouble, '住宿'], meal: [Utensils, '用餐'], sight: [Landmark, '游览'], driving: [CarFront, '自驾'], stop: [MapPin, '安排']};
const eventLabels = {breakfast: '早餐', lunch: '午餐', dinner: '晚餐', lodging: '住宿 / 休息', arrival: '出站', departure: '返程', day_start: '出发'};

const pendingLocations = new Map();
function resolveLocations(planId) {
  if (!pendingLocations.has(planId)) {
    const request = api('/plans/'+planId+'/route-map/resolve', undefined, 'POST')
      .finally(() => pendingLocations.delete(planId));
    pendingLocations.set(planId, request);
  }
  return pendingLocations.get(planId);
}

function StreetMap({days, selectedKey, onSelect, reducedMotion, coordinateSystem}) {
  const container = useRef(null);
  const map = useRef(null);
  const markers = useRef(new Map());
  const fittedPoints = useRef([]);
  const selection = useRef(selectedKey);
  selection.current = selectedKey;
  const [tileError, setTileError] = useState(false);
  const located = days.flatMap(day => day.stops).filter(stop => stop.latlng);
  const hasPoints = located.length > 0;

  useEffect(() => {
    if (!hasPoints) return;
    const instance = L.map(container.current, {
      zoomControl: false, scrollWheelZoom: false, minZoom: 3, maxZoom: 19,
      fadeAnimation: false, zoomAnimation: false,
    }).setView(located[0].latlng, 12);
    map.current = instance;
    instance.attributionControl.setPrefix(false);
    L.control.zoom({position: 'bottomright', zoomInTitle: '放大地图', zoomOutTitle: '缩小地图'}).addTo(instance);
    setTileError(false);
    addRouteBasemap(instance, container.current, () => setTileError(true));
    const resize = new ResizeObserver(() => {
      instance.invalidateSize({pan: false});
      const points = fittedPoints.current;
      if (points.length) instance.fitBounds(L.latLngBounds(points).pad(.18), {maxZoom: 14, animate: false});
    });
    resize.observe(container.current);
    return () => {
      resize.disconnect();
      instance.stop();
      instance.remove();
      map.current = null;
    };
  }, [hasPoints, reducedMotion]);

  useEffect(() => {
    const instance = map.current;
    if (!instance) return;
    const layer = L.layerGroup().addTo(instance);
    const arrows = L.layerGroup().addTo(instance);
    markers.current.clear();
    const points = [];
    const routes = [];
    for (const day of days) {
      for (const path of routePaths(day.stops, coordinateSystem)) {
        points.push(...path.points);
        routes.push({...path, color: day.color});
        L.polyline(path.points, {color: 'white', weight: 8, opacity: .95, interactive: false}).addTo(layer);
        L.polyline(path.points, {
          color: day.color, weight: 4.5, opacity: .98, dashArray: path.kind === 'road' || path.kind === 'transit' ? null : '7 6', interactive: false,
          className: 'route-book-order-line route-book-line-'+path.kind,
        }).addTo(layer);
      }
    }
    for (const group of routeMarkerGroups(days)) {
        const first = group.visits[0];
        points.push(group.latlng);
        const badge = document.createElement('div');
        badge.className = 'route-book-pin'+(group.visits.length > 1 ? ' is-group' : '');
        badge.style.setProperty('--day-color', first.color);
        badge.dataset.originalColor = first.color;
        const number = document.createElement('b');
        number.textContent = group.numbers;
        number.dataset.originalNumbers = group.numbers;
        const label = document.createElement('span');
        label.append(placeIcon(group.placeKind), document.createTextNode(group.name));
        if (group.visits.length > 1) {
          const caption = document.createElement('small');
          caption.textContent = group.dayCount > 1 ? '多日到访 · 点击切换安排' : [...new Set(group.visits.map(visit => visit.kind === 'lodging' && /返回|回到/.test(visit.displayTitle) ? '返回住宿' : eventLabels[visit.event_kind || visit.kind] || '游览'))].join(' · ');
          label.append(caption);
        }
        badge.append(number, label);
        badge.dataset.labelSide = first.number % 2 === 0 ? 'left' : 'right';
        const title = group.visits.map(visit => `第${visit.dayIndex}天 第${visit.number}项 ${visit.displayTitle}`).join('；');
        const marker = L.marker(group.latlng, {
          icon: L.divIcon({html: badge, className: 'route-book-marker', iconSize: [32, 32], iconAnchor: [16, 16]}),
          title, alt: title,
          keyboard: true,
        }).on('click', () => {
          const current = group.visits.findIndex(visit => visit.key === selection.current);
          const visit = group.visits[(current + 1) % group.visits.length];
          onSelect(visit.dayKey, visit.key);
        });
        marker.addTo(layer);
        for (const visit of group.visits) markers.current.set(visit.key, marker);
        marker.getElement().dataset.stopKeys = group.visits.map(visit => visit.key).join('|');
    }
    fittedPoints.current = points;
    if (points.length) instance.fitBounds(L.latLngBounds(points).pad(.23), {maxZoom: 14, animate: false});
    function drawArrows() {
      arrows.clearLayers();
      for (const path of routes) addDirectionArrows(instance, arrows, path.points, path.color);
      arrangeStopLabels(markers.current);
    }
    drawArrows();
    instance.on('zoomend', drawArrows);
    const arrange = () => arrangeStopLabels(markers.current);
    instance.on('moveend route-selection', arrange);
    return () => { instance.off('zoomend', drawArrows); instance.off('moveend route-selection', arrange); arrows.remove(); layer.remove(); markers.current.clear(); };
  }, [days, onSelect, hasPoints, reducedMotion, coordinateSystem]);

  useEffect(() => {
    const instance = map.current;
    const selected = markers.current.get(selectedKey);
    const selectedStop = days.flatMap(day => day.stops.map(stop => ({...stop, color: day.color}))).find(stop => stop.key === selectedKey);
    for (const marker of new Set(markers.current.values())) {
      const active = marker === selected;
      const element = marker.getElement(), badge = element?.querySelector('.route-book-pin'), number = badge?.querySelector('b');
      element?.classList.toggle('is-selected', active);
      marker.setZIndexOffset(active ? 1000 : 0);
      if (number) number.textContent = active ? selectedStop.number : number.dataset.originalNumbers;
      if (badge) badge.style.setProperty('--day-color', active ? selectedStop.color : badge.dataset.originalColor);
    }
    if (instance && selected) instance.panTo(selected.getLatLng(), {animate: !reducedMotion});
    instance?.fire('route-selection');
  }, [selectedKey, days, reducedMotion]);

  function fit() {
    if (map.current && fittedPoints.current.length) {
      map.current.fitBounds(L.latLngBounds(fittedPoints.current).pad(.23), {maxZoom: 14, animate: !reducedMotion});
    }
  }

  return <div className="route-book-map-panel">
    {hasPoints ? <div ref={container} className="route-book-map" role="region" aria-label="完整行程地图"/> :
      <div className="route-book-map-empty"><MapPin size={34}/><h3>地点坐标待补充</h3><p>右侧可查看已保存的完整行程。</p></div>}
    {hasPoints && <button className="route-book-fit" onClick={fit}><LocateFixed size={16}/>查看全程</button>}
    {tileError && <p className="route-book-map-warning" role="status">街道底图暂时加载失败，仍可查看已定位站点与顺序线。</p>}
    <div className="route-book-map-key">{days.map(day => <span key={day.key}><i style={{background: day.color}}/>第{day.index}天</span>)}<div className="route-book-place-key">{['station','hotel','meal','sight'].map(kind => {const [Icon, text] = placeTypes[kind];return <span key={kind}><Icon size={13}/>{text}</span>;})}</div></div>
    <div className="route-book-map-note">实线参考路线 · 虚线轮渡或顺序示意 · 重复地点合并编号</div>
  </div>;
}

export default function RouteBook({data, planId, reducedMotion = false}) {
  const [mapData, setMapData] = useState(data);
  const [locating, setLocating] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!planId || !routeDays(data).some(day => day.stops.some((stop, index) => !stop.latlng || index > 0 && !stop.route_from_previous))) return;
    let active = true;
    setLocating(true);
    resolveLocations(planId)
      .then(result => { if (active && Array.isArray(result.map_data?.days)) setMapData(result.map_data); })
      .catch(() => {}) // The saved itinerary remains readable if the map service is unavailable.
      .finally(() => { if (active) setLocating(false); });
    return () => { active = false; };
  }, [data, planId, attempt]);
  const [systemReducedMotion, setSystemReducedMotion] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  useEffect(() => {
    const query = window.matchMedia('(prefers-reduced-motion: reduce)');
    const update = () => setSystemReducedMotion(query.matches);
    query.addEventListener('change', update);
    return () => query.removeEventListener('change', update);
  }, []);
  reducedMotion = reducedMotion || systemReducedMotion;
  const days = useMemo(() => routeDays(mapData), [mapData]);
  const [dayFilter, setDayFilter] = useState('all');
  const [expanded, setExpanded] = useState(days.find(day => day.stops.length)?.key || days[0]?.key);
  const [selectedKey, setSelectedKey] = useState(null);
  const list = useRef(null);
  const visibleDays = useMemo(() => dayFilter === 'all' ? days : days.filter(day => day.key === dayFilter), [days, dayFilter]);
  const allStops = days.flatMap(day => day.stops);
  const locatedCount = allStops.filter(stop => stop.latlng).length;
  const selected = allStops.find(stop => stop.key === selectedKey);
  const select = useCallback((dayKey, stopKey) => {
    setExpanded(dayKey);
    setSelectedKey(stopKey);
  }, []);

  useEffect(() => {
    if (!selectedKey || !list.current) return;
    const item = [...list.current.querySelectorAll('[data-stop-key]')].find(node => node.dataset.stopKey === selectedKey);
    if (!item) return;
    const panel = list.current;
    const top = item.getBoundingClientRect().top - panel.getBoundingClientRect().top + panel.scrollTop;
    if (top < panel.scrollTop || top + item.offsetHeight > panel.scrollTop + panel.clientHeight) {
      panel.scrollTo({top: Math.max(0, top - 75), behavior: reducedMotion ? 'instant' : 'smooth'});
    }
  }, [selectedKey, expanded, reducedMotion]);

  function filter(key) {
    setDayFilter(key);
    setSelectedKey(null);
    setExpanded(key === 'all' ? days.find(day => day.stops.length)?.key || days[0]?.key : key);
  }

  const navigate = selected && navigationUrl(selected);
  return <section className="route-book" aria-label="路线式路书">
    <header className="route-book-heading">
      <span className="route-book-compass"><Compass size={26}/></span>
      <div><h1>{data?.destination || '旅行'} · 全程路线式路书</h1><p>从出站开始，串起每天的完整行程</p></div>
      <span className="route-book-count">{locating && locatedCount === allStops.length && <><LoaderCircle size={14} className="route-book-loading"/>正在完善路线 · </>}{days.length}天 · {allStops.length}项安排</span>
    </header>
    <div className="route-book-tabs" role="group" aria-label="路线日期">
      <button aria-pressed={dayFilter === 'all'} onClick={() => filter('all')}>全部行程</button>
      {days.map(day => <button key={day.key} style={{'--day-color': day.color}} aria-pressed={dayFilter === day.key} onClick={() => filter(day.key)}>第{day.index}天</button>)}
    </div>
    {locatedCount < allStops.length && <div className="route-book-location-status" role="status">
      {locating ? <><LoaderCircle size={15} className="route-book-loading"/>正在补全行程地点，路线会自动更新…</> :
        <><MapPin size={15}/>已定位 {locatedCount}/{allStops.length} 项安排，剩余地点待确认。{planId && <button onClick={() => setAttempt(value => value + 1)}><RotateCw size={13}/>重新定位</button>}</>}
    </div>}
    <div className="route-book-layout">
      <StreetMap days={visibleDays} selectedKey={selectedKey} onSelect={select} reducedMotion={reducedMotion} coordinateSystem={mapData?.coordinate_system || 'gcj02'}/>
      <aside className="route-book-itinerary" ref={list} aria-label="完整行程">
        <div className="route-book-list-title"><h2>{dayFilter === 'all' ? '完整行程' : '当日完整行程'}</h2><small>{visibleDays.reduce((sum, day) => sum + day.stops.length, 0)}项安排</small></div>
        {mapData?.partial && <p className="route-book-notice">部分安排待落实，以下为已保存的行程。</p>}
        {!days.length && <p className="route-book-notice">这份旧路书暂无路线数据，可切换到完整版阅读。</p>}
        {visibleDays.map(day => <section key={day.key} className="route-book-day" style={{'--day-color': day.color}}>
          <button className="route-book-day-heading" aria-expanded={expanded === day.key} onClick={() => setExpanded(expanded === day.key ? null : day.key)}>
            <i/><span><b>第{day.index}天 · {day.theme || '景点游览'}</b><small>{day.date}</small></span><ChevronDown size={17}/>
          </button>
          {expanded === day.key && day.travel_context?.map(context => <div className="route-book-travel-context" key={context.id}><TrainFront size={14}/><span>{context.title}<small>{context.time}</small></span></div>)}
          {expanded === day.key ? <div className="route-book-stops">
            {!day.stops.length && <p className="route-book-notice">当天暂无目的地内的地点安排，交通信息见上方或详细路书。</p>}
            {day.stops.map(stop => {
              const road = stop.route_from_previous;
              const previous = day.stops[stop.number - 2];
              const samePlace = previous?.latlng && stop.latlng && previous.latlng.every((value, index) => value === stop.latlng[index]);
              const transferMinutes = stop.transfer_minutes ?? (road?.duration_seconds != null ? Math.ceil(road.duration_seconds / 60) : null);
              const [TravelIcon, travelLabel] = modes[road?.mode || stop.travel_mode] || [MapPin, '接驳'];
              const [PlaceIcon, typeLabel] = placeTypes[stop.placeKind] || placeTypes.stop;
              return <div key={stop.key} className="route-book-stop" data-stop-key={stop.key}>
                <button className={'route-book-stop-button'+(selectedKey === stop.key ? ' active' : '')} aria-pressed={selectedKey === stop.key} onClick={() => select(day.key, stop.key)}>
                  <span className="route-book-stop-number">{stop.number}</span>
                  <span><b>{stop.displayTitle}</b><small>{stop.time || '时段待确认'}</small><small className="route-book-stop-place"><PlaceIcon size={12}/>{stop.displayTitle !== stop.name ? stop.name : typeLabel}</small>{stop.location_scope === 'area' && <em>附近用餐 · 餐馆未指定</em>}{!stop.latlng && <em>位置待确认</em>}</span>
                  {selectedKey === stop.key && <span className="route-book-selected">第{stop.number}项</span>}
                </button>
                {selectedKey === stop.key && <div className="route-book-stop-detail">
                  {stop.note && <p>{stop.note}</p>}
                  {navigate && <a href={navigate} target="_blank" rel="noreferrer"><Navigation size={14}/>打开导航</a>}
                </div>}
                {stop.related_actions?.map(action => <div className="route-book-related-action" key={action.id}><BedDouble size={12}/><span>{action.time} · {action.title}</span></div>)}
                {!samePlace && transferMinutes != null && <div className="route-book-transfer"><TravelIcon size={13}/>{road ? '从上一地点到达' : '到达本活动'} · {travelLabel}约{transferMinutes}分钟</div>}
              </div>;
            })}
          </div> : <p className="route-book-day-summary">{day.stops.map(stop => stop.displayTitle).join(' → ') || '当天以交通安排为主'}</p>}
        </section>)}
      </aside>
    </div>
  </section>;
}
