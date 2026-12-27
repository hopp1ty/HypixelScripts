#Zealot Farming Script (Dragon's Nest, The End - Hypixel SkyBlock)
# F6 = start, F7 = stop.
# Finds zealots (enderman entities), only aims at ones in line of sight (never through
# walls), walks to them with A* pathfinding, turns the camera with a human-like speed
# profile (speeds up, then slows down as the crosshair closes in), and attacks.
# Special Zealots (the rare ones holding an end portal frame, which drop Summoning Eyes)
# are detected and get top priority: the script drops its current target and goes for it.
#
# Built from ghostFarm.py: the "ghost" variable names below just mean "the mob being
# farmed" (here a zealot).
#
# Design:
#   Minescript runs each call on the render loop, so every m.*() call waits for the next
#   frame. Work is split across threads so the camera makes only ONE call per frame:
#     - scanner : player pos, ghost list, cached block region, line-of-sight, kill count
#     - mover   : A* path to the ghost, presses WASD to follow it (never jumps)
#     - camera  : accel/decel-limited aim at the visible ghost (or along the path)
#     - attacker: clicks when the crosshair is on a ghost (vanilla raycast, so not
#                 through walls either)
import minescript as m
from minescript import EventQueue, EventType
import heapq
import math
import re
import time
import random
import threading

# ---------------------------------------------------------------- settings
GHOST_TYPE = "entity.minecraft.creeper"   # mob to farm - set by scriptHome Entity target (Creeper)
SCAN_RADIUS = 80        # how far to look for zealots
MIN_X = None            # ignore zealots whose x coordinate is below this (None = no limit)
MAX_ABOVE = None        # ignore zealots standing this many blocks or more above your feet
                        #   (None = no limit; zealots on ledges with no stairs up are
                        #   skipped anyway once the pathfinder can't reach them)
EYE_HEIGHT = 1.62       # player eye height (standing)
TARGET_HEIGHT = 1.6     # preferred aim point above the zealot's feet (enderman is ~2.9 tall)

# Special Zealots
SPECIAL_PRIORITY = True         # drop the current target and go for a Special Zealot
SPECIAL_CHECK = 0.4             # sec between special-zealot checks (reads entity NBT)
SPECIAL_BLOCK = "end_portal_frame"   # block a Special Zealot carries (enderman carried block)
SPECIAL_NAME = r"(?i)special zealot" # nametag (armor stand) text, used as a second check
SPECIAL_CHAT = "special zealot"      # chat text that announces one (case-insensitive)
SPECIAL_SOUND = True            # play a sound when one is spotted
SPECIAL_SCORE_BONUS = 1000.0    # subtracted from its priority score (always wins)

# Player stats are read live from the game (entity_interaction_range, attack_speed,
# movement_speed attributes) every STATS_REFRESH seconds; these are only fallbacks.
DEFAULT_REACH = 3.0         # blocks
DEFAULT_ATTACK_SPEED = 4.0  # attacks/sec at full charge (vanilla fist = 4.0)
DEFAULT_MOVE_SPEED = 0.1    # vanilla walking = 0.1 (~4.3 blocks/sec)
STATS_REFRESH = 1.0         # seconds between stat reads
ENGAGE_MARGIN = 0.6         # stop walking this far inside your reach so swings land
SLIDE_TIME = 0.06           # sec of full speed you keep sliding after letting go of the keys
                            #   (Minecraft ground friction; ~1 block at 17 b/s)
NO_SPRINT_NEAR = 3.0        # stop sprinting this many blocks before the stopping point when
                            #   chasing a zealot (less slide, no overshooting past it)
CPS_RANGE = (7.0, 10.0)     # random clicks per second while on target
BACKPEDAL_ANGLE = 100.0     # walking direction this far from the camera counts as "behind"
BACKPEDAL_DELAY = 0.6       # sec to wait for the camera to turn before walking backward
SPRINT = True              # sprint while walking to ghosts
threshold = 100         # sudden position change (teleport) that stops the script

# Camera turn profile (all randomized per target within these ranges)
MAX_TURN_SPEED = (550, 950)     # deg/sec top speed of a turn (flick speed)
TURN_ACCEL = (5000, 8000)       # deg/sec^2 - how fast a turn speeds up (high = snappy flick)
TURN_DECEL = (1300, 2100)       # deg/sec^2 - how hard it brakes approaching the target
                                #   (lower = longer, gentler slow-down near the target)
ACCEL_RAMP = 0.035              # sec for acceleration to build up (short = flick-like start)
CURVE_STRENGTH = 1.0            # 0 = straight turns, 1 = normal curves, 2 = wild curves
CURVE_MAX_DEG = 25.0            # never bend more than this many degrees off the straight line
AIM_WANDER = 0.3                # degrees of slow, organic aim drift
CURVE_PITCH_SCALE = 0.35         # how much of a curve's bend may go up/down (0 = flat, 1 = full)
CURVE_MAX_PITCH_DEG = 2.0       # never bend more than this many degrees up or down
AIM_SPREAD = (0.18, 0.3)        # blocks (sideways, up/down): aim lands on a random spot this
                                #   far around the center (enderman hitbox: 0.3 / 1.45 half-size)
AIM_RESPOT = (0.5, 1.4)         # sec before drifting to a new random spot on the same ghost
OVERSHOOT_CHANCE = 0.35         # chance a flick to a new ghost goes past it and comes back
OVERSHOOT_DEG = (1.5, 5.0)      # how far past (deg), never more than 12% of the turn
TRACK_OVERSHOOT_CHANCE = 0.25   # chance (checked every 1.5-4 s) of overshooting a moving ghost
TRACK_OVERSHOOT_DEG = (0.8, 2.5)
SWITCH_MARGIN = 1.5             # score a new ghost must beat the current one by to switch
                                #   (only used when LOCK_TARGET is False)
LOCK_TARGET = True              # stay on one ghost until it dies, then pick the next
LOCK_GIVE_UP = 8.0              # sec a locked ghost can stay out of sight before it's dropped
                                #   (stops it chasing one it can't reach forever)
ONE_HIT_KILL = True            # True if your weapon one-shots zealots: a landed swing marks
                                #   it dead right away and the next target is picked without
                                #   waiting for the body to disappear. False = keep hitting
                                #   the locked zealot until it's actually gone.
HIT_CONFIRM = 0.6               # sec; if a "dead" ghost still has health after this, the
                                #   swing missed and it becomes a target again
KILL_PAUSE = (0.04, 0.07)       # sec to wait after a kill before turning/walking to the next
KILL_MOVE_FREEZE = 0.20         # sec the feet stay still after each kill (restarts every kill)
# Waypoint route. Walking comes first:
#   travelling - keeps walking to the next waypoint without stopping or detouring; only
#                swings at visible zealots it passes (in reach, roughly ahead of it)
#   at a waypoint - clears zealots within WAYPOINT_CLEAR_RADIUS of it (chasing them like
#                normal), then moves on once none are left or WAYPOINT_CLEAR_MAX runs out
# Special Zealots are always chased, wherever they are.
USE_WAYPOINTS = True
ROUTE_FILE = "latest"           # follow a route recorded with waypointTracker.py
                                #   (minescript/routes/<name>.json; "latest" = newest recording).
                                #   Stops only at the spots marked with F9 while recording.
                                #   None, or no such file -> use WAYPOINTS / ROUTE below
WAYPOINTS = {                   # player feet position (x, y, z) at each checkpoint
    1: (-647, 5, -268),
    2: (-628, 7, -243),
    3: (-644, 5, -221),
    4: (-637, 7, -297),
    5: (-650, 5, -324),
    6: (-627, 5, -323),
    7: (-685, 5, -330),
    8: (-713, 5, -292),
    9: (-729, 5, -283),
    10: (-691, 5, -270),        # given as z=270; assumed -270 like the rest of the nest
}
ROUTE = [1, 2, 3, 2, 4, 5, 6, 5, 7, 8, 9, 8, 10]   # walked in order, then back to the start
WAYPOINT_ARRIVE = 1.5           # blocks; this close (sideways) counts as reaching a waypoint
WAYPOINT_TIMEOUT = 15.0         # sec of walking without getting closer -> skip to the next one
WAYPOINT_CLEAR_RADIUS = 10      # blocks around a reached waypoint to clear (0 = don't stop)
WAYPOINT_CLEAR_MAX = 20.0       # sec max spent clearing at one waypoint
STOP_ENGAGE_DIST = 8.0          # start clearing a stop's area this far out, on the way in
                                #   (no need to stand on the stop itself)
STOP_DONE_DELAY = 0.25          # sec the area must stay empty before moving on
TRAVEL_FIGHT = True             # travelling: the waypoint is just where you're headed - fight
                                #   zealots met on the way (lock on, chase, kill), then carry
                                #   on. False = only swing at zealots you walk past (PASS_*)
TRAVEL_ENGAGE_RADIUS = 4.0     # fight zealots this close...
TRAVEL_ENGAGE_ANGLE = 110.0     # ...and within this many degrees of the walking direction
                                #   (never turns around for ones behind you; anything already
                                #   within reach counts whichever way it is)
TRAVEL_HIDDEN_GIVE_UP = 1.5     # sec a travel target can stay out of sight before it's dropped
                                #   (hidden ones are never picked while travelling)
TRAVEL_LEASH = 18.0             # drop a travel target that ends up this far away
PASS_EXTRA_REACH = 1.0          # TRAVEL_FIGHT off: aim at zealots within reach + this...
PASS_ANGLE = 70.0               # ...and within this many degrees of the walking direction
                                #   (so the camera never has to turn away from the route)

IDLE_LOOK = None                # (x, z) to face when the player hasn't moved for IDLE_TIME
                                #   (only used when USE_WAYPOINTS is False)
                                #   (None + IDLE_AT_START -> the spot where you pressed F6)
IDLE_AT_START = True            # use the F6 position as the idle point when IDLE_LOOK is None
IDLE_TIME = 0.15                 # sec standing still (with no ghost to aim at) before turning
                                #   to face IDLE_LOOK and walking there
IDLE_ARRIVE = 1.0               # blocks; close enough to IDLE_LOOK to stop walking
KEEP_DISTANCE = 2.0             # blocks; back up if a visible ghost gets closer than this
CLOSE_YAW_LOCK = 0.9            # blocks; ghost closer than this horizontally -> stop turning
                                #   left/right (yaw swings wildly when it's under your nose)

# Target priority scale. Each ghost gets a score (lower = preferred), in "blocks":
#   score = distance * (1 + ANGLE_WEIGHT * angle/180) + (OFFSCREEN_PENALTY if off-screen)
# where angle = how far the ghost is from where the camera is pointing (0..180 deg).
# So ghosts on screen beat ghosts behind you unless the one behind is much closer.
ANGLE_WEIGHT = 1.5              # 0 = pure nearest; higher = favor what you're facing more
VIEW_HALF_ANGLE = 45            # deg from crosshair that counts as "on screen"
OFFSCREEN_PENALTY = 6.0         # extra blocks added to ghosts outside that cone

