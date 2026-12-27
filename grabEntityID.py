#Grab IDs
# Lists the ID of every entity and block around the player:
#   - x/z: within RADIUS blocks of the player
#   - y:   from RADIUS blocks below the feet up to 2 blocks above the head
# Prints a summary in chat and writes the full list (with positions) to
# minescript/grabbedIDs.txt.
import minescript as m
import math
import os
from datetime import datetime

RADIUS = 3              # blocks around the player (x / z, and down)
ABOVE_HEAD = 2          # blocks above the player's head
SHOW_AIR = False        # include air blocks in the chat summary
OUT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "grabbedIDs.txt")

px, py, pz = m.player_position()
fx, fy, fz = math.floor(px), math.floor(py), math.floor(pz)
top = fy + 1 + ABOVE_HEAD          # head is the block above the feet

# ---------------------------------------------------------------- entities
me = m.player()
entities = []
for e in m.entities(max_distance=RADIUS + ABOVE_HEAD + 3, sort="nearest"):
    ex, ey, ez = e.position
    if (abs(ex - px) <= RADIUS + 0.5 and abs(ez - pz) <= RADIUS + 0.5
            and fy - RADIUS <= ey <= top + 1):
        if e.uuid == me.uuid:
            continue                  # skip yourself
        entities.append(e)

# ---------------------------------------------------------------- blocks
positions = [[x, y, z]
             for y in range(fy - RADIUS, top + 1)
             for z in range(fz - RADIUS, fz + RADIUS + 1)
             for x in range(fx - RADIUS, fx + RADIUS + 1)]
blocks = m.getblocklist(positions)

# ---------------------------------------------------------------- chat summary
m.echo(f"--- IDs around ({fx}, {fy}, {fz}): x/z +-{RADIUS}, y {fy - RADIUS}..{top} ---")
m.echo(f"Entities ({len(entities)}):")
for e in entities:
    ex, ey, ez = e.position
    name = f" '{e.name}'" if e.name else ""
    m.echo(f"  {e.type}{name} (id {e.id}) at {ex:.1f}, {ey:.1f}, {ez:.1f}")

counts = {}
for b in blocks:
    key = b if isinstance(b, str) else "unknown"
    counts[key] = counts.get(key, 0) + 1
m.echo(f"Blocks ({len(blocks)}):")
for key, n in sorted(counts.items(), key=lambda kv: -kv[1]):
    base = key.split("[", 1)[0]
    if not SHOW_AIR and base in ("minecraft:air", "minecraft:cave_air", "minecraft:void_air"):
        continue
    m.echo(f"  {n:>3} x {key}")

# ---------------------------------------------------------------- full list to file
with open(OUT_FILE, "w", encoding="utf-8") as f:
    f.write(f"Grabbed {datetime.now():%Y-%m-%d %H:%M:%S} around ({fx}, {fy}, {fz})\n\n")
    f.write(f"ENTITIES ({len(entities)})\n")
    for e in entities:
        ex, ey, ez = e.position
        f.write(f"{e.type}\tname={e.name}\tid={e.id}\tuuid={e.uuid}\tpos={ex:.2f},{ey:.2f},{ez:.2f}"
                f"\thealth={e.health}\n")
    f.write(f"\nBLOCKS ({len(blocks)})\n")
    for (x, y, z), b in zip(positions, blocks):
        f.write(f"{x},{y},{z}\t{b}\n")
m.echo(f"Full list saved to {OUT_FILE}")
