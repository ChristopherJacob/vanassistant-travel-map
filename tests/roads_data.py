"""Made-up answers in the shape of the real services, over real towns.

The roads run straight from town to town, so miles are a little short. Truck
stops and hotels are invented. Nothing here is anyone's trip.
"""

from __future__ import annotations

import itertools
import json
import math
import random
from typing import Any

from custom_components.travel_map.atlas import Atlas
from custom_components.travel_map.planner import distance_miles

# latitude, longitude, height in feet, road to the next point, miles an hour
MOAB_BANFF = [
    (38.573, -109.55, 4026, "US 191", 60),
    (39.599, -110.811, 5566, "US 6", 55),
    (39.93, -111.2, 7477, "US 6", 55),
    (40.234, -111.659, 4551, "I 15", 70),
    (41.223, -111.974, 4300, "I 15", 70),
    (42.871, -112.446, 4462, "I 15", 72),
    (43.492, -112.034, 4705, "I 15", 72),
    (44.55, -112.35, 6870, "I 15", 70),
    (46.004, -112.535, 5538, "I 15", 70),
    (46.36, -112.2, 6368, "I 15", 65),
    (46.593, -112.036, 3875, "I 15", 70),
    (47.5, -111.301, 3330, "I 15", 72),
    (48.995, -111.96, 3400, "AB 4", 62),
    (49.7, -112.842, 2989, "AB 2", 66),
    (51.05, -114.085, 3428, "Trans-Canada Highway, TCH 1", 65),
    (51.176, -115.571, 4537, "", 0),
]
LONELY = [
    (39.474, -118.777, 3963, "US 50", 65),
    (39.493, -117.069, 6512, "US 50", 60),
    (39.35, -116.8, 7484, "US 50", 55),
    (39.511, -115.961, 6481, "US 50", 65),
    (39.247, -114.889, 6437, "", 0),
]
MEXICO = [
    (31.34, -110.934, 3829, "MEX 15D", 62),
    (29.1, -110.977, 700, "MEX 15D", 62),
    (27.486, -109.941, 130, "MEX 15D", 62),
    (24.8, -107.394, 180, "MEX 15D", 62),
    (23.249, -106.411, 30, "MEX 40D", 60),
    (23.7, -105.6, 9000, "MEX 40D", 55),
    (24.028, -104.653, 6180, "MEX 45D", 62),
    (22.77, -102.58, 8010, "MEX 45D", 62),
    (21.882, -102.283, 6190, "MEX 45D", 62),
    (20.914, -100.744, 6140, "", 0),
]
ACROSS = [
    (24.556, -81.78, 10, "US 1", 45),
    (25.774, -80.194, 10, "I 95", 65),
    (30.332, -81.656, 10, "I 95", 68),
    (33.749, -84.388, 1050, "I 75", 65),
    (36.166, -86.784, 550, "I 24", 65),
    (38.627, -90.199, 465, "I 70", 66),
    (39.1, -94.579, 910, "I 29", 68),
    (43.55, -96.7, 1470, "I 90", 74),
    (45.783, -108.501, 3120, "I 90", 72),
    (47.5, -111.301, 3330, "I 15", 70),
    (49.7, -112.842, 2989, "AB 2", 66),
    (53.55, -113.469, 2200, "AB 43", 62),
    (55.76, -120.236, 2181, "BC 97", 58),
    (58.806, -122.697, 1370, "BC 97", 52),
    (60.063, -128.709, 2255, "YT 1", 54),
    (60.716, -135.054, 2300, "", 0),
]


