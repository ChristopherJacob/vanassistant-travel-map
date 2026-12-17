const LEAFLET_VERSION = "1.9.4";
const MAX_TRIP_DURATION_MS = 180 * 24 * 60 * 60 * 1000;
const LEAFLET_CSS = new URL(`./leaflet-${LEAFLET_VERSION}.css`, import.meta.url).href;
const LEAFLET_JS = new URL(`./leaflet-${LEAFLET_VERSION}.js`, import.meta.url).href;

let leafletPromise;

function loadLeaflet() {
  if (window.L) return Promise.resolve(window.L);
  if (leafletPromise) return leafletPromise;

  leafletPromise = new Promise((resolve, reject) => {
    const existing = document.querySelector(`script[src="${LEAFLET_JS}"]`);
    const script = existing || document.createElement("script");
    script.addEventListener("load", () => resolve(window.L), { once: true });
    script.addEventListener("error", () => reject(new Error("Leaflet could not be loaded")), { once: true });
    if (!existing) {
      script.src = LEAFLET_JS;
      document.head.append(script);
    }
  });
  return leafletPromise;
}

function dateTimeParts(date, timeZone) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year:"numeric",
    month:"2-digit",
    day:"2-digit",
    hour:"2-digit",
    minute:"2-digit",
    second:"2-digit",
    hourCycle:"h23"
  }).formatToParts(date);
  return Object.fromEntries(parts.map((part) => [part.type, part.value]));
}

function localDateTime(date, timeZone) {
  const parts = dateTimeParts(date, timeZone);
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
}

function zonedDateTime(value, timeZone) {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(value);
  if (!match) return new Date(Number.NaN);
  const target = Date.UTC(...match.slice(1).map(Number).map((part, index) => index === 1 ? part - 1 : part));
  let instant = target;
  for (let index = 0; index < 2; index += 1) {
    const parts = dateTimeParts(new Date(instant), timeZone);
    const represented = Date.UTC(
      Number(parts.year),
      Number(parts.month) - 1,
      Number(parts.day),
      Number(parts.hour),
      Number(parts.minute),
      Number(parts.second)
    );
    instant += target - represented;
  }
  const result = new Date(instant);
  return localDateTime(result, timeZone) === value
    ? result
    : new Date(Number.NaN);
}

function miles(meters) {
  return `${(meters / 1609.344).toFixed(1)} miles`;
}

function formatDate(value, timeZone) {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone
  }).format(new Date(value));
}

const ROUTE_STATUS_LABELS = {
  pending: "Route not stored yet",
  partial: "Partial route",
  unavailable: "Route unavailable"
};

function safeFilename(value) {
  return value.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "trip";
}

