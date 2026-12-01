"""Read-only status projection for an authorized request for an enrolled game."""
import asyncio
import time

from .model import Fault


MAX_AGE = 10
# AMP 2.8.0.10's shipped WebRoot/Scripts/AMP.js names these application states.
AMP_STATES = {
    0: "stopped", 5: "starting", 7: "starting", 10: "starting", 20: "ready",
    30: "restarting", 40: "stopping", 70: "maintenance", 75: "maintenance", 250: "maintenance",
}
STATES = frozenset(AMP_STATES.values()) | {
    "controller_stopped", "maintenance", "no_activity", "unverified",
}


async def sample(broker, game):
    observed_at = int(time.time())
    try:
        async with asyncio.timeout(MAX_AGE):
            verdict = await broker.observe()
            if verdict.covered and verdict.state == "busy" and verdict.reason == "amp_maintenance":
                state = "maintenance"
            else:
                try:
                    state = await asyncio.to_thread(broker.backend.application_status, game)
                except Fault:
                    state = "unverified"
                if (state == "unverified" and verdict.covered and verdict.state == "clear"
                        and not verdict.selected_active):
                    state = "no_activity"
    except TimeoutError:
        state = "unverified"
    return {"game": game, "state": state, "at": observed_at}


def validate(value, game):
    if (not isinstance(value, dict) or set(value) != {"game", "state", "at"}
            or value["game"] != game or not isinstance(value["state"], str)
            or value["state"] not in STATES or type(value["at"]) is not int):
        raise Fault("broker_rejected")
    if not -2 <= time.time() - value["at"] <= MAX_AGE:
        return "unverified"
    return value["state"]


def view_state(info, game):
    state = info.get("state")
    if state == "no game activity observed":
        state = "no_activity"
    if "state_at" in info:
        return validate({"game": info.get("game"), "state": state, "at": info["state_at"]}, game)
    # Older brokers still provide game facts during a staggered upgrade.
    return state if state in ("ready", "stopped", "no_activity") else "unverified"
