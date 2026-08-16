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

    expect(calls.at(-1).type).to.equal("travel_map/preview_trip");
    expect(calls.at(-1).start).to.match(/2026-08-01T/);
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
});