# Pathing
REGION_RADIUS = min(SCAN_RADIUS + 2, 40)  # cached block area around the player (x/z);
                                #   capped so each refresh stays quick at high speed (paths to
                                #   anything farther go as far as the known blocks allow)
REGION_Y = (-8, 12)             # cached block area below/above the player's feet
SKIP_TIME = 6.0                 # sec to ignore a zealot the pathfinder couldn't reach
REGION_REFRESH = 3.0            # sec between block refreshes
MAX_DROP = 3                    # max blocks the path may drop down
PATH_NODE_LIMIT = 6000          # A* search budget
FALLBACK_RADIUS = 12            # x/z radius used if get_block_region doesn't work
EXTRA_PASSABLE = set()          # extra block ids you can walk through (e.g. {"mist_block"});
                                #   the script also learns these by itself - any block the
                                #   player or a ghost is standing inside must be walk-through
LEARN_PASSABLE = True           # auto-learn walk-through blocks as described above
DEBUG = True                    # print a status line every few seconds
CHAT_LOG = True                 # save chat to minescript/chatLogs while farming (chatlog.py)

# ---------------------------------------------------------------- statef
mobs_killed = 0
stop_event = threading.Event()
running = False
lock = threading.Lock()
state = {}
hit_uuids = set()
dead = {}          # uuid -> time of the swing that killed it (ONE_HIT_KILL)
unreachable = {}           # uuid -> time the mover found no way to hit it (SKIP_TIME)
special_uuids = set()      # zealots currently known to be Special Zealots
special_seen = set()       # specials already announced (so each is announced once)
specials_killed = 0
special_alert = 0.0        # time a chat message announced a special (checks run faster)
_IDLE_CFG = IDLE_LOOK      # IDLE_LOOK as configured (IDLE_LOOK itself may be set at F6)


def make_stats(reach, attack_speed, move_speed, source):
    """Turn raw attributes into the numbers the script actually uses."""
    bps = move_speed * 43.17                       # attribute -> blocks/sec (0.1 -> 4.3)
    # Reach is measured from the eye to the ghost's hitbox. Convert to how far (feet to
    # ghost center, horizontally) we can stand and still hit, then back off a little for
    # safety and for the distance we keep sliding after releasing the keys.
    dy = EYE_HEIGHT - TARGET_HEIGHT
    hit_dist = math.sqrt(max(0.0, reach * reach - dy * dy)) + 0.3   # +0.3 = hitbox half-width
    # After the keys are released you keep sliding (ground friction): about 0.06 s worth of
    # full speed - ~1 block at 17 b/s. So let go early enough that the slide ends inside
    # reach but no closer than KEEP_DISTANCE. (Releasing late at high speed slid us right
    # past the zealot, and turning back to it again and again made the camera circle.)
    slide = bps * SLIDE_TIME
    hit = hit_dist - 0.3                                   # furthest spot that still hits
    engage = min(hit, max(KEEP_DISTANCE + slide + 0.3, hit - ENGAGE_MARGIN))
    engage = max(1.2, engage)
    return {
        "reach": reach, "attack_speed": attack_speed, "move_speed": move_speed,
        "bps": bps, "engage": engage, "slide": slide, "source": source,
    }


_java = None


def read_player_stats():
    """Read reach / attack speed / movement speed attributes via Minescript's Java access."""
    global _java
    if _java is None:
        from java import JavaClass
        mc = JavaClass("net.minecraft.client.Minecraft").getInstance()
        attrs = JavaClass("net.minecraft.world.entity.ai.attributes.Attributes")
        _java = (mc, attrs)
    mc, attrs = _java
    p = mc.player

    def val(holder):
        v = p.getAttributeValue(holder)
        return float(getattr(v, "value", v))   # Java float comes back wrapped

    move = val(attrs.MOVEMENT_SPEED)
    try:
        if p.isSprinting():
            move /= 1.3     # sprinting adds +30%; report walking speed so it stays steady
    except Exception:
        pass
    return make_stats(val(attrs.ENTITY_INTERACTION_RANGE), val(attrs.ATTACK_SPEED),
                      move, "game")


def stats_reader():
    """Keeps state['stats'] up to date (weapon swaps, speed potions, etc.)."""
    last, warned = None, False
    while running and not stop_event.is_set():
        try:
            s = read_player_stats()
        except Exception as e:
            if not warned:
                m.echo(f"[zealotFarm] couldn't read player stats ({e}); using defaults")
                warned = True
            stop_event.wait(5.0)
            continue
        key = (round(s["reach"], 2), round(s["attack_speed"], 2), round(s["move_speed"], 4))
        if key != last:
            last = key
            m.echo(f"[zealotFarm] reach {s['reach']:.2f} | attack speed {s['attack_speed']:.2f} "
                   f"| move {s['move_speed']:.3f} "
                   f"({s['bps']:.1f} b/s) -> stop walking at {s['engage']:.2f} blocks")
        with lock:
            state["stats"] = s
        stop_event.wait(STATS_REFRESH)


def reset_state():
    with lock:
        state.clear()
        state.update(
            me=None,          # Motion of player's eye
            feet=None,        # player feet position (x, y, z)
            ghost_uuid=None,  # visible ghost the camera aims at
            ghost=None,       # Motion of its aim point
            chase=None,       # (uuid, feet pos, visible) ghost the mover walks to
            region=None,      # Region (cached blocks)
            look=None,        # look point along the path when no ghost is visible
            cam_yaw=0.0,
            cam_pitch=0.0,
            path_len=None,    # for debug output
            pause_until=0.0,  # no new target / movement until this time (after a kill)
            move_freeze_until=0.0,  # no walking until this time (KILL_MOVE_FREEZE)
            idle=False,       # nothing to do -> face / walk to idle_goal (set by mover)
            idle_goal=None,   # (x, y, z) of the current waypoint / idle point
            stats=make_stats(DEFAULT_REACH, DEFAULT_ATTACK_SPEED, DEFAULT_MOVE_SPEED, "defaults"),
        )
    hit_uuids.clear()
    dead.clear()
    unreachable.clear()
    special_uuids.clear()
    special_seen.clear()


# ---------------------------------------------------------------- math helpers
def wrap_deg(a):
    """Wrap an angle to [-180, 180)."""
    return (a + 180.0) % 360.0 - 180.0


def in_zone(entity, feet=None):
    """
    False for ghosts outside the farming area: x below MIN_X, or standing MAX_ABOVE
    blocks or more above the player's feet (when feet is given).
    """
    if MIN_X is not None and entity.position[0] < MIN_X:
        return False
    if MAX_ABOVE is not None and feet is not None and entity.position[1] - feet[1] >= MAX_ABOVE:
        return False
    return True


def angles_to(px, py, pz, tx, ty, tz):
    """Minecraft yaw/pitch from point p looking at point t."""
    dx, dy, dz = tx - px, ty - py, tz - pz
    horiz = math.hypot(dx, dz)
    yaw = -math.degrees(math.atan2(dx, dz))
    pitch = -math.degrees(math.atan2(dy, horiz))
    return yaw, max(-90.0, min(90.0, pitch))


def dist3(a, b):
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def hdist(a, b):
    return math.hypot(a[0] - b[0], a[2] - b[2])


def view_angle(eye, cam_yaw, cam_pitch, point):
    """Degrees between the camera's look direction and the direction to `point` (0..180)."""
    yr, pr = math.radians(cam_yaw), math.radians(cam_pitch)
    look = (-math.sin(yr) * math.cos(pr), -math.sin(pr), math.cos(yr) * math.cos(pr))
    d = (point[0] - eye[0], point[1] - eye[1], point[2] - eye[2])
    n = math.sqrt(d[0] ** 2 + d[1] ** 2 + d[2] ** 2)
    if n < 1e-6:
        return 0.0
    c = (look[0] * d[0] + look[1] * d[1] + look[2] * d[2]) / n
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def target_score(eye, cam_yaw, cam_pitch, point):
    """Priority score (lower = better): distance scaled up by how far off-camera it is."""
    ang = view_angle(eye, cam_yaw, cam_pitch, point)
    score = dist3(eye, point) * (1.0 + ANGLE_WEIGHT * ang / 180.0)
    if ang > VIEW_HALF_ANGLE:
        score += OFFSCREEN_PENALTY
    return score


def pick_target(candidates, current, score_of):
    """Best-scoring candidate, but keep `current` unless the new one wins by SWITCH_MARGIN."""
    if not candidates:
        return None
    best = min(candidates, key=score_of)
    cur = next((c for c in candidates if c.uuid == current), None)
    if cur is not None and cur is not best and score_of(cur) - score_of(best) < SWITCH_MARGIN:
        return cur
    return best


