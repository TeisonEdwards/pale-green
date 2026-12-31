"""The player's firewall (health) and inventory.

Only game rules live here; hub.py does the MQTT part. The hub is the one source
of truth: the Android app sends actions and shows whatever state comes back.
Everything is saved to player_state.json, so it survives crashes and reboots.
"""

import json
import os
from pathlib import Path

ITEMS_FILE = Path(__file__).parent / "items.json"
STATE_FILE = Path(os.environ.get("PLAYER_STATE_FILE", Path(__file__).parent / "player_state.json"))

FIREWALL_MAX = 100
SLOTS = 12  # the app shows them as 4 across, 3 down, filled from the top left


def load_items():
    """Item details, keyed by the tag's name in tags.json."""
    items = json.loads(ITEMS_FILE.read_text())
    for item in items.values():
        item.setdefault("description", f"Restores {item['firewall']} firewall")
    return items


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


class Player:
    def __init__(self):
        self.reset()

    def reset(self):
        self.firewall = FIREWALL_MAX
        self.slots = [None] * SLOTS  # each is None or an item from items.json

    def restore(self, saved):
        firewall, slots = saved.get("firewall"), saved.get("inventory")
        if is_int(firewall):
            self.firewall = max(0, min(FIREWALL_MAX, firewall))
        if isinstance(slots, list):
            slots = [s if isinstance(s, dict) and "code" in s and is_int(s.get("firewall")) else None for s in slots]
            self.slots = (slots + [None] * SLOTS)[:SLOTS]

    def load_file(self):
        """Pick up where the last run left off. Raises ValueError if the file is damaged."""
        if STATE_FILE.exists():
            saved = json.loads(STATE_FILE.read_text())
            if not isinstance(saved, dict):
                raise ValueError("not a player state")
            self.restore(saved)

    def save_file(self):
        # Write a new file, then swap it in, so a power cut can't leave half a file.
        new = STATE_FILE.with_suffix(".tmp")
        with open(new, "w") as f:
            json.dump(self.state(), f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(new, STATE_FILE)

    def state(self):
        return {"firewall": self.firewall, "firewall_max": FIREWALL_MAX, "inventory": list(self.slots)}

    def item_at(self, slot):
        return self.slots[slot] if is_int(slot) and 0 <= slot < SLOTS else None

    def change_firewall(self, delta):
        self.firewall = max(0, min(FIREWALL_MAX, self.firewall + delta))

    def add(self, item):
        """Put an item in the first free slot. Returns the slot, or None if full."""
        if None not in self.slots:
            return None
        slot = self.slots.index(None)
        self.slots[slot] = dict(item)
        return slot

    def use(self, slot, code):
        """Use up the item in a slot. Returns it, or None if it isn't there."""
        item = self.item_at(slot)
        if item is None or item["code"] != code:
            return None  # e.g. a double tap: the first one already used it
        self.slots[slot] = None
        self.change_firewall(item["firewall"])
        return item

    def move(self, src, dst):
        """Move an item to another slot, swapping if that slot is taken."""
        if self.item_at(src) is None or not is_int(dst) or not 0 <= dst < SLOTS:
            return False
        self.slots[src], self.slots[dst] = self.slots[dst], self.slots[src]
        return True