def answer(stops: list[tuple[float, float, float, str, float]]) -> dict[str, Any]:
    """Return a directions answer the way openrouteservice words one."""
    points: list[list[float]] = []
    steps, total, spent = [], 0.0, 0.0
    for one, two in itertools.pairwise(stops):
        lat1, lon1, feet1, road, speed = one
        lat2, lon2, feet2, *_ = two
        miles = distance_miles(lat1, lon1, lat2, lon2)
        parts = max(2, int(miles / 0.4))
        first = max(0, len(points) - 1)
        for i in range(0 if not points else 1, parts + 1):
            f = i / parts
            sway = 0.004 * math.sin(f * math.pi * max(1, miles / 9))
            points.append(
                [
                    round(lon1 + (lon2 - lon1) * f, 6),
                    round(lat1 + (lat2 - lat1) * f + sway, 6),
                    round((feet1 + (feet2 - feet1) * f) / 3.28084, 1),
                ]
            )
        meters, seconds = miles * 1.03 * 1609.344, miles * 1.03 / speed * 3600
        total, spent = total + meters, spent + seconds
        steps.append(
            {
                "distance": round(meters, 1),
                "duration": round(seconds, 1),
                "type": 6,
                "instruction": f"Continue onto {road}",
                "name": road,
                "way_points": [first, len(points) - 1],
            }
        )
    end = len(points) - 1
    steps.append(
        {"distance": 0.0, "duration": 0.0, "name": "-", "way_points": [end, end]}
    )
    return {
        "type": "FeatureCollection",
        "metadata": {"attribution": "openrouteservice.org | OpenStreetMap"},
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "segments": [
                        {
                            "distance": round(total, 1),
                            "duration": round(spent, 1),
                            "steps": steps,
                        }
                    ],
                    "way_points": [0, end],
                    "summary": {
                        "distance": round(total, 1),
                        "duration": round(spent, 1),
                    },
                },
                "geometry": {"type": "LineString", "coordinates": points},
            }
        ],
    }


def collections(atlas: Atlas) -> dict[str, dict[str, Any]]:
    """Return a file for every list, with places in towns across the continent."""
    luck = random.Random(4)
    out: dict[str, list[dict[str, Any]]] = {
        name: []
        for name in (
            "loves_us",
            "pilot_flying_j",
            "travelcenters_of_america_us",
            "maverik",
            "chevron_us",
            "shell",
            "marriott_hotels",
        )
    }
    stores = iter(atlas.loves_hookups)

    def add(source: str, town: dict[str, Any], **facts: Any) -> None:
        out[source].append(
            {
                "type": "Feature",
                "id": f"{source}-{len(out[source])}=",
                "properties": {
                    "ref": str(1000 + len(out[source])),
                    "@spider": source,
                    "addr:city": town["name"].split(",")[0].upper(),
                    "addr:state": town["state"],
                    "addr:country": town["country"],
                    "website": f"https://example.com/{source}/{len(out[source])}",
                    **facts,
                },
                "geometry": {
                    "type": "Point",
                    "coordinates": [
                        town["lon"] + luck.uniform(-0.01, 0.01),
                        town["lat"] + luck.uniform(-0.01, 0.01),
                    ],
                },
            }
        )

    for town in atlas.towns:
        people, land = town["people"], town["country"]
        if people > 20_000:
            brands = ("Residence Inn", "Fairfield Inn & Suites", "Courtyard", "Aloft")
            for _ in range(min(12, 1 + people // 120_000)):
                brand = luck.choice(brands)
                add(
                    "marriott_hotels",
                    town,
                    ref=f"H{len(out['marriott_hotels']):04}",
                    brand=brand,
                    name=f"{brand} by Marriott {town['name'].split(',')[0]}",
                )
        if land != "MX" and people > 9_000 and luck.random() < 0.35:
            name = luck.choice(["loves_us", "pilot_flying_j", "pilot_flying_j"])
            if land == "US" and name == "loves_us":
                ref = next(stores, None) if luck.random() < 0.6 else None
                add(
                    name,
                    town,
                    **({"ref": ref} if ref else {}),
                    name="Love's Travel Stop",
                    highway="services",
                    **{"fuel:diesel": "yes", "fuel:HGV_diesel": "yes"},
                )
            else:
                add(
                    "pilot_flying_j",
                    town,
                    name="Flying J Travel Center",
                    **{"fuel:HGV_diesel": "yes"},
                )
        if people > 2_500 and luck.random() < 0.4:
            add("shell", town, name="Shell", amenity="fuel", **{"fuel:diesel": "yes"})
    town = atlas.towns[0]
    add("chevron_us", town, amenity="fuel", **{"fuel:diesel": "yes"})
    add("chevron_us", town, shop="convenience")
    add("maverik", town, **{"fuel:diesel": "yes"})
    add("travelcenters_of_america_us", atlas.towns[1], name="TA Somewhere #0001")
    return {
        name: {
            "type": "FeatureCollection",
            "dataset_attributes": {"@spider": name},
            "features": items,
        }
        for name, items in out.items()
    }


def geojson(collection: dict[str, Any]) -> bytes:
    """Return a list file, one entry a line, like the real ones."""
    head = json.dumps({**collection, "features": []}, ensure_ascii=False)[:-2]
    lines = ",\n".join(
        json.dumps(f, ensure_ascii=False, separators=(",", ":"))
        for f in collection["features"]
    )
    return f"{head}\n{lines}\n]}}".encode()