def smoothstep(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


class SmoothNoise:
    """Continuous, low-frequency noise (sum of detuned sines) - no per-frame jitter."""

    def __init__(self, amp, freq):
        self.amp = amp
        self.parts = [(random.uniform(0, 2 * math.pi), freq * random.uniform(0.6, 1.4), w)
                      for w in (1.0, 0.5, 0.25)]

    def __call__(self, t):
        s = sum(w * math.sin(2 * math.pi * f * t + ph) for ph, f, w in self.parts)
        return self.amp * s / 1.75


class Motion:
    """
    Tracks a position that only updates 20x/sec (game ticks) and predicts where it is
    *right now*, so the camera aims at a smoothly moving point instead of a stepping one.
    """

    def __init__(self, p, now):
        self.p, self.t, self.v = tuple(p), now, (0.0, 0.0, 0.0)

    def update(self, p, now):
        p = tuple(p)
        if p != self.p:
            dt = now - self.t
            if 0.01 < dt < 0.5:
                raw = [(a - b) / dt for a, b in zip(p, self.p)]
                self.v = tuple(0.6 * v + 0.4 * r for v, r in zip(self.v, raw))
            else:
                self.v = (0.0, 0.0, 0.0)
            self.p, self.t = p, now
        elif now - self.t > 0.15:   # hasn't moved for a few ticks -> stopped
            self.v = (0.0, 0.0, 0.0)

    def predict(self, now):
        dt = min(now - self.t, 0.1)
        return tuple(a + v * dt for a, v in zip(self.p, self.v))


# ---------------------------------------------------------------- blocks / world
PASS, STAND, DANGER, UNKNOWN = 1, 2, 4, 8   # flag bits per block
# Half-height blocks you can walk up without jumping (Minecraft auto-steps 0.6 blocks):
#   STEP     = bottom slab or bottom-half stairs
#   STEP_ANY = can be stepped onto from any side (slab); otherwise only walking in the
#              stair's facing direction (up the low side), stored in bits 5-6
STEP, STEP_ANY = 16, 128
_FACING = {"north": 0, "east": 1, "south": 2, "west": 3}
_FACE_DIR = [(0, -1), (1, 0), (0, 1), (-1, 0)]   # (dx, dz) you walk to go up each facing


def step_bits(block):
    name = block_id(block)
    if "[" not in block:
        return 0
    props = dict(kv.split("=", 1) for kv in block.split("[", 1)[1].rstrip("]").split(",")
                 if "=" in kv)
    if name.endswith("_slab") and props.get("type") == "bottom":
        return STEP | STEP_ANY
    if name.endswith("_stairs") and props.get("half") == "bottom":
        d = _FACING.get(props.get("facing"))
        if d is not None:
            return STEP | (d << 5)
    return 0

_PASSABLE = {
    "air", "cave_air", "void_air", "light", "structure_void", "water", "bubble_column",
    "short_grass", "grass", "tall_grass", "fern", "large_fern", "dead_bush", "seagrass",
    "tall_seagrass", "kelp", "kelp_plant", "vine", "glow_lichen", "sculk_vein", "ladder",
    "torch", "wall_torch", "soul_torch", "soul_wall_torch", "redstone_torch",
    "redstone_wall_torch", "rail", "redstone_wire", "lever", "tripwire", "tripwire_hook",
    "snow", "sugar_cane", "wheat", "carrots", "potatoes", "beetroots", "nether_wart",
    "dandelion", "poppy", "blue_orchid", "allium", "azure_bluet", "oxeye_daisy",
    "cornflower", "lily_of_the_valley", "wither_rose", "sunflower", "lilac", "rose_bush",
    "peony", "torchflower", "pink_petals", "brown_mushroom", "red_mushroom",
    "crimson_roots", "warped_roots", "nether_sprouts", "hanging_roots", "spore_blossom",
    "cobweb", "fire", "soul_fire", "sweet_berry_bush", "powder_snow", "lava",
}
_PASSABLE_SUFFIX = ("_button", "_pressure_plate", "_sign", "_banner", "_carpet",
                    "_sapling", "_torch", "_rail", "_tulip", "_coral_fan", "_coral")
_DANGER = {"lava", "fire", "soul_fire", "cobweb", "sweet_berry_bush", "powder_snow",
           "magma_block", "cactus", "wither_rose"}
_NOT_STANDABLE_SUFFIX = ("_fence", "_wall", "_fence_gate")
_flag_cache = {}
_learned = set()        # block ids found to be walk-through at runtime


def block_id(block):
    name = block.split("[", 1)[0]
    return name.split(":", 1)[1] if ":" in name else name


def block_flags(block):
    if not isinstance(block, str):   # None = unloaded/unknown block
        return UNKNOWN               # can't walk on/through it, but doesn't block sight
    f = _flag_cache.get(block)
    if f is not None:
        return f
    name = block_id(block)
    passable = (name in _PASSABLE or name in _learned or name in EXTRA_PASSABLE
                or name.endswith(_PASSABLE_SUFFIX))
    f = PASS if passable else 0
    if not passable and not name.endswith(_NOT_STANDABLE_SUFFIX):
        f |= STAND
    if name in _DANGER:
        f |= DANGER
    if not passable:
        f |= step_bits(block)
    _flag_cache[block] = f
    return f


class Region:
    """Cached block flags for a box around the player (one block-fetch call)."""

    def __init__(self, min_pos, lengths, blocks, center, now, source, none_is_air=False):
        self.x0, self.y0, self.z0 = (int(v) for v in min_pos)
        self.lx, self.ly, self.lz = lengths
        if none_is_air:
            # get_block_region sends air as None (Minescript's setAir stores null)
            air = block_flags("minecraft:air")
            self.flags = bytes(air if b is None else block_flags(b) for b in blocks)
        else:
            self.flags = bytes(block_flags(b) for b in blocks)
        self.known = sum(1 for f in self.flags if not f & UNKNOWN) / max(1, len(self.flags))
        self.sample = next((b for b in blocks if isinstance(b, str)), None)
        self.center = center
        self.t = now
        self.source = source

    def flag(self, x, y, z):
        xi, yi, zi = x - self.x0, y - self.y0, z - self.z0
        if 0 <= xi < self.lx and 0 <= yi < self.ly and 0 <= zi < self.lz:
            return self.flags[xi + zi * self.lx + yi * self.lx * self.lz]
        return UNKNOWN   # outside the cached box

    def passable(self, x, y, z):
        return self.flag(x, y, z) & PASS

    def see_through(self, x, y, z):
        return self.flag(x, y, z) & (PASS | UNKNOWN)

    def walkable(self, x, y, z):
        """Player can stand with feet in (x, y, z)."""
        f = self.flag(x, y, z)
        return ((f & PASS) and not (f & DANGER) and self.passable(x, y + 1, z)
                and (self.flag(x, y - 1, z) & STAND) and not (self.flag(x, y - 1, z) & DANGER))


_use_region_api = True
_region_warned = False


def fetch_region(feet, now):
    """
    Fetch blocks around the player. Tries get_block_region (fast, one call); if it's
    missing or returns mostly empty data (seen on Minescript 5.0 betas), falls back to
    the older getblocklist over a smaller box.
    """
    global _use_region_api, _region_warned
    fx, fy, fz = (math.floor(v) for v in feet)
    center = (fx, fy, fz)
    if _use_region_api:
        # full radius first; if chunks out there aren't loaded yet, a smaller box
        for radius in (REGION_RADIUS, min(REGION_RADIUS, 24)):
            try:
                p1 = (fx - radius, fy + REGION_Y[0], fz - radius)
                p2 = (fx + radius, fy + REGION_Y[1], fz + radius)
                br = m.get_block_region(p1, p2)
            except AttributeError:
                _use_region_api = False        # this Minescript has no get_block_region
                m.echo("[zealotFarm] get_block_region not available; using getblocklist")
                break
            except Exception as e:
                if not _region_warned:
                    _region_warned = True
                    m.echo(f"[zealotFarm] get_block_region failed at radius {radius} ({e})")
                continue
            # air comes back as None (not "unknown"): Minescript's region reader stores
            # null for air blocks, and refuses outright if chunks aren't loaded
            return Region(br.min_pos, (br.x_length, br.y_length, br.z_length), br.blocks,
                          center, now, "get_block_region", none_is_air=True)
        # (this time only - get_block_region is tried again on the next refresh)

    r = FALLBACK_RADIUS
    x0, y0, z0 = fx - r, fy + REGION_Y[0], fz - r
    lx, ly, lz = 2 * r + 1, REGION_Y[1] - REGION_Y[0] + 1, 2 * r + 1
    positions = [[x0 + xi, y0 + yi, z0 + zi]
                 for yi in range(ly) for zi in range(lz) for xi in range(lx)]
    blocks = m.getblocklist(positions)
    return Region((x0, y0, z0), (lx, ly, lz), blocks, center, now, "getblocklist")


def learn_passable(region, feet_points):
    """
    Any block an entity's body is inside can't be solid (e.g. a decorative "mist" block).
    Looks at the cell at mid-body height of each entity; if the cache calls it solid,
    reads the real block id and remembers it as walk-through. Returns True if it
    learned something (the block cache should then be rebuilt).
    """
    learned = False
    for p in feet_points:
        x, y, z = math.floor(p[0]), math.floor(p[1] + 0.9), math.floor(p[2])
        if region.flag(x, y, z) & (PASS | UNKNOWN):
            continue
        try:
            b = m.getblock(x, y, z)
        except Exception:
            continue
        if not isinstance(b, str):
            continue
        name = block_id(b)
        if name in _learned:
            continue
        _learned.add(name)
        _flag_cache.clear()
        learned = True
        m.echo(f"[zealotFarm] '{name}' is walk-through - no longer pathing around it")
    return learned


def clear_walk(region, feet, target, y):
    """
    True if the player (0.6 wide) can walk in a straight line from feet to target with
    feet staying at block height y the whole way (no jumps, drops or obstacles).
    """
    dx, dz = target[0] - feet[0], target[2] - feet[2]
    d = math.hypot(dx, dz)
    if d < 1e-6:
        return True
    ux, uz = dx / d, dz / d
    px, pz = -uz * 0.3, ux * 0.3          # half the player's width, sideways
    steps = max(1, int(d / 0.3))
    for i in range(1, steps + 1):
        cx, cz = feet[0] + dx * i / steps, feet[2] + dz * i / steps
        for ox, oz in ((0.0, 0.0), (px, pz), (-px, -pz)):
            if not region.walkable(math.floor(cx + ox), y, math.floor(cz + oz)):
                return False
    return True


def line_of_sight(region, a, b):
    """
    3D DDA voxel walk from a to b. True if no solid block is in the way.
    Partial blocks (slabs, fences, glass...) count as solid, same as for attacking.
    """
    x, y, z = (math.floor(v) for v in a)
    ex, ey, ez = (math.floor(v) for v in b)
    d = [b[0] - a[0], b[1] - a[1], b[2] - a[2]]
    step, t_max, t_delta = [], [], []
    for i, (cell, pos) in enumerate(((x, a[0]), (y, a[1]), (z, a[2]))):
        if d[i] > 0:
            step.append(1)
            t_max.append((cell + 1 - pos) / d[i])
            t_delta.append(1 / d[i])
        elif d[i] < 0:
            step.append(-1)
            t_max.append((cell - pos) / d[i])
            t_delta.append(-1 / d[i])
        else:
            step.append(0)
            t_max.append(math.inf)
            t_delta.append(math.inf)
    cell = [x, y, z]
    for _ in range(200):
        if cell == [ex, ey, ez]:
            return True
        i = t_max.index(min(t_max))
        if t_max[i] > 1.0:
            return True
        cell[i] += step[i]
        t_max[i] += t_delta[i]
        if cell != [ex, ey, ez] and not region.see_through(*cell):
            return False
    return True


def feet_cell(region, p):
    x, y, z = math.floor(p[0]), math.floor(p[1] + 0.001), math.floor(p[2])
    if not region.passable(x, y, z):   # standing on a slab/stair top
        y += 1
    return (x, y, z)


_DIRS = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]


def can_step_up(region, x, y, z, dx, dz):
    """
    True if, standing with feet in (x, y, z), walking (dx, dz) steps up onto a
    half-height block in (x+dx, y, z+dz) without jumping. Cardinal moves only.
    """
    if dx != 0 and dz != 0:
        return False
    nx, nz = x + dx, z + dz
    f = region.flag(nx, y, nz)
    if not f & STEP or f & UNKNOWN:
        return False
    if not f & STEP_ANY and _FACE_DIR[(f >> 5) & 3] != (dx, dz):
        return False                       # walking into the stair's tall side
    # head rises half a block on the way up, and we must fit standing on top
    return region.passable(x, y + 2, z) and region.walkable(nx, y + 1, nz)


