import { expect, fixture, html, oneEvent } from "@open-wc/testing";

import "../../custom_components/travel_map/frontend/travel-map-panel.js";

const nextFrame = () => new Promise((resolve) => requestAnimationFrame(resolve));

describe("Travel Map panel", () => {
  it("keeps preview and save disabled until the trip form is valid", async () => {
    const panel = await fixture(html`<travel-map-panel></travel-map-panel>`);
    panel.hass = { callWS: async () => [] };
    await panel.updateComplete;

    expect(panel.shadowRoot.querySelector('[data-testid="preview"]')).to.have
      .attribute("disabled");
    expect(panel.shadowRoot.querySelector('[data-testid="save"]')).to.have
      .attribute("disabled");
  });

  it("previews a valid date range through the Home Assistant websocket", async () => {
    const calls = [];
    const panel = await fixture(html`<travel-map-panel></travel-map-panel>`);
    panel.hass = {
      callWS: async (message) => {
        calls.push(message);
        if (message.type === "travel_map/list_trips") return [];
        return {
          points: [
            { latitude: 35, longitude: -82, timestamp: "2026-08-01T12:00:00Z" },
            { latitude: 36, longitude: -83, timestamp: "2026-08-01T13:00:00Z" }
          ],
          raw_point_count: 2,
          rendered_point_count: 2,
          skipped_point_count: 0,
          distance_meters: 16093.44
        };
      }
    };
    await panel.updateComplete;

    panel.shadowRoot.querySelector('[name="name"]').value = "Blue Ridge";
    panel.shadowRoot.querySelector('[name="entity_id"]').value = "zone.home";
    panel.shadowRoot.querySelector('[name="start"]').value = "2026-08-01T12:00";
    panel.shadowRoot.querySelector('[name="end"]').value = "2026-08-01T13:00";
    panel.shadowRoot.querySelector("form").dispatchEvent(new Event("input", { bubbles: true }));
    await nextFrame();

    const preview = panel.shadowRoot.querySelector('[data-testid="preview"]');
    expect(preview).not.to.have.attribute("disabled");
    setTimeout(() => preview.click());
    await oneEvent(panel, "travel-map-previewed");

    expect(
      panel.shadowRoot.querySelector('link[rel="stylesheet"][href*="leaflet-1.9.4.css"]')
    ).to.exist;
    expect(panel.shadowRoot.querySelector(".map-placeholder")).not.to.exist;
    const previewCall = calls.find(({ type }) => type === "travel_map/preview_trip");
    expect(previewCall.start).to.match(/2026-08-01T/);
    expect(panel.shadowRoot.querySelector('[data-testid="save"]')).not.to.have
      .attribute("disabled");
    expect(panel.shadowRoot.querySelector(".summary").textContent).to.contain(
      "10.0 miles"
    );
  });

  it("uses the configured entity and renders all export formats", async () => {
    const trip = {
      id: "trip-123",
      name: "Blue Ridge / 2026",
      entity_id: "device_tracker.van",
      start: "2026-08-01T12:00:00Z",
      end: "2026-08-01T13:00:00Z",
      distance_meters: 16093.44,
      point_count: 12
    };
    const panel = await fixture(html`<travel-map-panel></travel-map-panel>`);
    panel.hass = {
      callWS: async ({ type }) => type === "travel_map/list_trips"
        ? [trip]
        : { entity_id: "device_tracker.van" }
    };
    await panel.updateComplete;

    expect(panel.shadowRoot.querySelector('[name="entity_id"]').value).to.equal(
      "device_tracker.van"
    );
    const links = [...panel.shadowRoot.querySelectorAll("a.download")];
    expect(links.map((link) => link.textContent)).to.deep.equal(["HTML", "PNG", "PDF"]);
    expect(links[0].getAttribute("href")).to.equal(
      "/api/travel_map/export/trip-123/html"
    );
    expect(links[0].dataset.filename).to.equal("blue-ridge-2026.html");
  });

  it("explains an invalid date range inline", async () => {
    const panel = await fixture(html`<travel-map-panel></travel-map-panel>`);
    panel.hass = { callWS: async ({ type }) => type === "travel_map/list_trips" ? [] : {} };
    await panel.updateComplete;

    panel.shadowRoot.querySelector('[name="name"]').value = "Backwards";
    panel.shadowRoot.querySelector('[name="start"]').value = "2026-08-02T12:00";
    panel.shadowRoot.querySelector('[name="end"]').value = "2026-08-01T12:00";
    panel.shadowRoot.querySelector("form").dispatchEvent(new Event("input", { bubbles:true }));
    await nextFrame();

    expect(panel.shadowRoot.querySelector(".validation").textContent).to.contain(
      "End time must be after start time"
    );
    expect(panel.shadowRoot.querySelector('[data-testid="preview"]')).to.have.attribute("disabled");
  });

  it("authenticates export downloads with the active Home Assistant token", async () => {
    const panel = await fixture(html`<travel-map-panel></travel-map-panel>`);
    panel.hass = {
      auth: { accessToken: "current-token" },
      callWS: async ({ type }) => type === "travel_map/list_trips" ? [] : {}
    };
    await panel.updateComplete;
    const originalFetch = window.fetch;
    const originalCreateUrl = URL.createObjectURL;
    const originalRevokeUrl = URL.revokeObjectURL;
    const originalClick = HTMLAnchorElement.prototype.click;
    let request;
    let clicked = false;
    let revoked;
    window.fetch = async (...args) => {
      request = args;
      return new Response(new Blob(["map"]));
    };
    URL.createObjectURL = () => "blob:map";
    URL.revokeObjectURL = (value) => { revoked = value; };
    HTMLAnchorElement.prototype.click = () => { clicked = true; };
    const link = document.createElement("a");
    link.href = "/api/travel_map/export/trip-123/html";
    link.dataset.filename = "blue-ridge.html";

    await panel._downloadTrip(link);

    expect(request[1].headers.Authorization).to.equal(
      "Bearer current-token"
    );
    expect(clicked).to.equal(true);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(revoked).to.equal("blob:map");
    window.fetch = originalFetch;
    URL.createObjectURL = originalCreateUrl;
    URL.revokeObjectURL = originalRevokeUrl;
    HTMLAnchorElement.prototype.click = originalClick;
  });

  it("refreshes and retries once when an export token is rejected", async () => {
    let token = "stale-token";
    let refreshes = 0;
    const panel = await fixture(html`<travel-map-panel></travel-map-panel>`);
    panel.hass = {
      auth: {
        get accessToken() { return token; },
        expired: false,
        refreshAccessToken: async () => {
          refreshes += 1;
          token = "fresh-token";
        }
      },
      callWS: async ({ type }) => type === "travel_map/list_trips" ? [] : {}
    };
    await panel.updateComplete;
    const originalFetch = window.fetch;
    const originalCreateUrl = URL.createObjectURL;
    const originalRevokeUrl = URL.revokeObjectURL;
    const originalClick = HTMLAnchorElement.prototype.click;
    const requests = [];
    window.fetch = async (...args) => {
      requests.push(args);
      return requests.length === 1
        ? new Response("Unauthorized", { status:401 })
        : new Response(new Blob(["map"]));
    };
    URL.createObjectURL = () => "blob:map";
    URL.revokeObjectURL = () => {};
    HTMLAnchorElement.prototype.click = () => {};
    const link = document.createElement("a");
    link.href = "/api/travel_map/export/trip-123/pdf";
    link.dataset.filename = "blue-ridge.pdf";

    await panel._downloadTrip(link);

    expect(refreshes).to.equal(1);
    expect(requests).to.have.length(2);
    expect(requests[0][1].headers.Authorization).to.equal("Bearer stale-token");
    expect(requests[1][1].headers.Authorization).to.equal("Bearer fresh-token");
    expect(panel.shadowRoot.querySelector('[role="alert"]').textContent).to.equal("");
    window.fetch = originalFetch;
    URL.createObjectURL = originalCreateUrl;
    URL.revokeObjectURL = originalRevokeUrl;
    HTMLAnchorElement.prototype.click = originalClick;
  });

  it("opens the stored route of a saved trip in the configured Home Assistant timezone", async () => {
    const trip = {
      id: "trip-123",
      name: "Blue Ridge",
      entity_id: "zone.home",
      start: "2026-08-01T12:00:00+00:00",
      end: "2026-08-01T13:00:00+00:00",
      distance_meters: 1609.344,
      point_count: 2
    };
    const panel = await fixture(html`<travel-map-panel></travel-map-panel>`);
    panel.hass = {
      config: { time_zone: "America/New_York" },
      callWS: async ({ type, trip_id }) => {
        if (type === "travel_map/list_trips") return [trip];
        if (type === "travel_map/get_config") return { entity_id:"zone.home" };
        expect(type).to.equal("travel_map/get_trip");
        expect(trip_id).to.equal("trip-123");
        return { trip:{ ...trip, route_status:"partial" }, route:{
          points: [
            { latitude:35, longitude:-82, timestamp:trip.start },
            { latitude:36, longitude:-83, timestamp:trip.end }
          ],
          raw_point_count:2,
          rendered_point_count:2,
          skipped_point_count:0,
          distance_meters:trip.distance_meters
        } };
      }
    };
    await panel.updateComplete;

    const opened = oneEvent(panel, "travel-map-opened");
    panel.shadowRoot.querySelector("button[data-open-id]").click();
    await opened;

    expect(panel.shadowRoot.querySelector('[name="start"]').value).to.equal(
      "2026-08-01T08:00"
    );
    expect(panel.shadowRoot.querySelector('[name="end"]').value).to.equal(
      "2026-08-01T09:00"
    );
    expect(panel.shadowRoot.querySelector(".summary").textContent).to.contain("Partial route");
    expect(panel.shadowRoot.querySelector(".trip .meta").textContent).to.contain("Partial route");
    expect(panel.shadowRoot.querySelector('[data-testid="save"]')).to.have.attribute("disabled");
  });

  it("rejects a nonexistent local time during the DST spring gap", async () => {
    const panel = await fixture(html`<travel-map-panel></travel-map-panel>`);
    panel.hass = {
      config: { time_zone:"America/New_York" },
      callWS: async ({ type }) => type === "travel_map/list_trips" ? [] : {}
    };
    await panel.updateComplete;
    panel.shadowRoot.querySelector('[name="name"]').value = "DST gap";
    panel.shadowRoot.querySelector('[name="start"]').value = "2026-03-08T02:30";
    panel.shadowRoot.querySelector('[name="end"]').value = "2026-03-08T04:30";
    panel.shadowRoot.querySelector("form").dispatchEvent(new Event("input", { bubbles:true }));
    await nextFrame();

    expect(panel.shadowRoot.querySelector(".validation").textContent).to.contain(
      "Choose valid local times for America/New_York"
    );
    expect(panel.shadowRoot.querySelector('[data-testid="preview"]')).to.have.attribute("disabled");
  });

  describe("map tiles", () => {
    const points = [{ latitude:35, longitude:-82 }, { latitude:36, longitude:-83 }];

    it("uses Home Assistant's tile proxy and renews an expired token", async () => {
      let token = "first";
      const panel = await fixture(html`<travel-map-panel></travel-map-panel>`);
      panel.hass = {
        callWS: async ({ type }) => {
          if (type === "map_tiles/access_token") return { token };
          return type === "travel_map/list_trips" ? [] : {};
        }
      };
      await panel.updateComplete;
      await panel._drawRoute(points);

      const tile = () => panel.shadowRoot.querySelector("img.leaflet-tile").getAttribute("src");
      expect(tile()).to.match(/^\/api\/map_tiles\/raster\/\d+\/\d+\/\d+\.png\?token=first$/);

      token = "second";
      panel._tileLayer.fire("tileerror");
      await nextFrame();
      expect(tile()).to.contain("token=second");
    });

    it("sends a Referer to OpenStreetMap when there is no tile proxy", async () => {
      const panel = await fixture(html`<travel-map-panel></travel-map-panel>`);
      panel.hass = {
        callWS: async ({ type }) => {
          if (type === "map_tiles/access_token") throw new Error("Unknown command");
          return type === "travel_map/list_trips" ? [] : {};
        }
      };
      await panel.updateComplete;
      await panel._drawRoute(points);

      const tile = panel.shadowRoot.querySelector("img.leaflet-tile");
      expect(tile.src).to.match(/^https:\/\/tile\.openstreetmap\.org\//);
      expect(tile.referrerPolicy).to.equal("strict-origin-when-cross-origin");
    });
  });
});
