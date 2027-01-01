"""Words and links for a planned trip: phone message, calendar and reminders."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import quote


def place_of(town: str) -> str:
    """Return a town for the middle of a sentence."""
    name = short(town)
    return f"near {name[5:]}" if name.startswith("Near ") else name


def short(place: str) -> str:
    """Return a town without its state."""
    return place.split(",")[0]


def clock(iso: str) -> str:
    """Return a time such as 8:05 PM from a local ISO time."""
    return datetime.fromisoformat(iso).strftime("%I:%M %p").lstrip("0")


def day(iso: str) -> str:
    """Return a day such as Mon, Jan 4 from a local ISO time or date."""
    moment = datetime.fromisoformat(iso)
    return f"{moment:%a}, {moment:%b} {moment.day}"


def stay_name(stay: dict[str, Any]) -> str:
    """Return the name of a place to stay, with its brand where it helps."""
    if stay["kind"] == "hotel":
        return f"{stay['brand']} {stay['name']}"
    if stay["kind"] == "town":
        return "No place picked yet"
    return str(stay["name"])


def pet_rule(stay: dict[str, Any]) -> str:
    """Return a hotel's own rule for dogs, in a few words."""
    if stay["kind"] != "hotel":
        return ""
    if stay.get("dogs") == "ask":
        return "Call about dogs"
    limit = stay.get("pet_limit_lb")
    rule = f"Dogs to {limit} lb" if limit else "Takes dogs, no limit listed"
    fee = stay.get("pet_fee")
    return f"{rule}, {fee}" if fee else rule


def stop_name(stop: dict[str, Any]) -> str:
    """Return a fuel stop with its road and exit, where they are known."""
    if stop.get("exit") is None:
        return f"{stop['name']}, {short(stop['town'])}"
    return (
        f"{stop['name']}, {stop['road']} exit {_exit(stop['exit'])}, "
        f"{short(stop['town'])}"
    )


def _exit(number: float) -> str:
    return f"{number:g}"


def _query(item: dict[str, Any]) -> str:
    if str(item.get("id", "")).startswith("mile-"):
        return f"{item['lat']},{item['lon']}"  # A spot on an empty road.
    if item.get("exit") is None and item.get("name") and not item.get("about"):
        return f"{item['lat']},{item['lon']}"  # From a list with exact spots.
    if item.get("kind") == "town" or "name" not in item:
        return str(item["town"])
    return f"{item.get('brand', '')} {item['name']} {item['town']}".strip()


def map_links(item: dict[str, Any]) -> dict[str, str]:
    """Return links that open one stop in the map apps."""
    query = quote(_query(item))
    waze = "ll" if item.get("exit") is None and "," in _query(item)[:12] else "q"
    return {
        "apple": f"https://maps.apple.com/directions?destination={query}&mode=driving",
        "waze": f"https://waze.com/ul?{waze}={query}&navigate=yes",
    }


def day_link(plan: dict[str, Any], index: int) -> str:
    """Return an Apple Maps link for one day, fuel stops included."""
    this = plan["days"][index]
    nights = plan["nights"]
    end = (
        quote(_query(nights[index]))
        if index < len(nights)
        else f"{plan['to']['lat']},{plan['to']['lon']}"
    )
    stops = "".join(
        f"&waypoint={quote(_query(stop))}"
        for stop in plan["fuel"]["stops"]
        if this["from"] < stop["at"] <= this["to"]
    )
    return f"https://maps.apple.com/directions?destination={end}{stops}&mode=driving"


def _nights(count: int) -> str:
    return "1 night" if count == 1 else f"{count or 'no'} nights"


def message(plan: dict[str, Any]) -> str:
    """Return the whole plan as a text that makes sense without the van."""
    lines = [
        (
            f"{plan['from']['name']} to {plan['to']['name']}, "
            f"{plan['miles']:,.0f} miles, {_nights(len(plan['nights']))}"
        )
    ]
    for this in plan["days"]:
        index = this["index"]
        lines += [
            "",
            (
                f"{day(this['leave'])}: {this['miles']:,.0f} miles to "
                f"{place_of(this['place'])}, about {clock(this['arrive'])}"
            ),
        ]
        if index < len(plan["nights"]):
            stay = plan["nights"][index]
            rule = pet_rule(stay)
            lines.append(f"Night: {stay_name(stay)}" + (f". {rule}." if rule else ""))
        lines += [
            f"Fuel: {stop_name(stop)}"
            for stop in plan["fuel"]["stops"]
            if this["from"] < stop["at"] <= this["to"]
        ]
        lines.append(day_link(plan, index))
    gaps = plan["fuel"].get("gaps") or ()
    lines += [""] if gaps else []
    lines += [
        f"No listed diesel for {gap['miles']:,.0f} miles after {short(gap['from'])}. "
        "Fill up at any station on the way."
        for gap in gaps
    ]
    return "\n".join(lines)