def neighbors(region, c):
    x, y, z = c
    for dx, dz in _DIRS:
        nx, nz = x + dx, z + dz
        diag = dx != 0 and dz != 0
        base = 1.414 if diag else 1.0
        if diag and not (region.passable(x + dx, y, z) and region.passable(x + dx, y + 1, z)
                         and region.passable(x, y, z + dz) and region.passable(x, y + 1, z + dz)):
            continue   # no corner cutting
        if region.walkable(nx, y, nz):
            yield (nx, y, nz), base
        # no jumping, so full-block rises are walls - but half-height blocks (bottom slabs,
        # stairs walked up their low side) are auto-stepped like on a staircase
        elif can_step_up(region, x, y, z, dx, dz):
            yield (nx, y + 1, nz), base + 0.3
        elif region.passable(nx, y, nz) and region.passable(nx, y + 1, nz):
            for k in range(1, MAX_DROP + 1):           # walk off an edge and fall
                if region.walkable(nx, y - k, nz):
                    yield (nx, y - k, nz), base + 0.4 * k
                    break
                if not region.passable(nx, y - k, nz):
                    break


def astar(region, start, goal_pos, reach, see=None, partial=False):
    """
    A* over walkable cells to any cell within `reach` (horizontal) of goal_pos.
    `see`: optional list of points (on the zealot) - a goal cell must also have line of
    sight from eye height to one of them, so a zealot right behind a wall isn't "reached"
    from our side of the wall; the path goes around to where it can actually be hit.
    """
    gx, gy, gz = goal_pos

    def h(c):
        return math.hypot(c[0] + 0.5 - gx, c[2] + 0.5 - gz) + abs(c[1] - gy) * 0.5

    def is_goal(c):
        if math.hypot(c[0] + 0.5 - gx, c[2] + 0.5 - gz) > reach or abs(c[1] - gy) > 1.5:
            return False
        if see is None:
            return True
        eye = (c[0] + 0.5, c[1] + EYE_HEIGHT, c[2] + 0.5)
        return any(line_of_sight(region, eye, p) for p in see)

    def trace(c):
        path = []
        while c is not None:
            path.append(c)
            c = came[c]
        return path[::-1]

    g = {start: 0.0}
    came = {start: None}
    heap = [(h(start), 0.0, start)]
    expanded = 0
    best, best_h = start, h(start)   # closest cell found so far (for partial paths)
    while heap and expanded < PATH_NODE_LIMIT:
        _, gc, c = heapq.heappop(heap)
        if gc > g[c]:
            continue
        if is_goal(c):
            return trace(c)
        hc = h(c)
        if hc < best_h:
            best, best_h = c, hc
        expanded += 1
        for n, cost in neighbors(region, c):
            ng = gc + cost
            if ng < g.get(n, math.inf):
                g[n] = ng
                came[n] = c
                heapq.heappush(heap, (ng + h(n), ng, n))
    if partial and best != start and best_h < h(start) - 2.0:
        return trace(best)       # can't reach it yet: get as close as we can
    return None


# ---------------------------------------------------------------- special zealots
_SPECIAL_NAME_RE = "(?i).*" + SPECIAL_NAME.replace("(?i)", "") + ".*"


def find_specials():
    """
    UUIDs of Special Zealots in range. Two independent checks:
      1. the enderman's NBT says it's carrying an end portal frame (carriedBlockState)
      2. a nametag armor stand reading "Special Zealot" is floating above an enderman
    """
    found = set()
    zealots = []
    try:
        zealots = m.entities(type=GHOST_TYPE, max_distance=SCAN_RADIUS, nbt=True)
        for z in zealots:
            if (z.nbt and SPECIAL_BLOCK in z.nbt) or (z.name and re.search(SPECIAL_NAME, z.name)):
                found.add(z.uuid)
    except Exception:
        pass
    try:
        tags = m.entities(type="entity.minecraft.armor_stand", name=_SPECIAL_NAME_RE,
                          max_distance=SCAN_RADIUS + 4)
    except Exception:
        tags = []
    for t in tags:
        tx, ty, tz = t.position
        best, best_d = None, 1.2           # tag must be within 1.2 blocks sideways
        for z in zealots:
            zx, zy, zz = z.position
            d = math.hypot(tx - zx, tz - zz)
            if d < best_d and -0.5 <= ty - zy <= 4.5:
                best, best_d = z, d
        if best is not None:
            found.add(best.uuid)
    return found


def alert_sound():
    """Client-side ding (a /playsound command would be sent to the server and fail)."""
    if not SPECIAL_SOUND:
        return
    try:
        from java import JavaClass
        mc = JavaClass("net.minecraft.client.Minecraft").getInstance()
        snd = JavaClass("net.minecraft.sounds.SoundEvents").EXPERIENCE_ORB_PICKUP
        mc.player.playSound(snd, 1.0, 0.6)
    except Exception:
        pass   # sound is just a nice-to-have


def special_watcher():
    """Keeps special_uuids up to date and announces new Special Zealots."""
    while running and not stop_event.is_set():
        found = find_specials()
        new = found - special_seen
        with lock:
            special_uuids.clear()
            special_uuids.update(found)
            special_seen.update(found)
        if new:
            m.echo(f"[zealotFarm] SPECIAL ZEALOT spotted! Going for it.")
            alert_sound()
        fast = time.perf_counter() - special_alert < 15.0   # chat said one spawned
        stop_event.wait(SPECIAL_CHECK / 2 if fast else SPECIAL_CHECK)


# ---------------------------------------------------------------- scanner thread
def scanner():
    """Player/ghost positions, block cache, line-of-sight, target choice, kill counting."""
    global running, mobs_killed, specials_killed
    prev_pos = None
    region = None
    last_debug = 0.0
    locked = None          # uuid of the ghost we're committed to (LOCK_TARGET)
    last_seen = 0.0        # when the locked ghost was last in line of sight
    clear_empty = None     # route: when the waypoint area was first seen with nothing left
    while running and not stop_event.is_set():
        now = time.perf_counter()
        try:
            me = m.player_position()
            ghosts = m.entities(type=GHOST_TYPE, max_distance=SCAN_RADIUS, sort="nearest")
            if (region is None or now - region.t > REGION_REFRESH
                    or hdist(me, region.center) > (10 if region.source == "get_block_region" else 6)
                    or abs(me[1] - region.center[1]) > 3):
                region = fetch_region(me, now)
            if LEARN_PASSABLE:
                bodies = [me] + [g.position for g in ghosts[:4]]
                if learn_passable(region, bodies):
                    region = fetch_region(me, now)
        except Exception as e:
            m.echo(f"scan failed: {e}")
            stop_event.wait(0.2)
            continue

        # teleport / warp detection
        if prev_pos is not None and any(abs(a - b) > threshold for a, b in zip(me, prev_pos)):
            m.echo("Sudden position change detected! Stopping script.")
            running = False
            stop_event.set()
            break
        prev_pos = me

        eye = (me[0], me[1] + EYE_HEIGHT, me[2])
        # ghosts we've already killed (body still playing the death animation) are ignored
        with lock:
            in_scan = {g.uuid: g for g in ghosts}
            for u, t_hit in list(dead.items()):
                g = in_scan.get(u)
                if g is None or now - t_hit > 3.0:
                    del dead[u]                      # body gone
                elif now - t_hit > HIT_CONFIRM and g.health is not None and g.health > 0:
                    del dead[u]                      # swing didn't kill it - fair game again
            dead_now = set(dead)
            specials = set(special_uuids)
            heading = state["look"]                 # next point on the walking path
            pass_reach = state["stats"]["reach"] + PASS_EXTRA_REACH
            aim_cur = state["ghost_uuid"]           # zealot the camera is on right now
        # coming up on a stop: start clearing its area now, while still walking in
        if route is not None and route.traveling() and WAYPOINT_CLEAR_RADIUS > 0:
            _, sp, is_stop = route.points[route.i]
            if (is_stop and hdist(me, sp) <= max(STOP_ENGAGE_DIST, WAYPOINT_ARRIVE)
                    and abs(me[1] - sp[1]) < 3):
                route.start_clear(now)
        traveling = route is not None and route.traveling()
        clearing = route is not None and not traveling
        fight_on_way = traveling and TRAVEL_FIGHT
        if fight_on_way:
            # zealots met on the way: near us and not behind (relative to where we're
            # walking); the one we're locked on stays wanted until it gets too far away
            heading = heading or route.current()
            reach_now = pass_reach - PASS_EXTRA_REACH

            def wanted(g):
                d = hdist(g.position, me)
                if g.uuid == locked:
                    return d <= TRAVEL_LEASH
                if d <= reach_now:
                    return True
                return (d <= TRAVEL_ENGAGE_RADIUS
                        and ahead(me, heading, g.position, TRAVEL_ENGAGE_ANGLE))
        elif traveling:
            # only zealots we're walking past: in reach and roughly ahead of us
            heading = heading or route.current()

            def wanted(g):
                d = hdist(g.position, me)
                if g.uuid == aim_cur:
                    # already swinging at it: stay on it while it's still in reach, even
                    # once we've walked past it (no flicking away mid-swing)
                    return d <= pass_reach + 1.0
                return d <= pass_reach and ahead(me, heading, g.position, PASS_ANGLE)
        elif clearing:
            def wanted(g):
                return hdist(g.position, route.current()) <= WAYPOINT_CLEAR_RADIUS
        else:
            def wanted(g):
                return True
        alive = [g for g in ghosts
                 if (g.health is None or g.health > 0) and g.uuid not in dead_now
                 and in_zone(g, me)
                 and (g.uuid in specials or (g.uuid == locked and not fight_on_way)
                      or wanted(g))]
        by_uuid = {g.uuid: g for g in alive}

        # line of sight: try the preferred aim height, then head, then legs
        visible = {}
        check = alive[:12]
        for g in alive:
            if (g.uuid == locked or g.uuid in specials) and g not in check:
                check.append(g)             # always test the locked zealot and specials
        for gh in check:
            pos = gh.lerp_position or gh.position
            for hgt in (TARGET_HEIGHT, 2.4, 0.6):   # body, head, legs
                pt = (pos[0], pos[1] + hgt, pos[2])
                if line_of_sight(region, eye, pt):
                    visible[gh.uuid] = pt
                    break

        with lock:
            # kill counting: a ghost we hit is gone from the scan
            for u in list(hit_uuids):
                if u not in in_scan:            # count once the body is actually gone
                    hit_uuids.discard(u)
                    mobs_killed += 1
                    if u in special_seen:
                        specials_killed += 1
                        m.echo(f"SPECIAL ZEALOT down! Specials: {specials_killed} | "
                               f"Kills: {mobs_killed}")
                    else:
                        m.echo(f"Zealot down. Kills: {mobs_killed}")

            cam_yaw, cam_pitch = state["cam_yaw"], state["cam_pitch"]

            # the attacker may have landed a kill while we were scanning
            if any(g.uuid in dead for g in alive):
                alive = [g for g in alive if g.uuid not in dead]
                by_uuid = {g.uuid: g for g in alive}

            def score_of(g):
                pos = g.lerp_position or g.position
                pt = visible.get(g.uuid, (pos[0], pos[1] + TARGET_HEIGHT, pos[2]))
                s = target_score(eye, cam_yaw, cam_pitch, pt)
                if SPECIAL_PRIORITY and g.uuid in specials:
                    s -= SPECIAL_SCORE_BONUS
                return s

            # zealots we couldn't reach are left alone for SKIP_TIME, then tried again
            for u, t in list(unreachable.items()):
                if now - t > SKIP_TIME or u not in in_scan:
                    del unreachable[u]
            if locked in unreachable:
                if locked in specials:
                    m.echo("[zealotFarm] can't reach the special zealot - "
                           "farming others for a bit")
                locked = None
            pickable = [g for g in alive if g.uuid not in unreachable]
            hunt = [g for g in pickable if g.uuid in specials]

            cur = state["ghost_uuid"]
            # locked ghost vanished after we hit it = killed (when ONE_HIT_KILL is off)
            if (locked is not None and locked not in by_uuid and locked in hit_uuids
                    and now >= state["pause_until"]):     # (attacker may have started it)
                state["pause_until"] = now + random.uniform(*KILL_PAUSE)
                state["move_freeze_until"] = now + KILL_MOVE_FREEZE
            if now < state["pause_until"]:
                # short human pause after a kill: no aim target, no walking
                locked, chosen, walk = None, None, None
            elif traveling and not TRAVEL_FIGHT and not (SPECIAL_PRIORITY and hunt):
                # walking the route: aim at a zealot we're passing (if any) but never walk
                # to one - the mover keeps heading for the waypoint
                locked, walk = None, None
                chosen = pick_target([g for g in pickable if g.uuid in visible and wanted(g)],
                                     cur, score_of)
            elif LOCK_TARGET:
                # keep the locked ghost until it dies / leaves range / stays hidden too long
                # (while travelling, a hidden one is dropped quickly and the walk goes on)
                give_up = (TRAVEL_HIDDEN_GIVE_UP if fight_on_way and locked not in specials
                           else LOCK_GIVE_UP)
                if locked is not None:
                    if locked not in by_uuid:
                        locked = None
                    elif locked in visible:
                        last_seen = now
                    elif now - last_seen > give_up:
                        unreachable[locked] = now   # chased it too long - skip it a while
                        if locked in specials:
                            m.echo("[zealotFarm] can't reach the special zealot - "
                                   "farming others for a bit")
                        locked = None
                # a Special Zealot showed up: drop whatever we're on and go for it
                if SPECIAL_PRIORITY and hunt and locked not in specials:
                    locked, last_seen = min(hunt, key=score_of).uuid, now
                if locked is None:
                    seen = [g for g in pickable if g.uuid in visible]
                    # travelling: only zealots we can actually see (no detours around walls
                    # after hidden ones); otherwise visible first, then hidden
                    pool = seen if fight_on_way else (seen or pickable)
                    pick = min(pool, key=score_of) if pool else None
                    if pick is not None:
                        locked, last_seen = pick.uuid, now
                target = by_uuid.get(locked)
                chosen = target if target is not None and locked in visible else None
                walk = target
            else:
                # aim target: best-scoring VISIBLE ghost (on-screen beats behind you)
                chosen = pick_target([g for g in pickable if g.uuid in visible], cur, score_of)
                # walk target: the visible ghost, otherwise the best-scoring hidden one
                walk = chosen
                if walk is None and pickable and not fight_on_way:
                    prev = state["chase"][0] if state["chase"] else None
                    walk = pick_target(pickable, prev, score_of)

            if chosen is None:
                state["ghost_uuid"], state["ghost"] = None, None
            elif chosen.uuid != cur or state["ghost"] is None:
                state["ghost_uuid"], state["ghost"] = chosen.uuid, Motion(visible[chosen.uuid], now)
            else:
                state["ghost"].update(visible[chosen.uuid], now)

            state["chase"] = (walk.uuid, tuple(walk.position), walk.uuid in visible) if walk else None

            # at a waypoint: move on once it's been clear for a moment, or time is up
            # (a Special Zealot being chased is always finished first)
            if clearing:
                hunting_special = locked is not None and locked in specials
                if walk is None and now >= state["pause_until"]:
                    clear_empty = clear_empty or now
                else:
                    clear_empty = None
                if clear_empty is not None and now - clear_empty > STOP_DONE_DELAY:
                    route.finish_clear("cleared")
                elif now - route.clear_start > WAYPOINT_CLEAR_MAX and not hunting_special:
                    route.finish_clear("clear time up")
                if route.traveling():
                    locked, clear_empty = None, None
                    state["chase"] = None

            if state["me"] is None:
                state["me"] = Motion(eye, now)
            else:
                state["me"].update(eye, now)
            state["feet"] = tuple(me)
            state["region"] = region
            path_len = state["path_len"]

        if DEBUG and now - last_debug > 3.0:
            last_debug = now
            where = ""
            if route is not None:
                where = (f"route={route.phase} wp={route.points[route.i][0]} "
                         f"({hdist(me, route.current()):.0f}m) ")
            m.echo(f"[zealotFarm] {where}zealots={len(alive)} visible={len(visible)} "
                   f"path={path_len} blocks={region.source} {region.known:.0%} known "
                   f"(e.g. {region.sample})")

        stop_event.wait(0.03)