export class TravelMapPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = undefined;
    this._trips = [];
    this._preview = undefined;
    this._previewSignature = undefined;
    this._busy = false;
    this._timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    this._map = undefined;
    this._routeLayer = undefined;
    this._updateComplete = Promise.resolve();
  }

  set hass(value) {
    const firstConnection = !this._hass;
    this._hass = value;
    this._timeZone = value?.config?.time_zone || this._timeZone;
    if (this.isConnected && firstConnection) {
      this._updateComplete = this._loadInitialData();
    }
  }

  get hass() {
    return this._hass;
  }

  get updateComplete() {
    return this._updateComplete;
  }

  connectedCallback() {
    this._render();
    if (this._hass) this._updateComplete = this._loadInitialData();
  }

  _render() {
    const end = new Date();
    const start = new Date(end.getTime() - 24 * 60 * 60 * 1000);
    this.shadowRoot.innerHTML = `
      <link rel="stylesheet" href="${LEAFLET_CSS}">
      <style>
        :host { display:block; min-height:100%; color:var(--primary-text-color,#202124); background:var(--primary-background-color,#f5f5f5); font-family:var(--paper-font-body1_-_font-family,system-ui,sans-serif); }
        * { box-sizing:border-box; }
        main { max-width:1200px; margin:0 auto; padding:24px; }
        h1 { margin:0 0 6px; font-size:28px; }
        .intro { margin:0 0 22px; color:var(--secondary-text-color,#666); }
        .grid { display:grid; grid-template-columns:minmax(280px,380px) 1fr; gap:20px; align-items:start; }
        .card { border-radius:12px; padding:20px; background:var(--card-background-color,#fff); box-shadow:var(--ha-card-box-shadow,0 2px 8px #0002); }
        h2 { margin:0 0 16px; font-size:20px; }
        label { display:block; margin:0 0 14px; font-size:13px; color:var(--secondary-text-color,#666); }
        input { display:block; width:100%; margin-top:6px; padding:10px 11px; border:1px solid var(--divider-color,#bbb); border-radius:6px; color:var(--primary-text-color,#202124); background:var(--card-background-color,#fff); font:inherit; }
        .actions { display:flex; gap:10px; margin-top:18px; }
        button,.download { border:0; border-radius:7px; padding:10px 15px; background:var(--primary-color,#03a9f4); color:var(--text-primary-color,#fff); font:600 14px inherit; cursor:pointer; text-decoration:none; }
        button.secondary { background:transparent; color:var(--primary-color,#03a9f4); border:1px solid var(--primary-color,#03a9f4); }
        button.danger { color:var(--error-color,#db4437); border-color:var(--error-color,#db4437); }
        button[disabled] { cursor:not-allowed; opacity:.45; }
        #map { height:480px; border-radius:9px; background:var(--secondary-background-color,#e5e5e5); overflow:hidden; }
        .map-placeholder { height:100%; display:grid; place-items:center; padding:24px; text-align:center; color:var(--secondary-text-color,#666); }
        .summary { display:flex; flex-wrap:wrap; gap:8px 18px; min-height:24px; margin:14px 0 0; color:var(--secondary-text-color,#666); }
        [role="alert"] { margin:0 0 16px; padding:10px 12px; border-radius:7px; background:color-mix(in srgb,var(--error-color,#db4437) 12%,transparent); color:var(--error-color,#b3261e); }
        [role="alert"]:empty { display:none; }
        .validation { min-height:18px; margin:10px 0 0; color:var(--error-color,#b3261e); font-size:13px; }
        .saved { margin-top:20px; }
        .trip { display:grid; grid-template-columns:1fr auto; gap:12px; padding:16px 0; border-top:1px solid var(--divider-color,#ddd); }
        .trip:first-of-type { border-top:0; }
        .trip h3 { margin:0 0 5px; font-size:16px; }
        .meta { color:var(--secondary-text-color,#666); font-size:13px; line-height:1.5; }
        .trip-actions { display:flex; flex-wrap:wrap; gap:7px; justify-content:flex-end; align-items:center; }
        .download { padding:7px 10px; font-size:12px; }
        .empty { color:var(--secondary-text-color,#666); }
        @media (max-width:800px) { main{padding:16px}.grid{grid-template-columns:1fr}#map{height:400px}.trip{grid-template-columns:1fr}.trip-actions{justify-content:flex-start} }
      </style>
      <main>
        <h1>Travel Map</h1>
        <p class="intro">Turn recorded van locations into named journeys and downloadable maps.</p>
        <div role="alert" aria-live="polite"></div>
        <div class="grid">
          <section class="card">
            <h2>Create a trip</h2>
            <form>
              <label>Trip name<input name="name" maxlength="80" autocomplete="off" placeholder="Blue Ridge Parkway"></label>
              <label>Location entity<input name="entity_id" value="zone.home" autocapitalize="none" spellcheck="false"></label>
              <label>Start date and time<input name="start" type="datetime-local" value="${localDateTime(start, this._timeZone)}"></label>
              <label>End date and time<input name="end" type="datetime-local" value="${localDateTime(end, this._timeZone)}"></label>
              <div class="actions">
                <button type="button" class="secondary" data-testid="preview" disabled>Preview</button>
                <button type="button" data-testid="save" disabled>Save trip</button>
              </div>
              <p class="validation" aria-live="polite"></p>
            </form>
          </section>
          <section class="card">
            <h2>Route preview</h2>
            <div id="map"><div class="map-placeholder">Choose a name and date range, then preview your recorded route.</div></div>
            <div class="summary" aria-live="polite"></div>
          </section>
        </div>
        <section class="card saved">
          <h2>Saved trips</h2>
          <div class="trip-list"><p class="empty">No saved trips yet.</p></div>
        </section>
      </main>`;

    this.shadowRoot.querySelector("form").addEventListener("input", () => this._formChanged());
    this.shadowRoot.querySelector('[data-testid="preview"]').addEventListener("click", () => this._previewTrip());
    this.shadowRoot.querySelector('[data-testid="save"]').addEventListener("click", () => this._saveTrip());
    this.shadowRoot.querySelector(".trip-list").addEventListener("click", (event) => this._handleTripAction(event));
    this._syncButtons();
  }

  async _loadInitialData() {
    if (!this._hass) return;
    try {
      const [trips, configuration] = await Promise.all([
        this._hass.callWS({ type: "travel_map/list_trips" }),
        this._hass.callWS({ type: "travel_map/get_config" })
      ]);
      this._trips = trips;
      const now = new Date();
      this.shadowRoot.querySelector('[name="start"]').value = localDateTime(
        new Date(now.getTime() - 24 * 60 * 60 * 1000),
        this._timeZone
      );
      this.shadowRoot.querySelector('[name="end"]').value = localDateTime(now, this._timeZone);
      const entity = this.shadowRoot.querySelector('[name="entity_id"]');
      if (configuration?.entity_id) entity.value = configuration.entity_id;
      this._renderTrips();
      this._syncButtons();
    } catch (error) {
      this._showError(error);
    }
  }

  _formValues() {
    const get = (name) => this.shadowRoot.querySelector(`[name="${name}"]`).value.trim();
    const start = zonedDateTime(get("start"), this._timeZone);
    const end = zonedDateTime(get("end"), this._timeZone);
    return { name:get("name"), entity_id:get("entity_id").toLowerCase(), start, end };
  }

  _formMessage() {
    const values = this._formValues();
    return {
      name: values.name,
      entity_id: values.entity_id,
      start: values.start.toISOString(),
      end: values.end.toISOString()
    };
  }

  _isFormValid() {
    const { name, entity_id, start, end } = this._formValues();
    return Boolean(name && entity_id.includes(".") && !Number.isNaN(start.valueOf()) && !Number.isNaN(end.valueOf()) && end > start && end - start <= MAX_TRIP_DURATION_MS);
  }

  _signature() {
    if (!this._isFormValid()) return undefined;
    return JSON.stringify(this._formMessage());
  }

  _formChanged() {
    if (this._previewSignature !== this._signature()) {
      this._preview = undefined;
      this._previewSignature = undefined;
      this.shadowRoot.querySelector(".summary").textContent = "Preview again to save changed trip details.";
    }
    this._renderValidation();
    this._clearError();
    this._syncButtons();
  }

  _renderValidation() {
    const { start, end } = this._formValues();
    const startValue = this.shadowRoot.querySelector('[name="start"]').value;
    const endValue = this.shadowRoot.querySelector('[name="end"]').value;
    let message = "";
    if ((startValue && Number.isNaN(start.valueOf())) || (endValue && Number.isNaN(end.valueOf()))) {
      message = `Choose valid local times for ${this._timeZone}.`;
    } else if (!Number.isNaN(start.valueOf()) && !Number.isNaN(end.valueOf())) {
      if (end <= start) message = "End time must be after start time.";
      else if (end - start > MAX_TRIP_DURATION_MS) message = "Trips may span at most 180 days.";
    }
    this.shadowRoot.querySelector(".validation").textContent = message;
  }

  _syncButtons() {
    const valid = this._isFormValid();
    const previewButton = this.shadowRoot.querySelector('[data-testid="preview"]');
    const saveButton = this.shadowRoot.querySelector('[data-testid="save"]');
    previewButton.toggleAttribute("disabled", !valid || this._busy);
    saveButton.toggleAttribute("disabled", !valid || !this._preview || this._previewSignature !== this._signature() || this._busy);
  }

  async _previewTrip() {
    if (!this._isFormValid() || this._busy) return;
    this._setBusy(true);
    this._clearError();
    try {
      const result = await this._hass.callWS({ type:"travel_map/preview_trip", ...this._formMessage() });
      this._preview = result;
      this._previewSignature = this._signature();
      this._renderSummary(result);
      await this._drawRoute(result.points);
      this.dispatchEvent(new CustomEvent("travel-map-previewed", { bubbles:true, composed:true }));
    } catch (error) {
      this._preview = undefined;
      this._previewSignature = undefined;
      this._showError(error);
    } finally {
      this._setBusy(false);
    }
  }

  async _saveTrip() {
    if (!this._preview || this._previewSignature !== this._signature() || this._busy) return;
    this._setBusy(true);
    this._clearError();
    try {
      const trip = await this._hass.callWS({ type:"travel_map/save_trip", ...this._formMessage() });
      this._trips = [trip, ...this._trips];
      this._renderTrips();
      this.shadowRoot.querySelector('[name="name"]').value = "";
      this._preview = undefined;
      this._previewSignature = undefined;
      this.shadowRoot.querySelector(".summary").textContent = `Saved ${trip.name}. Download it below.`;
    } catch (error) {
      this._showError(error);
    } finally {
      this._setBusy(false);
    }
  }

  async _handleTripAction(event) {
    const download = event.target.closest("a.download");
    if (download) {
      event.preventDefault();
      await this._downloadTrip(download);
      return;
    }
    const open = event.target.closest("button[data-open-id]");
    if (open) {
      const trip = this._trips.find((item) => item.id === open.dataset.openId);
      if (trip) await this._openTrip(trip);
      return;
    }
    const button = event.target.closest("button[data-trip-id]");
    if (!button || this._busy) return;
    const trip = this._trips.find((item) => item.id === button.dataset.tripId);
    if (!trip || !window.confirm(`Delete “${trip.name}”? Its saved route will be permanently deleted and may be the only copy.`)) return;
    this._setBusy(true);
    try {
      await this._hass.callWS({ type:"travel_map/delete_trip", trip_id:trip.id });
      this._trips = this._trips.filter((item) => item.id !== trip.id);
      this._renderTrips();
    } catch (error) {
      this._showError(error);
    } finally {
      this._setBusy(false);
    }
  }

  async _openTrip(trip) {
    if (this._busy) return;
    this._setBusy(true);
    this._clearError();
    try {
      const { trip:saved, route } = await this._hass.callWS({ type:"travel_map/get_trip", trip_id:trip.id });
      this._trips = this._trips.map((item) => item.id === saved.id ? saved : item);
      this._renderTrips();
      this.shadowRoot.querySelector('[name="name"]').value = saved.name;
      this.shadowRoot.querySelector('[name="entity_id"]').value = saved.entity_id;
      this.shadowRoot.querySelector('[name="start"]').value = localDateTime(new Date(saved.start), this._timeZone);
      this.shadowRoot.querySelector('[name="end"]').value = localDateTime(new Date(saved.end), this._timeZone);
      this._preview = undefined;
      this._previewSignature = undefined;
      this._renderValidation();
      this._renderSummary(route, ROUTE_STATUS_LABELS[saved.route_status]);
      await this._drawRoute(route.points);
      this.dispatchEvent(new CustomEvent("travel-map-opened", { bubbles:true, composed:true }));
    } catch (error) {
      this._showError(error);
    } finally {
      this._setBusy(false);
    }
  }

  async _downloadTrip(link) {
    if (this._busy) return;
    const auth = this._hass?.auth;
    if (!auth?.accessToken) {
      this._showError("Home Assistant did not provide an API token for this download.");
      return;
    }
    this._setBusy(true);
    this._clearError();
    try {
      let refreshed = false;
      if (auth.expired && typeof auth.refreshAccessToken === "function") {
        await auth.refreshAccessToken();
        refreshed = true;
      }
      const fetchExport = () => fetch(link.href, {
        headers: { Authorization:`Bearer ${auth.accessToken}` }
      });
      let response = await fetchExport();
      if (response.status === 401 && !refreshed && typeof auth.refreshAccessToken === "function") {
        await auth.refreshAccessToken();
        response = await fetchExport();
      }
      if (!response.ok) throw new Error(await response.text() || `Export failed (${response.status})`);
      const objectUrl = URL.createObjectURL(await response.blob());
      const temporary = document.createElement("a");
      temporary.href = objectUrl;
      temporary.download = link.dataset.filename;
      temporary.click();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 0);
    } catch (error) {
      this._showError(error);
    } finally {
      this._setBusy(false);
    }
  }

  _setBusy(value) {
    this._busy = value;
    this._syncButtons();
  }

  _renderSummary(result, note) {
    const summary = this.shadowRoot.querySelector(".summary");
    summary.replaceChildren();
    const values = [miles(result.distance_meters), `${result.raw_point_count.toLocaleString()} recorded points`];
    if (result.skipped_point_count) values.push(`${result.skipped_point_count.toLocaleString()} invalid points skipped`);
    if (note) values.push(note);
    for (const value of values) {
      const span = document.createElement("span");
      span.textContent = value;
      summary.append(span);
    }
  }

  async _drawRoute(points) {
    const mapElement = this.shadowRoot.querySelector("#map");
    try {
      mapElement.replaceChildren();
      const L = await loadLeaflet();
      if (!this._map) this._map = L.map(mapElement);
      if (this._routeLayer) this._routeLayer.remove();
      const coordinates = points.map((point) => [point.latitude, point.longitude]);
      const group = L.featureGroup([
        L.polyline(coordinates, { color:"#e76f51", weight:5 }),
        L.circleMarker(coordinates[0], { radius:8, color:"#fff", weight:2, fillColor:"#2a9d8f", fillOpacity:1 }).bindTooltip("Start"),
        L.circleMarker(coordinates.at(-1), { radius:8, color:"#fff", weight:2, fillColor:"#d62828", fillOpacity:1 }).bindTooltip("Finish")
      ]).addTo(this._map);
      this._routeLayer = group;
      if (!this._tileLayer) this._tileLayer = (await this._createTileLayer(L)).addTo(this._map);
      else await this._refreshTileToken();
      this._map.fitBounds(group.getBounds(), { padding:[30,30] });
      setTimeout(() => this._map.invalidateSize(), 0);
    } catch {
      mapElement.innerHTML = '<div class="map-placeholder">The route is ready, but the internet map tiles could not be loaded.</div>';
    }
  }

  // OpenStreetMap blocks browser requests without a Referer, and Home Assistant
  // pages send none. Prefer Home Assistant's own tile proxy, which identifies
  // itself properly; versions without it must send this page's origin instead.
  async _createTileLayer(L) {
    const options = { maxZoom:19, attribution:"&copy; OpenStreetMap contributors" };
    const token = await this._fetchTileToken();
    if (!token) {
      return L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        ...options,
        referrerPolicy:"strict-origin-when-cross-origin"
      });
    }
    const layer = L.tileLayer("/api/map_tiles/raster/{z}/{x}/{y}.png?token={token}", { ...options, token });
    // Tokens expire within an hour, so renew when a long-open map is refused.
    layer.on("tileerror", () => this._refreshTileToken());
    return layer;
  }

  async _fetchTileToken() {
    try {
      return (await this._hass.callWS({ type:"map_tiles/access_token" }))?.token;
    } catch {
      return undefined;
    }
  }

  async _refreshTileToken() {
    const layer = this._tileLayer;
    if (!layer?.options.token || this._refreshingTileToken) return;
    this._refreshingTileToken = true;
    const token = await this._fetchTileToken();
    this._refreshingTileToken = false;
    if (!token || token === layer.options.token) return;
    layer.options.token = token;
    layer.redraw();
  }

  _renderTrips() {
    const list = this.shadowRoot.querySelector(".trip-list");
    list.replaceChildren();
    if (!this._trips.length) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "No saved trips yet.";
      list.append(empty);
      return;
    }
    for (const trip of this._trips) {
      const row = document.createElement("article");
      row.className = "trip";
      const details = document.createElement("div");
      const title = document.createElement("h3");
      title.textContent = trip.name;
      const metadata = document.createElement("div");
      metadata.className = "meta";
      metadata.textContent = `${formatDate(trip.start, this._timeZone)} – ${formatDate(trip.end, this._timeZone)} · ${miles(trip.distance_meters)} · ${trip.point_count.toLocaleString()} points`;
      const status = ROUTE_STATUS_LABELS[trip.route_status];
      if (status) metadata.textContent += ` · ${status}`;
      details.append(title, metadata);
      const actions = document.createElement("div");
      actions.className = "trip-actions";
      const open = document.createElement("button");
      open.type = "button";
      open.className = "secondary";
      open.dataset.openId = trip.id;
      open.textContent = "Open";
      actions.append(open);
      for (const format of ["html", "png", "pdf"]) {
        const link = document.createElement("a");
        link.className = "download";
        link.href = `/api/travel_map/export/${encodeURIComponent(trip.id)}/${format}`;
        link.dataset.filename = `${safeFilename(trip.name)}.${format}`;
        link.textContent = format.toUpperCase();
        actions.append(link);
      }
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "secondary danger";
      remove.dataset.tripId = trip.id;
      remove.textContent = "Delete";
      actions.append(remove);
      row.append(details, actions);
      list.append(row);
    }
  }

  _showError(error) {
    this.shadowRoot.querySelector('[role="alert"]').textContent = error?.message || "Travel Map could not complete that request.";
  }

  _clearError() {
    this.shadowRoot.querySelector('[role="alert"]').textContent = "";
  }
}

if (!customElements.get("travel-map-panel")) {
  customElements.define("travel-map-panel", TravelMapPanel);
}
