"""Real handlers for built-in prop behaviors.

Built-ins without an entry here use the synthetic no-op script, because their
logic lives in command and service layers.
"""

from __future__ import annotations

import math

from server.behaviors.cooldown import mark_used, remaining_seconds


SUPERMARKET_SOURCE = "supermarket"
WASH_ACTIONS = {"wash", "use", "bathe", "shower", "clean", "swim", "dip", "soak", "rinse"}
WASH_COOLDOWN_SECONDS = 120
TOILET_ACTIONS = {"toilet", "use", "flush", "sit", "go"}
TOILET_COOLDOWN_SECONDS = 600
TOILET_RESTORE_FRACTION = 0.10


def quick_action_recipe_book(context, event):
    """Teach every supermarket recipe to the reader."""

    if event.action in {"read", "study", "use"}:
        context.learn_recipes(source=SUPERMARKET_SOURCE)


def quick_action_washing_station(context, event):
    """Scrub the acting peep clean unless the station is still recharging."""

    if event.action not in WASH_ACTIONS:
        return
    if context.has_equipped_card("poop"):
        context.feedback("Put that poop away before you wash up. The basin has seen enough.", "error")
        return
    remaining = remaining_seconds(context, WASH_COOLDOWN_SECONDS)
    if remaining > 0:
        context.feedback(
            f"The basin is still dripping. Give it {int(math.ceil(remaining))} more seconds.",
            "error",
        )
        return
    mark_used(context)
    context.set_counter("cleanliness", context.counter("max_cleanliness", 100.0))
    context.clear_decals(kind="paint")
    context.feedback("You wash up and feel squeaky clean.", "success")


def quick_action_toilet(context, event):
    """Relieve the acting peep, restoring a fraction of Health and Cleanliness."""

    if event.action not in TOILET_ACTIONS:
        return
    remaining = remaining_seconds(context, TOILET_COOLDOWN_SECONDS)
    if remaining > 0:
        minutes = int(remaining // 60)
        if minutes >= 1:
            wait_label = f"{minutes} more minute{'s' if minutes != 1 else ''}"
        else:
            wait_label = f"{int(math.ceil(remaining))} more seconds"
        context.feedback(f"The plumbing is still settling. Give it {wait_label}.", "error")
        return
    mark_used(context)
    max_health = context.counter("max_health", 50.0)
    max_cleanliness = context.counter("max_cleanliness", 100.0)
    context.apply_counter("health", TOILET_RESTORE_FRACTION * max(0.0, max_health))
    context.apply_counter("cleanliness", TOILET_RESTORE_FRACTION * max(0.0, max_cleanliness))
    context.feedback("You take a moment and feel a little better.", "success")


HANDLERS = {
    "recipe-book": quick_action_recipe_book,
    "washing-station": quick_action_washing_station,
    "toilet": quick_action_toilet,
}