# ---------------------------------------------------------------- mover thread
_keys = {}


def set_key(name, pressed):
    if _keys.get(name) != pressed:
        _keys[name] = pressed
        getattr(m, "player_press_" + name)(pressed)


def release_movement():
    for k in ("forward", "backward", "left", "right", "jump", "sprint"):
        set_key(k, False)


def steer(move_yaw, cam_yaw, allow_back=True, sprint=True):
    """
    Press WASD so we move toward move_yaw regardless of where the camera is looking.
    If the direction is behind the camera and allow_back is False, stand still instead
    (lets the camera turn around first, like a person would, instead of backpedaling).
    """
    rel = wrap_deg(move_yaw - cam_yaw)
    if abs(rel) > BACKPEDAL_ANGLE and not allow_back:
        for k in ("forward", "backward", "left", "right", "sprint"):
            set_key(k, False)
        return
    forward = abs(rel) < 67.5
    set_key("forward", forward)
    set_key("backward", abs(rel) > 112.5)
    set_key("right", 22.5 < rel < 157.5)
    set_key("left", -157.5 < rel < -22.5)
    # Minecraft only sprints while W is held, so sprint only when moving forward-ish.
    set_key("sprint", SPRINT and sprint and forward)


def wp_center(wp):
    return (wp[0] + 0.5, wp[1], wp[2] + 0.5)


def advance_waypoint(path, idx, feet, bps):
    """
    Skip every waypoint we've already reached or walked past, so we never turn back
    toward one. A waypoint counts as passed when we're close to it, or when we're
    beyond it in the direction of the next waypoint. The height check is loose
    (-0.6 to +1.8) so being mid-jump doesn't count as "not there yet".
    """
    reach = 0.4 + bps * 0.03          # faster movement -> switch a bit earlier
    while idx < len(path) - 1:
        c, n = wp_center(path[idx]), wp_center(path[idx + 1])
        dy = feet[1] - c[1]
        d = hdist(feet, c)
        close = d < reach and -0.6 < dy < 1.8
        sx, sz = n[0] - c[0], n[2] - c[2]
        passed = d < 1.5 and ((feet[0] - c[0]) * sx + (feet[2] - c[2]) * sz) > 0
        if close or passed:
            idx += 1
        else:
            break
    return idx


class Route:
    """
    Walks ROUTE in order (looping). Two phases:
      "travel": goal() gives the waypoint to walk to; reaching it starts "clear" (or moves
                straight on if WAYPOINT_CLEAR_RADIUS is 0). Walking toward it with no
                progress for WAYPOINT_TIMEOUT seconds skips it.
      "clear":  goal() gives None (stand and fight); the scanner calls finish_clear()
                once nothing is left near the waypoint or WAYPOINT_CLEAR_MAX runs out.
    """

    def __init__(self, feet, points=None):
        # points: [(label, (x, y, z), stop)] - stop=True means clear zealots there;
        # stop=False points (from a recorded route) are just walked through
        if points is None:
            # built-in WAYPOINTS: middle of each block, and every one is a stop
            points = [(n, (WAYPOINTS[n][0] + 0.5, WAYPOINTS[n][1], WAYPOINTS[n][2] + 0.5), True)
                      for n in ROUTE]
        self.points = points
        # start at whichever waypoint is nearest to where F6 was pressed
        self.i = min(range(len(self.points)), key=lambda k: dist3(feet, self.points[k][1]))
        self.prev = tuple(feet)
        self.phase = "travel"
        self.clear_start = 0.0
        self._reset_progress()
        m.echo(f"[zealotFarm] route: starting at waypoint {self.points[self.i][0]} "
               f"({len(self.points)} points)")

    def upcoming(self, n=4):
        """Positions of the next n waypoints after the current one (camera look-ahead)."""
        return [self.points[(self.i + k) % len(self.points)][1] for k in range(1, n + 1)]

    def traveling(self):
        return self.phase == "travel"

    def finish_clear(self, why):
        if self.phase == "clear":
            self.phase = "travel"
            self.advance(why)

    def _reset_progress(self):
        self.best = math.inf
        self.walked = 0.0             # walking time since the last progress
        self.last_call = None

    def current(self):
        return self.points[self.i][1]

    def segment(self):
        return self.prev, self.current()

    def advance(self, why, quiet=False):
        n, p, _ = self.points[self.i]
        self.prev = p
        self.i = (self.i + 1) % len(self.points)
        self._reset_progress()
        if not quiet:
            m.echo(f"[zealotFarm] waypoint {n} {why} -> heading to {self.points[self.i][0]}")

    def start_clear(self, now):
        """Begin clearing around the current stop (on the way in - no need to stand on it)."""
        if self.phase != "clear":
            self.phase, self.clear_start = "clear", now

    def _keep_moving(self, feet):
        """While clearing with nothing to hit: head for the stop, or past it to the next point."""
        wp = self.current()
        if hdist(feet, wp) > WAYPOINT_ARRIVE:
            return wp
        return self.points[(self.i + 1) % len(self.points)][1]

    def goal(self, feet, now):
        if self.phase == "clear":
            # nothing to fight right now: keep walking instead of standing on the stop
            # (the scanner moves on as soon as the area is empty)
            return self._keep_moving(feet)
        for _ in range(len(self.points)):
            _, wp, stop = self.points[self.i]
            d = hdist(feet, wp)
            level = abs(feet[1] - wp[1]) < 1.5
            if stop and d < WAYPOINT_ARRIVE and level:
                if WAYPOINT_CLEAR_RADIUS > 0:
                    self.start_clear(now)
                    return self._keep_moving(feet)
                self.advance("reached")
                continue
            if not stop and level:
                # walk-through point: count it once we're close, or once we're already
                # nearer the next point than it is (cut the corner, don't double back)
                nxt = self.points[(self.i + 1) % len(self.points)][1]
                if d < max(WAYPOINT_ARRIVE, 2.0) or (d < 5.0 and hdist(feet, nxt) < hdist(wp, nxt)):
                    self.advance("passed", quiet=True)
                    continue
            break
        wp = self.current()
        d = hdist(feet, wp)
        # progress watchdog (fighting time doesn't count: goal() isn't called then)
        if self.last_call is not None and now - self.last_call < 0.5:
            self.walked += now - self.last_call
        self.last_call = now
        if d < self.best - 1.0:
            self.best, self.walked = d, 0.0
        elif self.walked > WAYPOINT_TIMEOUT:
            self.advance("unreachable (skipped)")
        return self.current()


