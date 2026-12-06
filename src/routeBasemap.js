import L from 'leaflet';
import {Map as VectorMap, setWorkerUrl} from 'maplibre-gl';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
import {routeMapStyle} from './routeMapStyle';
import 'maplibre-gl/dist/maplibre-gl.css';

setWorkerUrl(workerUrl);

const TravelBasemap = L.Layer.extend({
  options: {attribution: routeMapStyle.sources.travel.attribution},
  initialize(onError) { this.onError = onError; },
  onAdd(map) {
    this.host = L.DomUtil.create('div', 'route-book-vector-layer', map.getContainer());
    this.gl = new VectorMap({container: this.host, style: routeMapStyle, interactive: false,
      center: [map.getCenter().lng, map.getCenter().lat], zoom: map.getZoom() - 1,
      attributionControl: false, renderWorldCopies: false,
      localIdeographFontFamily: 'Microsoft YaHei, PingFang SC, sans-serif'});
    this.gl.on('error', this.onError);
    this.gl.on('idle', () => {
      if (this.gl?.getSource('travel') && this.gl.isSourceLoaded('travel') && this.gl.areTilesLoaded()) map.getContainer().dataset.basemapReady = 'true';
    });
  },
  getEvents() { return {move: this.sync, resize: this.resize}; },
  sync() {
    delete this._map.getContainer().dataset.basemapReady;
    const center = this._map.getCenter();
    this.gl.jumpTo({center: [center.lng, center.lat], zoom: this._map.getZoom() - 1});
  },
  resize() { this.gl.resize(); this.sync(); },
  onRemove() { this.gl?.remove(); this.gl = null; this.host?.remove(); },
});

export function addRouteBasemap(map, container, onError) {
  const vector = new TravelBasemap(onError);
  try {
    vector.addTo(map);
    container.dataset.basemap = 'vector';
    return vector;
  } catch {
    if (map.hasLayer(vector)) map.removeLayer(vector);
    // Keep the reader usable on devices without WebGL support.
    container.dataset.basemap = 'raster';
    const layer = L.tileLayer('https://basemaps.cartocdn.com/rastertiles/voyager_nolabels/{z}/{x}/{y}.png', {
      attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> · © <a href="https://carto.com/attributions">CARTO</a>', maxZoom: 19,
    }).addTo(map);
    layer.on('tileerror', onError);
    layer.on('load', () => { container.dataset.basemapReady = 'true'; });
    return layer;
  }
}