route = None


def load_recorded_route(name):
    """
    Waypoints from a waypointTracker.py recording (routes/<name>.json) as Route points,
    or None if there's no such file. A route that doesn't end where it started is walked
    there and back (ping-pong) instead of looping.
    """
    import json
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "routes",
                        name if name.endswith(".json") else name + ".json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    except Exception as e:
        m.echo(f"[zealotFarm] couldn't read {path} ({e})")
        return None
    wps = data.get("waypoints") or []
    if len(wps) < 2:
        m.echo(f"[zealotFarm] {os.path.basename(path)} has fewer than 2 waypoints - ignoring it")
        return None
    pts, stop_n = [], 0
    for k, w in enumerate(wps):
        if w.get("stop"):
            stop_n += 1
            label = f"stop {stop_n}"
        else:
            label = f"#{k + 1}"
        pts.append((label, (float(w["x"]), float(w["y"]), float(w["z"])), bool(w.get("stop"))))
    if not data.get("loop"):
        pts = pts + pts[-2:0:-1]          # walk back the same way
    m.echo(f"[zealotFarm] following recorded route {os.path.basename(path)}: "
           f"{len(wps)} waypoints, {stop_n} stops, "
           f"{'loop' if data.get('loop') else 'there and back'}")
    return pts


def ahead(feet, toward, pos, max_angle):
    """True if pos is within max_angle degrees (sideways) of the direction feet -> toward."""
    ax, az = toward[0] - feet[0], toward[2] - feet[2]
    bx, bz = pos[0] - feet[0], pos[2] - feet[2]
    na, nb = math.hypot(ax, az), math.hypot(bx, bz)
    if na < 1e-6 or nb < 1e-6:
        return True
    c = (ax * bx + az * bz) / (na * nb)
    return math.degrees(math.acos(max(-1.0, min(1.0, c)))) <= max_angle


def route_beyond():
    """
    Recorded routes have closely spaced walk-through points: let the camera look past the
    current one along the next few, so it doesn't swing at every point. Not past a stop.
    """
    if route is None or not route.traveling() or route.points[route.i][2]:
        return []
    out = []
    for k in range(1, 5):
        _, p, stop = route.points[(route.i + k) % len(route.points)]
        out.append(p)
        if stop:
            break
    return out


def look_ahead(feet, points, dist):
    """
    Point `dist` blocks (horizontally) ahead along feet -> points[0] -> points[1] ...,
    extended straight past the last point if the line is shorter. Returned at eye height
    of the point it lands on, so the camera looks where we're going, not at our feet.
    """
    px, py, pz = feet
    left = dist
    last_dir = None
    for q in points:
        dx, dz = q[0] - px, q[2] - pz
        seg = math.hypot(dx, dz)
        if seg > 1e-6:
            last_dir = (dx / seg, dz / seg)
            if seg >= left:
                t = left / seg
                return (px + dx * t, py + (q[1] - py) * t + EYE_HEIGHT, pz + dz * t)
            left -= seg
        px, py, pz = q
    if last_dir is None:
        return None
    return (px + last_dir[0] * left, py + EYE_HEIGHT, pz + last_dir[1] * left)


def mover():
    path, path_goal, path_uuid, path_t, idx = None, None, None, 0.0, 0
    stuck_pos, stuck_t = None, time.perf_counter()
    behind_since = None   # when the walk direction first ended up behind the camera
    backing = False       # currently backing away from a ghost that got too close
    idle_walk = False     # walking to IDLE_LOOK because there was nothing to do
    idle_since = time.perf_counter()
    still_pos = None
    stall_since = None    # reached the path goal but the zealot still isn't visible
    sprint_ok = True      # set per tick: no sprint for the last few blocks of a chase

    def drive(move_yaw, cam_yaw, now):
        nonlocal behind_since
        if abs(wrap_deg(move_yaw - cam_yaw)) > BACKPEDAL_ANGLE:
            behind_since = behind_since or now
        else:
            behind_since = None
        allow_back = behind_since is not None and now - behind_since > BACKPEDAL_DELAY
        steer(move_yaw, cam_yaw, allow_back, sprint=sprint_ok)
    try:
        while running and not stop_event.is_set():
            now = time.perf_counter()
            with lock:
                feet, chase, region, cam_yaw, stats = (state["feet"], state["chase"],
                                                       state["region"], state["cam_yaw"],
                                                       state["stats"])
                freeze_left = state["move_freeze_until"] - now
            engage, bps = stats["engage"], stats["bps"]

            # just killed a ghost: feet stay still for KILL_MOVE_FREEZE (camera is free) -
            # except on a route (travelling or clearing a stop), where the feet keep going
            if freeze_left > 0 and route is None:
                release_movement()
                path = None
                stop_event.wait(min(freeze_left, 0.03))
                continue

            # nothing to fight: walk the waypoint route (or back to the idle point).
            # Any targeted zealot cancels it immediately; the route resumes after.
            goal = None
            if feet is not None and chase is None:
                if route is not None:
                    goal = route.goal(feet, now)
                elif IDLE_LOOK is not None:
                    goal = (IDLE_LOOK[0], feet[1], IDLE_LOOK[1])
            arrive = WAYPOINT_ARRIVE if route is not None else IDLE_ARRIVE
            # on a route, walk on the moment there's nothing to fight (no "stand still
            # first" delay - that's only for walking back to a fixed idle point)
            settle = 0.0 if route is not None else IDLE_TIME
            if feet is not None and goal is None:
                idle_walk, idle_since, still_pos = False, now, None
            elif feet is not None:
                if still_pos is None or hdist(feet, still_pos) > 0.15:
                    still_pos = feet
                    if not idle_walk:
                        idle_since = now
                d_idle = hdist(feet, goal)
                if idle_walk and d_idle < arrive and route is None:
                    idle_walk, idle_since = False, now          # arrived - stand here
                elif not idle_walk and d_idle >= arrive and now - idle_since >= settle:
                    idle_walk = True
                    if route is None:
                        m.echo("[zealotFarm] no zealots - walking to idle point")
            idle_look_on = goal is not None and (idle_walk or now - idle_since >= settle)
            with lock:
                state["idle"] = idle_look_on
                state["idle_goal"] = goal
            if idle_walk and goal is not None:
                chase = ("idle", goal, True)

            if feet is None or chase is None or region is None:
                release_movement()
                with lock:
                    state["look"] = None
                stop_event.wait(0.03)   # check often so walking resumes right after a kill pause
                continue

            uuid, gpos, visible = chase
            is_idle = uuid == "idle"
            d_ghost = hdist(feet, gpos)
            same_level = abs(feet[1] - gpos[1]) < 2
            slide = stats.get("slide", 0.0)
            # closing in on a zealot: no sprint for the last few blocks (less overshoot)
            sprint_ok = is_idle or d_ghost > engage + NO_SPRINT_NEAR
            # too close: back away to KEEP_DISTANCE (start at -0.25 so it doesn't jitter);
            # let go early, the slide carries us the rest of the way
            if not is_idle and visible and same_level and (
                    d_ghost < KEEP_DISTANCE - 0.25
                    or (backing and d_ghost < KEEP_DISTANCE - slide)):
                away, _ = angles_to(gpos[0], 0, gpos[2], feet[0], 0, feet[2])
                ar = math.radians(away)
                bx, bz = feet[0] - math.sin(ar) * 0.8, feet[2] + math.cos(ar) * 0.8
                fy = feet_cell(region, feet)[1]
                bxi, bzi = math.floor(bx), math.floor(bz)
                safe = region.walkable(bxi, fy, bzi) or region.walkable(bxi, fy - 1, bzi)
                if safe:
                    backing = True
                    steer(away, cam_yaw, allow_back=True)   # backpedal while facing it
                else:
                    backing = False
                    release_movement()                      # wall/ledge behind: hold ground
                path = None
                with lock:
                    state["look"] = None
                stop_event.wait(0.05)
                continue
            backing = False
            if not is_idle and visible and d_ghost <= engage and same_level:
                release_movement()          # in range - stand and fight
                path = None
                with lock:
                    state["look"] = None
                stop_event.wait(0.05)
                continue

            # stuck detection: expect to cover ~25% of normal walking distance
            stuck = False
            if stuck_pos is None or hdist(feet, stuck_pos) > max(0.2, bps * 0.9 * 0.25):
                stuck_pos, stuck_t = feet, now
            elif now - stuck_t > 0.9 and any(_keys.get(k) for k in
                                              ("forward", "backward", "left", "right")):
                stuck = True
                stuck_pos, stuck_t = feet, now

            # nothing in the way: walk straight at the ghost, no path needed
            fy = feet_cell(region, feet)[1]
            if same_level and abs(gpos[1] - fy) < 0.6 and clear_walk(region, feet, gpos, fy):
                path = None
                with lock:
                    state["look"] = (look_ahead(feet, [gpos] + route_beyond(),
                                                max(4.0, min(10.0, bps * 0.5)))
                                     if is_idle else None)
                    state["path_len"] = "direct"
                move_yaw, _ = angles_to(feet[0], 0, feet[2], gpos[0], 0, gpos[2])
                drive(move_yaw, cam_yaw, now)
                stop_event.wait(0.05)
                continue

            # repath on a timer, or early when a partial path is nearly used up (fast
            # movement eats a short path in well under a second)
            near_end = path is not None and idx >= len(path) - 3 and now - path_t > 0.2
            if (path is None or uuid != path_uuid or dist3(gpos, path_goal) > 1.5
                    or now - path_t > 1.5 or stuck or near_end):
                start = feet_cell(region, feet)
                see = None if is_idle else [(gpos[0], gpos[1] + h, gpos[2])
                                            for h in (TARGET_HEIGHT, 2.4, 0.6)]
                # waypoints can be farther than the cached block area: walk as close as the
                # known blocks allow (partial path); the area refreshes as we move
                path = astar(region, start, gpos,
                             arrive * 0.8 if is_idle else max(1.0, engage - 0.3), see,
                             partial=is_idle)
                # path[0] is the block we're standing in - never walk back to its center
                path_goal, path_uuid, path_t, idx = gpos, uuid, now, 1
                # "partial" = the pathfinder couldn't find a full route (yet) - if this
                # sticks near a staircase, it isn't reading those stairs as climbable
                short = (is_idle and path is not None
                         and hdist(wp_center(path[-1]), gpos) > arrive)
                with lock:
                    state["path_len"] = (f"{len(path)} partial" if short
                                         else len(path) if path else 0)

            if not path or len(path) < 2:
                with lock:
                    # walking straight at the goal: keep looking ahead along the route
                    state["look"] = (look_ahead(feet, [gpos] + route_beyond(),
                                                max(4.0, min(10.0, bps * 0.5)))
                                     if is_idle else None)
                # no way to get there (no stairs up to its ledge, fenced off, too far for
                # the search) - or "there" but still can't see it: tell the scanner to
                # pick a different zealot instead of standing here waiting on this one
                if not is_idle:
                    hopeless = path is None and (not visible or abs(gpos[1] - feet[1]) > 1.0)
                    if not hopeless and not visible:
                        stall_since = stall_since or now
                        hopeless = now - stall_since > 1.5
                    if hopeless:
                        with lock:
                            unreachable[uuid] = now
                        stall_since, path = None, None
                if visible:
                    # no path found but we can see it: walk straight at it
                    move_yaw, _ = angles_to(feet[0], 0, feet[2], gpos[0], 0, gpos[2])
                    drive(move_yaw, cam_yaw, now)
                    stop_event.wait(0.05)
                else:
                    release_movement()
                    stop_event.wait(0.2)
                continue

            stall_since = None
            # advance along the path (skips anything already reached or passed)
            idx = advance_waypoint(path, idx, feet, bps)
            wp = path[idx]
            c = wp_center(wp)
            # cut corners: head for the farthest upcoming waypoint on the same level that
            # we can reach in a straight line (no zig-zagging between block centers)
            aim = c
            if wp[1] == fy:
                j = idx
                while j + 1 < len(path) and j + 1 <= idx + 8 and path[j + 1][1] == fy:
                    j += 1
                for k in range(j, idx, -1):
                    if clear_walk(region, feet, wp_center(path[k]), fy):
                        aim = wp_center(path[k])
                        break
            move_yaw, _ = angles_to(feet[0], 0, feet[2], aim[0], 0, aim[2])
            drive(move_yaw, cam_yaw, now)

            # camera: a point well ahead along the path (farther when moving faster), and
            # past the path's end toward the goal - never a cell right next to us
            pts = [wp_center(c) for c in path[idx:]] + [gpos]
            if is_idle:
                pts += route_beyond()
            with lock:
                state["look"] = look_ahead(feet, pts, max(4.0, min(10.0, bps * 0.5)))
            stop_event.wait(0.05)
    finally:
        release_movement()


# ---------------------------------------------------------------- camera thread
class RandomCurve:
    """
    A different curved path for every turn. The sideways offset is a function of how far
    through the turn we are (s = 0 at the start, 1 at the target):

        offset(s) = dist * (A1 * sin(pi * s^p) + A2 * sin(2*pi * s^p))

      A1 = main arc (random size and side), A2 = S-bend that crosses over the straight
      line, p = where the bend peaks (early hook vs late hook).
    Both terms are 0 at s=0 and s=1, so every curve starts where the camera is and ends
    exactly on the target; only the shape in between is random.
    """

    def __init__(self, yaw, pitch, tyaw, tpitch):
        dy, dp = wrap_deg(tyaw - yaw), tpitch - pitch
        self.d0 = math.hypot(dy, dp)
        self.s = 0.0
        if self.d0 < 3.0 or CURVE_STRENGTH <= 0:   # tiny adjustments stay straight
            self.a1 = self.a2 = 0.0
            self.perp = (0.0, 0.0)
            return
        self.perp = (-dp / self.d0, dy / self.d0)   # unit vector sideways to the turn
        self.a1 = random.uniform(0.05, 0.28) * random.choice((-1, 1)) * CURVE_STRENGTH
        self.a2 = random.uniform(-0.12, 0.12) * CURVE_STRENGTH
        self.p = random.uniform(0.55, 1.7)
        # keep it "within reason": cap the biggest sideways deviation
        peak = max(abs(self.shape(i / 20.0)) for i in range(21)) * self.d0
        if peak > CURVE_MAX_DEG:
            scale = CURVE_MAX_DEG / peak
            self.a1 *= scale
            self.a2 *= scale

    def shape(self, s):
        sp = s ** self.p
        return self.a1 * math.sin(math.pi * sp) + self.a2 * math.sin(2 * math.pi * sp)

    def offset(self, yaw, pitch, tyaw, tpitch):
        """Sideways offset (dyaw, dpitch) to add to the aim goal this frame."""
        if self.a1 == 0.0 and self.a2 == 0.0:
            return 0.0, 0.0
        remaining = math.hypot(wrap_deg(tyaw - yaw), tpitch - pitch)
        self.s = max(self.s, min(1.0, 1.0 - remaining / self.d0))   # progress never goes back
        o = self.shape(self.s) * self.d0
        # never offset by more than 60% of what's left, so the curve always closes in
        # on the target instead of settling beside it
        o = max(-0.6 * remaining, min(0.6 * remaining, o))
        # keep the bend mostly left/right: a little up/down looks human, a lot swings the camera
        op = self.perp[1] * o * CURVE_PITCH_SCALE
        op = max(-CURVE_MAX_PITCH_DEG, min(CURVE_MAX_PITCH_DEG, op))
        return self.perp[0] * o, op


class TurnProfile:
    """
    Turns the camera like a hand on a mouse:
      - acceleration builds up fast (ACCEL_RAMP, TURN_ACCEL), so the turn *flicks* off
      - speed is capped by sqrt(2 * decel * remaining_angle), so it *slows down*
        smoothly as the crosshair gets close, and never overshoots
      - adds the target's own angular velocity (feed-forward) so tracking doesn't lag
    """

    def __init__(self):
        self.vy = self.vp = 0.0
        self.new_target()

    def new_target(self):
        self.t0 = time.perf_counter()
        self.max_speed = random.uniform(*MAX_TURN_SPEED)
        self.accel = random.uniform(*TURN_ACCEL)
        self.decel = random.uniform(*TURN_DECEL)

    def step(self, yaw, pitch, gyaw, gpitch, ffy, ffp, dt, now):
        ey, ep = wrap_deg(gyaw - yaw), gpitch - pitch
        d = math.hypot(ey, ep)
        if d > 1e-4:
            speed = min(self.max_speed, math.sqrt(2 * self.decel * d), d / dt)
            dvy, dvp = ey / d * speed + ffy, ep / d * speed + ffp
        else:
            dvy, dvp = ffy, ffp

        cur_speed = math.hypot(self.vy, self.vp)
        des_speed = math.hypot(dvy, dvp)
        if des_speed > cur_speed:   # speeding up: soft-start acceleration
            limit = self.accel * (0.15 + 0.85 * smoothstep((now - self.t0) / ACCEL_RAMP)) * dt
        else:                       # slowing down
            limit = self.decel * 2.0 * dt
        ax, ap = dvy - self.vy, dvp - self.vp
        a = math.hypot(ax, ap)
        if a > limit:
            ax, ap = ax / a * limit, ap / a * limit
        self.vy += ax
        self.vp += ap
        return yaw + self.vy * dt, max(-90.0, min(90.0, pitch + self.vp * dt))


class AimSpot:
    """
    Where on the ghost to aim: a random spot around the center (more often near the
    middle), drifting smoothly to a new spot every AIM_RESPOT seconds.
    """

    def __init__(self):
        self.lat = self.up = 0.0          # current offset (blocks)
        self.goal = (0.0, 0.0)
        self.next_t = 0.0
        self.last = None

    @staticmethod
    def _pick():
        sx, sy = AIM_SPREAD
        return (max(-sx, min(sx, random.gauss(0, sx / 2))),
                max(-sy, min(sy, random.gauss(0, sy / 2))))

    def new_target(self):
        self.goal = self._pick()
        self.lat, self.up = self.goal     # first spot: aim straight at it
        self.next_t = time.perf_counter() + random.uniform(*AIM_RESPOT)

    def point(self, me, g, now):
        if now > self.next_t:
            self.goal = self._pick()
            self.next_t = now + random.uniform(*AIM_RESPOT)
        dt = 0.0 if self.last is None else min(0.1, now - self.last)
        self.last = now
        k = 1 - math.exp(-dt / 0.18)      # glide to the new spot, don't snap
        self.lat += (self.goal[0] - self.lat) * k
        self.up += (self.goal[1] - self.up) * k
        dx, dz = g[0] - me[0], g[2] - me[2]
        h = math.hypot(dx, dz)
        if h < 1e-6:
            return (g[0], g[1] + self.up, g[2])
        px, pz = -dz / h, dx / h          # sideways, perpendicular to our view of it
        return (g[0] + px * self.lat, g[1] + self.up, g[2] + pz * self.lat)


def camera():
    """Runs every frame. Aims at the visible ghost, else looks along the walking path."""
    yaw, pitch = m.player_orientation()
    prof = TurnProfile()
    last = time.perf_counter()

    cur_id = None
    react_until = 0.0
    curve = None            # RandomCurve for the current turn
    prev_t = None           # previous target angles, for feed-forward
    ffy = ffp = 0.0
    wander_y = SmoothNoise(AIM_WANDER, 0.8)
    wander_p = SmoothNoise(AIM_WANDER * 0.6, 0.6)
    spot = AimSpot()
    os_off = None           # (dyaw, dpitch) overshoot past the target, while active
    os_phase = None         # "out" -> going past, "pause" -> caught it, about to come back
    os_until = 0.0
    base_decel = prof.decel
    next_track_os = time.perf_counter() + random.uniform(1.5, 4.0)

    def start_overshoot(dir_y, dir_p, amount, now):
        nonlocal os_off, os_phase, os_until, base_decel
        n = math.hypot(dir_y, dir_p)
        if n < 1e-6:
            return
        side = random.uniform(-0.25, 0.25)   # a little off-line, not perfectly straight past
        uy, up_ = dir_y / n, dir_p / n
        os_off = ((uy - up_ * side) * amount,
                  (up_ + uy * side * CURVE_PITCH_SCALE) * amount)   # keep the miss mostly flat
        os_phase, os_until = "out", now + 0.6
        base_decel = prof.decel
        prof.decel *= 1.6                     # brakes late -> arrives "too hot"

    def end_overshoot():
        nonlocal os_off, os_phase
        if os_phase is not None:
            prof.decel = base_decel
        os_off, os_phase = None, None

    while running and not stop_event.is_set():
        now = time.perf_counter()
        dt = max(0.001, min(0.05, now - last))
        last = now

        with lock:
            gid = state["ghost_uuid"]
            g = state["ghost"].predict(now) if state["ghost"] else None
            me = state["me"].predict(now) if state["me"] else None
            look = state["look"]
            idle_on = state["idle"]
            idle_goal = state["idle_goal"]
        state["cam_yaw"] = yaw
        state["cam_pitch"] = pitch

        # nothing to do (mover decides: still for IDLE_TIME, or walking there) -> face
        # IDLE_LOOK; a path look-ahead (walking around walls to it) takes precedence
        idle = (idle_on and idle_goal is not None and g is None and look is None
                and me is not None and hdist(idle_goal, me) > 0.5)
        if idle:
            # far enough ahead that small steps don't swing the view (always level)
            d = hdist(idle_goal, me)
            k = max(1.0, 6.0 / d)
            look = (me[0] + (idle_goal[0] - me[0]) * k, me[1], me[2] + (idle_goal[2] - me[2]) * k)

        if me is None or (g is None and look is None):
            # nothing to look at: coast to a stop instead of freezing instantly
            if abs(prof.vy) + abs(prof.vp) > 1.0:
                prof.vy *= math.exp(-dt / 0.08)
                prof.vp *= math.exp(-dt / 0.08)
                yaw += prof.vy * dt
                pitch = max(-90.0, min(90.0, pitch + prof.vp * dt))
                m.player_set_orientation(yaw, pitch)
            else:
                prof.vy = prof.vp = 0.0
                stop_event.wait(0.03)
            cur_id = None
            end_overshoot()
            continue

        # walking (path look-ahead or heading to the waypoint) is one continuous target, so
        # switching between straight-line walking and path following doesn't count as a new
        # target (no reaction pause, no random curve every time it flips)
        tid = gid if g is not None else "path"
        if g is None and math.hypot(look[0] - me[0], look[2] - me[2]) < 1.5:
            look = None   # look point (almost) under us: hold the current view
        if g is not None and tid != cur_id:
            spot.new_target()
        aim_pt = spot.point(me, g, now) if g is not None else look
        if aim_pt is None:
            tyaw, tpitch = yaw, pitch
        else:
            tyaw, tpitch = angles_to(*me, *aim_pt)
        close = g is not None and math.hypot(g[0] - me[0], g[2] - me[2]) < CLOSE_YAW_LOCK
        if close:
            # ghost is almost under us: a tiny step sideways would swing yaw by 90+ deg,
            # so hold yaw and only adjust pitch
            tyaw = yaw

        if tid != cur_id:   # new target: re-randomize the turn speed, reaction delay, curve
            cur_id = tid
            end_overshoot()
            prof.new_target()
            prev_t, ffy, ffp = None, 0.0, 0.0
            if tid != "path":
                react_until = now + random.uniform(0.05, 0.14)
                curve = None   # built when the reaction delay ends, from where we are then
            else:
                curve = RandomCurve(yaw, pitch, yaw, pitch)   # straight while walking

        # feed-forward: how fast the target is moving across the screen (ghosts only)
        if close:
            ffy = ffp = 0.0
        elif tid != "path" and prev_t is not None:
            ffy = 0.85 * ffy + 0.15 * max(-150, min(150, wrap_deg(tyaw - prev_t[0]) / dt))
            ffp = 0.85 * ffp + 0.15 * max(-150, min(150, (tpitch - prev_t[1]) / dt))
        prev_t = (tyaw, tpitch)

        if now < react_until:
            gyaw, gpitch, fy, fp = yaw, pitch, 0.0, 0.0   # human reaction time: hold still
        else:
            if curve is None:
                curve = RandomCurve(yaw, pitch, tyaw, tpitch)
                # human error: sometimes a flick carries past the ghost
                d0 = math.hypot(wrap_deg(tyaw - yaw), tpitch - pitch)
                if g is not None and d0 > 8 and random.random() < OVERSHOOT_CHANCE:
                    amt = min(random.uniform(*OVERSHOOT_DEG), 0.12 * d0)
                    start_overshoot(wrap_deg(tyaw - yaw), tpitch - pitch, amt, now)
            elif (g is not None and os_phase is None and not close and now > next_track_os):
                # while following a moving ghost, sometimes lead it too far and come back
                next_track_os = now + random.uniform(1.5, 4.0)
                if math.hypot(ffy, ffp) > 25 and random.random() < TRACK_OVERSHOOT_CHANCE:
                    start_overshoot(ffy, ffp, random.uniform(*TRACK_OVERSHOOT_DEG), now)

            oy, op = curve.offset(yaw, pitch, tyaw, tpitch)
            gyaw = tyaw + oy + wander_y(now)
            gpitch = tpitch + op + wander_p(now)
            fy, fp = ffy, ffp

            if os_phase == "out":
                gyaw, gpitch = gyaw + os_off[0], gpitch + os_off[1]
                if math.hypot(wrap_deg(gyaw - yaw), gpitch - pitch) < 0.4 or now > os_until:
                    os_phase, os_until = "pause", now + random.uniform(0.04, 0.12)
            elif os_phase == "pause":
                gyaw, gpitch = gyaw + os_off[0], gpitch + os_off[1]   # notice the miss...
                if now > os_until:
                    end_overshoot()                                    # ...then correct back
                    prof.new_target()

        yaw, pitch = prof.step(yaw, pitch, gyaw, gpitch, fy, fp, dt, now)
        m.player_set_orientation(yaw, pitch)   # the only call -> paced once per frame


# ---------------------------------------------------------------- attacker thread
def attacker():
    """
    Swings at a random CPS_RANGE rate whenever the crosshair is on a ghost within the
    player's real reach.
    """
    last_swing = 0.0
    while running and not stop_event.is_set():
        with lock:
            stats = state["stats"]
        looked_at = m.player_get_targeted_entity(max_distance=stats["reach"])
        if (looked_at is None or looked_at.type != GHOST_TYPE or looked_at.uuid in dead
                or not in_zone(looked_at, state.get("feet"))):
            stop_event.wait(0.02)
            continue

        interval = 1.0 / random.uniform(*CPS_RANGE)
        wait = last_swing + interval - time.perf_counter()
        if wait > 0:
            stop_event.wait(min(wait, 0.05))   # re-check target while waiting
            continue

        last_swing = time.perf_counter()
        m.player_press_attack(True)
        # book-keep at the moment of the click (the ghost's health drops right away, so
        # waiting for the button release would let the scanner switch targets early)
        with lock:
            hit_uuids.add(looked_at.uuid)
            if ONE_HIT_KILL:
                # confirmed hit = dead: drop it now so the camera stops tracking the
                # falling body and the scanner picks the next ghost on its next pass
                now = time.perf_counter()
                dead[looked_at.uuid] = now
                # pause before the next target: camera coasts to a stop, feet stop too
                state["pause_until"] = now + random.uniform(*KILL_PAUSE)
                state["move_freeze_until"] = now + KILL_MOVE_FREEZE   # restarts on every kill
                state["ghost_uuid"], state["ghost"] = None, None
                state["chase"], state["look"] = None, None
        stop_event.wait(random.uniform(0.03, 0.07))
        m.player_press_attack(False)


def start_chat_log():
    """Run chatlog.py in a background thread; returns its stop event (or None)."""
    if not CHAT_LOG:
        return None
    try:
        import chatlog
    except Exception as e:
        m.echo(f"[zealotFarm] chat logging off - couldn't load chatlog.py ({e})")
        return None
    stop = threading.Event()

    def run():
        try:
            chatlog.run(stop)
        except Exception as e:
            m.echo(f"[zealotFarm] chat logging stopped: {e}")
    threading.Thread(target=run, daemon=True).start()
    time.sleep(0.2)   # let the chat listener register before the first message
    return stop


def farming():
    global running, IDLE_LOOK, route
    chat_stop = start_chat_log()
    m.echo("Farming started...")
    running = True
    stop_event.clear()
    reset_state()
    _keys.clear()

    route = None
    IDLE_LOOK = _IDLE_CFG
    recorded = load_recorded_route(ROUTE_FILE) if USE_WAYPOINTS and ROUTE_FILE else None
    if recorded:
        route = Route(m.player_position(), recorded)
    elif USE_WAYPOINTS and ROUTE:
        if ROUTE_FILE:
            m.echo(f"[zealotFarm] no recorded route '{ROUTE_FILE}' - using the built-in waypoints")
        route = Route(m.player_position())
    elif IDLE_LOOK is None and IDLE_AT_START:
        x, _, z = m.player_position()
        IDLE_LOOK = (x, z)
        m.echo(f"[zealotFarm] idle point set to here ({x:.0f}, {z:.0f})")

    funcs = [stats_reader, scanner, mover, attacker]
    if SPECIAL_PRIORITY or SPECIAL_SOUND:
        funcs.append(special_watcher)
    workers = [threading.Thread(target=f, daemon=True) for f in funcs]
    for w in workers:
        w.start()
    try:
        camera()
    except Exception as e:
        m.echo(f"Farming error: {e}")
    finally:
        running = False
        stop_event.set()
        for w in workers:
            w.join(timeout=1.0)
        m.player_press_attack(False)
        release_movement()
        m.echo(f"Farming stopped. Kills this session: {mobs_killed} "
               f"(Special Zealots: {specials_killed})")
        if chat_stop is not None:
            time.sleep(0.3)   # give the last messages time to reach the log
            chat_stop.set()


# ---------------------------------------------------------------- key listener
def shutdown(farming_thread):
    """Stop farming (if running) and wait for it to clean up, so the script can exit."""
    global running
    stop_event.set()
    running = False
    if farming_thread is not None:
        farming_thread.join(timeout=5.0)
    m.player_press_attack(False)
    release_movement()


if __name__ == "__main__":
    import queue
    import scripthome_link as link

    my_job = link.my_job_id()
    farming_thread = None
    with EventQueue() as event_queue:
        event_queue.register_key_listener()
        try:
            event_queue.register_chat_listener()   # "special Zealot has spawned" messages
        except Exception as e:
            m.echo(f"[zealotFarm] chat alerts off ({e})")
        m.echo("Press F6 to start farming, F7 to stop farming.")

        while True:
            try:
                event = event_queue.get(timeout=0.5)
            except queue.Empty:
                event = None
            # scriptHome asked this script to exit (switching to another script)
            if link.quit_requested(my_job):
                m.echo("[zealotFarm] exiting (requested by scriptHome)")
                shutdown(farming_thread)
                break
            if event is None:
                continue
            if event.type == EventType.CHAT:
                msg = re.sub(r"§.", "", event.message or "")
                if (running and SPECIAL_CHAT in msg.lower() and "[zealotFarm]" not in msg
                        and "Specials:" not in msg):
                    special_alert = time.perf_counter()   # watcher checks twice as often
                    m.echo("[zealotFarm] chat says a Special Zealot spawned - looking for it")
                    alert_sound()
            elif event.type == EventType.KEY:
                # F6 = Start (Key code 295)
                if event.key == 295 and event.action == 1:
                    if not running:
                        m.echo("Starting farming thread...")
                        farming_thread = threading.Thread(target=farming, daemon=True)
                        farming_thread.start()
                    else:
                        m.echo("Already farming")

                # F7 = Stop (Key code 296)
                elif event.key == 296 and event.action == 1:
                    if running:
                        m.echo("Stop signal received... stopping farming.")
                        stop_event.set()
                        running = False
                    else:
                        m.echo("Not farming")
    link.clear(my_job)
