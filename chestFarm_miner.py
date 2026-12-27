#Chest Farming Script (stone tunnel miner)
# F6 = start, F7 = stop.
# Mines a straight tunnel in the direction you are facing when you press F6 (snapped to
# the nearest of N/E/S/W). Each column is cleared from the block your feet are in up to
# 2 blocks above your head (TUNNEL_HEIGHTS), then it steps forward and repeats.
# While mining it watches the area around you for chests. When one is in line of sight
# it stops mining, walks to it (A* pathing) if it's out of reach, turns the camera onto
# it with the same human-like turn profile / random bezier-style curves / overshoot as
# ghostFarm.py, and right-clicks it. Then it walks back onto the tunnel line and keeps
# mining. A sudden position change (warp / teleport) stops the script, same as ghostFarm.
#
# Shares its camera, pathing and line-of-sight code with ghostFarm.py (imported), so
# keep ghostFarm.py in the same folder. Turn speed / curve settings live there.
#
# Threads (each m.*() call waits one frame, so work is split up):
#   - scanner : player pos, warp detection, cached blocks, chest list + line of sight
#   - brain   : mining / chest / return-to-tunnel logic, WASD, attack + use buttons
#   - camera  : one player_set_orientation per frame (runs in the farming thread)
import minescript as m
from minescript import EventQueue, EventType
import math
import time
import random
import threading

import ghostFarm as gf
from ghostFarm import (wrap_deg, angles_to, dist3, hdist, SmoothNoise, RandomCurve,
                       TurnProfile, Motion, Region, block_id, block_flags, line_of_sight,
                       clear_walk, feet_cell, astar, advance_waypoint, wp_center, steer,
                       set_key, release_movement, PASS, STAND)

# ---------------------------------------------------------------- settings
TUNNEL_HEIGHTS = (0, 1, 2, 3)   # blocks above your feet to clear: feet, head, and the two
                                #   blocks above your head
TARGET_BLOCKS = {"stone"}       # blocks this script is here to mine
CLEAR_OBSTACLES = True          # also mine other solid blocks in the tunnel (ores, gravel,
                                #   gemstones...) so it can keep going; False = stop instead
PROTECTED = {"bedrock", "barrier", "chest", "trapped_chest", "ender_chest", "command_block",
             "end_portal_frame", "reinforced_deepslate"}   # never mined: stop if in the way
HAZARDS = {"lava"}              # stop the script if any of these are next to the tunnel
MAX_BREAK_TIME = 12.0           # sec of holding attack on one block before giving up (stops)
MINE_SPREAD = 0.28              # blocks: random aim spot on the block face (max 0.5)
MINE_REACT = (0.03, 0.09)       # sec reaction delay before turning to the next block

CHEST_TYPES = {"chest", "trapped_chest"}
CHEST_RADIUS = 7                # x/z distance to look for chests
CHEST_Y = (-3, 6)               # blocks below/above your feet to look for chests
CHEST_SIGHT_ONLY = True         # only go for chests you can actually see (not through walls)...
DIG_TO_CHESTS = True            # ...or that are hidden but within reach: aim at the chest and
                                #   mine whatever block is in the way
CHEST_MESSAGE = "uncovered a treasure chest"   # chat text when mining spawns a chest
CHEST_MSG_HOLD = 0.8            # sec to stop mining after that message while the area is
                                #   re-scanned, so the new chest is found before moving on
CHEST_TIMEOUT = 12.0           # sec before giving up on a chest (can't reach / see it)
CHEST_SPREAD = 0.18             # blocks: random aim spot on the chest
CHEST_PAUSE = (0.15, 0.35)      # sec to wait after a chest is opened before mining again

DEFAULT_REACH = 4.5             # block interaction range fallback (read live from the game)
DEFAULT_MOVE_SPEED = 0.1
SPRINT = False                  # sprint while walking
SCAN_REFRESH = 0.35             # sec between block scans (chest detection)
RETURN_GIVE_UP = 6.0            # sec trying to get back to the tunnel before starting a new
                                #   tunnel from where you are standing
CLOSE_YAW_LOCK = 0.6            # aim point closer than this horizontally -> hold yaw
threshold = 100                 # sudden position change (teleport) that stops the script
DEBUG = True
CHAT_LOG = True                 # save chat to minescript/chatLogs while farming (chatlog.py)

# ---------------------------------------------------------------- state
stop_event = threading.Event()
rescan = threading.Event()  # set = scanner re-reads the blocks right away
running = False
lock = threading.Lock()
state = {}
blocks_mined = 0
chests_opened = 0
_held = {}          # button -> pressed (attack / use)
_java = None


def reset_state(start_yaw):
    with lock:
        state.clear()
        state.update(
            me=None,          # Motion of the player's eye
            feet=None,
            region=None,
            chests={},        # (x, y, z) -> visible aim point or None
            aim_id=None,      # what the camera is aiming at, e.g. ("mine", cell)
            aim=None,         # point the camera aims at
            look=None,        # point to look at while walking (no aim target)
            cam_yaw=0.0,
            cam_pitch=0.0,
            start_yaw=start_yaw,
            mode="mine",
            chest_msg_t=0.0,  # when the last "uncovered a treasure chest" message came
            scan_t=0.0,       # when the latest block scan started
            reach=DEFAULT_REACH,
            bps=DEFAULT_MOVE_SPEED * 43.17,
        )
    _held.clear()
    gf._keys.clear()
    gf.SPRINT = SPRINT


def halt(msg):
    global running
    m.echo(f"[chestFarm] {msg} Stopping script.")
    running = False
    stop_event.set()


def hold(button, pressed):
    if _held.get(button) != pressed:
        _held[button] = pressed
        getattr(m, "player_press_" + button)(pressed)


def set_aim(aim_id, point, look=None):
    with lock:
        state["aim_id"], state["aim"], state["look"] = aim_id, point, look


# ---------------------------------------------------------------- player stats
def java_handles():
    global _java
    if _java is None:
        from java import JavaClass
        mc = JavaClass("net.minecraft.client.Minecraft").getInstance()
        attrs = JavaClass("net.minecraft.world.entity.ai.attributes.Attributes")
        _java = (mc, attrs)
    return _java


def stats_reader():
    last, warned = None, False
    while running and not stop_event.is_set():
        try:
            mc, attrs = java_handles()
            p = mc.player

            def val(h):
                v = p.getAttributeValue(h)
                return float(getattr(v, "value", v))
            reach = val(attrs.BLOCK_INTERACTION_RANGE)
            bps = val(attrs.MOVEMENT_SPEED) * 43.17
        except Exception as e:
            if not warned:
                m.echo(f"[chestFarm] couldn't read player stats ({e}); using defaults")
                warned = True
            stop_event.wait(5.0)
            continue
        key = (round(reach, 2), round(bps, 2))
        if key != last:
            last = key
            m.echo(f"[chestFarm] block reach {reach:.2f} | move {bps:.1f} b/s")
        with lock:
            state["reach"], state["bps"] = reach, bps
        stop_event.wait(1.0)


# ---------------------------------------------------------------- tunnel geometry
def feet_y(feet):
    """Block y the feet are in, from the position alone (no cached block data needed).
    Standing on a full block (y = 31.0) -> 31; on a slab top (31.5) -> 32."""
    return math.floor(feet[1] + 0.5)


def make_tunnel(feet, yaw):
    """Tunnel = a fixed cardinal direction, a fixed lateral block line and a fixed floor y."""
    q = int(round(yaw / 90.0)) % 4
    dx, dz = ((0, 1), (-1, 0), (0, -1), (1, 0))[q]     # yaw 0 = +z (south), 90 = -x ...
    return {"dx": dx, "dz": dz, "step": dx or dz, "y": feet_y(feet),
            "lat": math.floor(feet[2]) if dx else math.floor(feet[0]),
            "name": ("south", "west", "north", "east")[q]}


def t_along(t, p):
    """Continuous coordinate along the tunnel axis."""
    return p[0] if t["dx"] else p[2]


def t_lat_off(t, p):
    return (p[2] if t["dx"] else p[0]) - (t["lat"] + 0.5)


def t_cell(t, a, h):
    return (a, t["y"] + h, t["lat"]) if t["dx"] else (t["lat"], t["y"] + h, a)


def t_point(t, a, y):
    return (a, y, t["lat"] + 0.5) if t["dx"] else (t["lat"] + 0.5, y, a)


def face_point(cell, eye, is_open, spread):
    """
    A random spot on a face of `cell` the eye can see: only faces pointing toward the eye
    whose neighbor block is open (so the face isn't covered). Prefers the face most
    directly facing the eye. Falls back to the block center.
    """
    c = (cell[0] + 0.5, cell[1] + 0.5, cell[2] + 0.5)
    faces = []
    for ax in range(3):
        d = eye[ax] - c[ax]
        if abs(d) <= 0.5:
            continue                      # eye is level with this face's slab
        s = 1 if d > 0 else -1
        nb = list(cell)
        nb[ax] += s
        if is_open(tuple(nb)):
            faces.append((abs(d), ax, s))
    if not faces:
        return c
    _, ax, s = max(faces)
    p = list(c)
    p[ax] += s * 0.49
    for o in range(3):
        if o != ax:
            p[o] += max(-0.42, min(0.42, random.uniform(-spread, spread)))
    return tuple(p)


# ---------------------------------------------------------------- blocks / chests
_use_region_api = True
_region_warned = False


def fetch_area(feet, now):
    """Blocks around the player: (Region for pathing/sight, raw block list, origin, size)."""
    global _use_region_api, _region_warned
    fx, fy, fz = (math.floor(v) for v in feet)
    r = CHEST_RADIUS + 1
    p1 = (fx - r, fy + CHEST_Y[0] - 1, fz - r)
    p2 = (fx + r, fy + CHEST_Y[1] + 1, fz + r)
    if _use_region_api:
        try:
            br = m.get_block_region(p1, p2)
            size = (br.x_length, br.y_length, br.z_length)
            # get_block_region returns None for air (Minescript's region reader stores
            # null for air, and raises instead if chunks aren't loaded), so every None
            # is air - for pathing, floor detection and the mining checks alike
            blocks = ["minecraft:air" if b is None else b for b in br.blocks]
            reg = Region(br.min_pos, size, blocks, (fx, fy, fz), now, "get_block_region")
            if reg.known >= 0.99:
                return reg, blocks
            if not _region_warned:
                _region_warned = True
                m.echo(f"get_block_region returned only {reg.known:.0%} usable blocks; "
                       "using getblocklist for now")
        except AttributeError:
            _use_region_api = False        # this Minescript has no get_block_region
            m.echo("get_block_region not available; switching to getblocklist")
        except Exception as e:
            # usually chunks not loaded yet: getblocklist this time, try again next refresh
            if not _region_warned:
                _region_warned = True
                m.echo(f"get_block_region failed ({e}); using getblocklist for now")
    lx, ly, lz = p2[0] - p1[0] + 1, p2[1] - p1[1] + 1, p2[2] - p1[2] + 1
    positions = [[p1[0] + xi, p1[1] + yi, p1[2] + zi]
                 for yi in range(ly) for zi in range(lz) for xi in range(lx)]
    blocks = m.getblocklist(positions)
    return Region(p1, (lx, ly, lz), blocks, (fx, fy, fz), now, "getblocklist"), blocks


def find_chests(region, blocks):
    out = []
    lx, lz = region.lx, region.lz
    for i, b in enumerate(blocks):
        if isinstance(b, str) and block_id(b) in CHEST_TYPES:
            xi, zi, yi = i % lx, (i // lx) % lz, i // (lx * lz)
            out.append((region.x0 + xi, region.y0 + yi, region.z0 + zi))
    return out


def chest_points(eye, c):
    """Points on the chest facing the eye (bottom / top / sides), most-facing first."""
    cx, cy, cz = c[0] + 0.5, c[1] + 0.45, c[2] + 0.5     # chest is 0.875 tall
    pts = []
    if eye[1] > c[1] + 0.875:
        pts.append((abs(eye[1] - cy), (cx, c[1] + 0.8, cz)))        # top
    elif eye[1] < c[1]:
        pts.append((abs(eye[1] - cy), (cx, c[1] + 0.08, cz)))       # bottom
    if abs(eye[0] - cx) > 0.45:
        pts.append((abs(eye[0] - cx), (cx + (0.4 if eye[0] > cx else -0.4), cy, cz)))
    if abs(eye[2] - cz) > 0.45:
        pts.append((abs(eye[2] - cz), (cx, cy, cz + (0.4 if eye[2] > cz else -0.4))))
    pts.sort(reverse=True)
    return [p for _, p in pts] + [(cx, cy, cz)]


def mineable(block):
    """OK to break while digging to a chest."""
    name = block_id(block) if isinstance(block, str) else None
    return (name is not None and name not in PROTECTED and name not in HAZARDS
            and name not in CHEST_TYPES and not (block_flags(block) & PASS))


def chest_aim(region, eye, c):
    """First point on the chest facing the eye that is in line of sight, else None."""
    for p in chest_points(eye, c):
        if line_of_sight(region, eye, p):
            return p
    return None


# ---------------------------------------------------------------- scanner thread
def scanner():
    prev_pos = None
    region, chest_list = None, []
    last_debug = 0.0
    while running and not stop_event.is_set():
        now = time.perf_counter()
        try:
            me = m.player_position()
            if (region is None or rescan.is_set() or now - region.t > SCAN_REFRESH
                    or hdist(me, region.center) > 1.5 or abs(me[1] - region.center[1]) > 1):
                rescan.clear()
                scan_start = time.perf_counter()
                region, blocks = fetch_area(me, now)
                chest_list = find_chests(region, blocks)
                with lock:
                    state["scan_t"] = scan_start
        except Exception as e:
            m.echo(f"scan failed: {e}")
            stop_event.wait(0.2)
            continue

        # teleport / warp detection
        if prev_pos is not None and any(abs(a - b) > threshold for a, b in zip(me, prev_pos)):
            halt("Sudden position change detected!")
            break
        prev_pos = me

        eye = (me[0], me[1] + gf.EYE_HEIGHT, me[2])
        chests = {c: chest_aim(region, eye, c) for c in chest_list
                  if hdist(me, (c[0] + 0.5, 0, c[2] + 0.5)) <= CHEST_RADIUS + 0.5}

        with lock:
            if state["me"] is None:
                state["me"] = Motion(eye, now)
            else:
                state["me"].update(eye, now)
            state["feet"] = tuple(me)
            state["region"] = region
            state["chests"] = chests
            mode = state["mode"]

        if DEBUG and now - last_debug > 3.0:
            last_debug = now
            vis = sum(1 for v in chests.values() if v is not None)
            m.echo(f"[chestFarm] mode={mode} mined={blocks_mined} chests={chests_opened} "
                   f"nearby={len(chests)} visible={vis} blocks={region.source} "
                   f"{region.known:.0%} known")
        rescan.wait(0.04)       # wakes early when a chest message / block break asks for it


# ---------------------------------------------------------------- chat watcher
def chat_watcher():
    """'You uncovered a treasure chest!' -> re-scan right away and hold mining briefly."""
    import queue
    with EventQueue() as events:
        events.register_chat_listener()
        while running and not stop_event.is_set():
            try:
                ev = events.get(timeout=0.25)
            except queue.Empty:
                continue
            if ev.type == EventType.CHAT and CHEST_MESSAGE in ev.message.lower():
                with lock:
                    state["chest_msg_t"] = time.perf_counter()
                rescan.set()


# ---------------------------------------------------------------- brain thread
class Walker:
    """A* / straight-line walking, same rules as ghostFarm's mover (never jumps)."""

    def __init__(self):
        self.path = self.goal = self.key = None
        self.t, self.idx = 0.0, 0
        self.behind_since = None
        self.stuck_pos, self.stuck_t = None, time.perf_counter()

    def reset(self):
        self.path = None

    def drive(self, move_yaw, cam_yaw, now):
        if abs(wrap_deg(move_yaw - cam_yaw)) > gf.BACKPEDAL_ANGLE:
            self.behind_since = self.behind_since or now
        else:
            self.behind_since = None
        allow_back = self.behind_since is not None and now - self.behind_since > gf.BACKPEDAL_DELAY
        steer(move_yaw, cam_yaw, allow_back)

    def walk(self, feet, region, goal, reach, cam_yaw, bps, now, key):
        """
        Walk toward goal until within `reach` (horizontal). Returns (ok, look_point):
        ok False = no way there was found.
        """
        stuck = False
        if self.stuck_pos is None or hdist(feet, self.stuck_pos) > max(0.2, bps * 0.2):
            self.stuck_pos, self.stuck_t = feet, now
        elif now - self.stuck_t > 0.9:
            stuck = True
            self.stuck_pos, self.stuck_t = feet, now

        fy = feet_cell(region, feet)[1]
        if abs(goal[1] - fy) < 0.6 and clear_walk(region, feet, goal, fy):
            self.path = None
            self.drive(angles_to(feet[0], 0, feet[2], goal[0], 0, goal[2])[0], cam_yaw, now)
            return True, None

        if (self.path is None or key != self.key or dist3(goal, self.goal) > 1.0
                or now - self.t > 1.5 or stuck):
            self.path = astar(region, feet_cell(region, feet), goal, reach)
            self.goal, self.key, self.t, self.idx = goal, key, now, 1
        if not self.path or len(self.path) < 2:
            return False, None

        self.idx = advance_waypoint(self.path, self.idx, feet, bps)
        wp = self.path[self.idx]
        aim = wp_center(wp)
        if wp[1] == fy:     # cut corners like ghostFarm
            j = self.idx
            while j + 1 < len(self.path) and j + 1 <= self.idx + 8 and self.path[j + 1][1] == fy:
                j += 1
            for k in range(j, self.idx, -1):
                if clear_walk(region, feet, wp_center(self.path[k]), fy):
                    aim = wp_center(self.path[k])
                    break
        self.drive(angles_to(feet[0], 0, feet[2], aim[0], 0, aim[2])[0], cam_yaw, now)
        la = self.path[min(self.idx + 3, len(self.path) - 1)]
        return True, (la[0] + 0.5, la[1] + 1.3, la[2] + 0.5)


def click_use():
    hold("use", True)
    stop_event.wait(random.uniform(0.03, 0.07))
    hold("use", False)


def brain():
    global blocks_mined, chests_opened
    tun = None
    walker = Walker()
    done = set()            # chests opened / given up on
    locked = None           # chest we're working on
    lock_t = 0.0
    chest_off = (0.0, 0.0, 0.0)
    pause_until = 0.0
    mining_cell, mine_spot, mine_t = None, None, None
    return_since = None
    walk_from = None        # (along position, time) when forward walking last made progress
    fail_since = None       # when walking to the locked chest started failing
    chest_wait = None       # when we started waiting for a chest in the tunnel to vanish
    with lock:
        start_yaw = state["start_yaw"]

    def set_mode(md):
        with lock:
            state["mode"] = md

    try:
        while running and not stop_event.is_set():
            now = time.perf_counter()
            with lock:
                feet, region, chests = state["feet"], state["region"], state["chests"]
                cam_yaw, reach, bps = state["cam_yaw"], state["reach"], state["bps"]
            if feet is None or region is None:
                stop_event.wait(0.05)
                continue
            if tun is None:
                tun = make_tunnel(feet, start_yaw)
                m.echo(f"[chestFarm] mining {tun['name']} at y={tun['y']}")
            eye = (feet[0], feet[1] + gf.EYE_HEIGHT, feet[2])

            # ------------------------------------------------ chests
            if locked is not None and locked not in chests:
                done.add(locked)           # chest vanished before we clicked it
                locked = None
            if locked is None:
                def wanted(c, p):
                    if c in done:
                        return False
                    if p is not None or not CHEST_SIGHT_ONLY:
                        return True
                    # hidden, but close enough to dig to it
                    return DIG_TO_CHESTS and dist3(eye, chest_points(eye, c)[0]) <= reach - 0.3
                cands = [c for c, p in chests.items() if wanted(c, p)]
                if cands:
                    locked = min(cands, key=lambda c: dist3(eye, (c[0] + 0.5, c[1] + 0.5, c[2] + 0.5)))
                    lock_t, fail_since = now, None
                    chest_off = tuple(random.uniform(-CHEST_SPREAD, CHEST_SPREAD) for _ in range(3))
                    hold("attack", False)
                    walker.reset()
                    set_mode("chest")
                    m.echo(f"[chestFarm] chest spotted at {locked}")

            if locked is not None:
                if now - lock_t > CHEST_TIMEOUT:
                    m.echo(f"[chestFarm] giving up on chest at {locked}")
                    hold("attack", False)
                    done.add(locked)
                    locked = None
                    continue
                vis = chests.get(locked)
                # aim at the visible spot, or (hidden) at the chest face nearest to us
                base = vis if vis is not None else chest_points(eye, locked)[0]
                aim = (base[0] + chest_off[0] * 0.6, base[1] + chest_off[1] * 0.4,
                       base[2] + chest_off[2] * 0.6)
                if dist3(eye, aim) <= reach - 0.3:
                    release_movement()
                    walker.reset()
                    fail_since = None
                    set_aim(("chest", locked), aim)
                    tb = m.player_get_targeted_block(max_distance=reach)
                    tpos = tuple(tb.position) if tb is not None else None
                    if tpos == locked and block_id(tb.type) in CHEST_TYPES:
                        # one right-click opens it (no GUI) - done with this chest
                        hold("attack", False)
                        click_use()
                        chests_opened += 1
                        m.echo(f"[chestFarm] chest opened. Chests: {chests_opened}")
                        done.add(locked)
                        locked = None
                        pause_until = time.perf_counter() + random.uniform(*CHEST_PAUSE)
                    else:
                        # something is between us and the chest: once the camera has
                        # settled on the chest, mine whatever the crosshair is on
                        with lock:
                            cam_pitch = state["cam_pitch"]
                        settled = gf.view_angle(eye, cam_yaw, cam_pitch, aim) < 6.0
                        dig = (DIG_TO_CHESTS and settled and tpos is not None
                               and mineable(tb.type)
                               and dist3(eye, (tpos[0] + 0.5, tpos[1] + 0.5, tpos[2] + 0.5))
                               < dist3(eye, aim) + 0.5)
                        hold("attack", dig)
                else:
                    hold("attack", False)
                    goal = (locked[0] + 0.5, locked[1], locked[2] + 0.5)
                    ok, look = walker.walk(feet, region, goal, max(1.0, reach - 1.4), cam_yaw,
                                           bps, now, ("chest", locked))
                    if vis is not None:
                        set_aim(("chest", locked), aim)
                    else:
                        set_aim(None, None, look)
                    if ok:
                        fail_since = None
                    else:
                        release_movement()
                        fail_since = fail_since or now
                        if now - fail_since > 2.0:
                            m.echo(f"[chestFarm] can't reach chest at {locked} - skipping")
                            done.add(locked)
                            locked = None
                            continue
                stop_event.wait(0.03)
                continue

            # a chest just spawned (chat message): stop until a scan that started after
            # the message has run, so the chest gets found and locked before we move on
            with lock:
                msg_t, scan_t = state["chest_msg_t"], state["scan_t"]
            if now - msg_t < CHEST_MSG_HOLD and scan_t < msg_t + 0.1:
                hold("attack", False)
                release_movement()
                if now - msg_t > 0.1:
                    rescan.set()       # block update may land a tick after the message
                stop_event.wait(0.03)
                continue

            # short pause after a chest: stand still, camera coasts
            if now < pause_until:
                release_movement()
                set_aim(None, None)
                stop_event.wait(0.03)
                continue

            # ------------------------------------------------ back onto the tunnel line
            a_cell = math.floor(t_along(tun, feet))
            if feet_y(feet) != tun["y"] or abs(t_lat_off(tun, feet)) > 0.4:
                set_mode("return")
                hold("attack", False)
                return_since = return_since or now
                if now - return_since > RETURN_GIVE_UP:
                    tun = make_tunnel(feet, start_yaw)
                    m.echo(f"[chestFarm] couldn't get back to the tunnel - new tunnel "
                           f"{tun['name']} at y={tun['y']}")
                    return_since = None
                    continue
                goal = t_point(tun, a_cell + 0.5, tun["y"])
                ok, look = walker.walk(feet, region, goal, 0.3, cam_yaw, bps, now, "return")
                set_aim(None, None, look or (goal[0], tun["y"] + 1.4, goal[2]))
                if not ok:
                    walker.drive(angles_to(feet[0], 0, feet[2], goal[0], 0, goal[2])[0],
                                 cam_yaw, now)
                stop_event.wait(0.04)
                continue
            if return_since is not None:
                return_since = None
                walker.reset()
            set_mode("mine")

            # ------------------------------------------------ mining
            step = tun["step"]
            ahead = a_cell + step
            # clear the current column above the head first, bottom up (its blocks can
            # block the view of the top blocks ahead), then the column ahead, top to bottom
            cells = ([t_cell(tun, a_cell, h) for h in sorted(TUNNEL_HEIGHTS) if h >= 2]
                     + [t_cell(tun, ahead, h) for h in sorted(TUNNEL_HEIGHTS, reverse=True)])
            floor = t_cell(tun, ahead, -1)
            side = []
            for h in TUNNEL_HEIGHTS:
                for s in (-1, 1):
                    c = t_cell(tun, ahead, h)
                    side.append((c[0] + s, c[1], c[2]) if not tun["dx"] else (c[0], c[1], c[2] + s))
                side.append(t_cell(tun, ahead + step, h))
            side.append(t_cell(tun, ahead, max(TUNNEL_HEIGHTS) + 1))
            try:
                names = m.getblocklist([list(c) for c in cells + [floor] + side])
            except Exception as e:
                m.echo(f"block read failed: {e}")
                stop_event.wait(0.2)
                continue
            if any(n is None for n in names):
                release_movement()
                hold("attack", False)
                stop_event.wait(0.2)       # chunk not loaded yet
                continue
            ids = [block_id(n) for n in names]
            if any(i in HAZARDS for i in ids):
                hold("attack", False)
                release_movement()
                halt(f"{[i for i in ids if i in HAZARDS][0]} next to the tunnel!")
                break
            col = dict(zip(cells, names[:len(cells)]))
            floor_name = names[len(cells)]
            solid = [c for c in cells if not (block_flags(col[c]) & PASS)]

            if mining_cell is not None and mining_cell not in solid:
                blocks_mined += 1          # the block we were mining is gone
                mining_cell = None
                rescan.set()               # every break can roll a chest: look right away

            if solid:
                c = solid[0]
                cid = block_id(col[c])
                if cid in CHEST_TYPES:
                    # an opened treasure chest lingers for a moment before it vanishes:
                    # stand still and wait for it (unopened ones are picked up by the
                    # chest logic above, since they're within reach)
                    hold("attack", False)
                    release_movement()
                    walk_from = None
                    chest_wait = chest_wait or now
                    if now - chest_wait > CHEST_TIMEOUT:
                        halt(f"chest at {c} is in the way and isn't going away.")
                        break
                    stop_event.wait(0.1)
                    continue
                chest_wait = None
                if cid in PROTECTED:
                    hold("attack", False)
                    release_movement()
                    halt(f"'{cid}' is in the way at {c}.")
                    break
                if cid not in TARGET_BLOCKS and not CLEAR_OBSTACLES:
                    hold("attack", False)
                    release_movement()
                    halt(f"'{cid}' is in the way at {c} (CLEAR_OBSTACLES is off).")
                    break
                release_movement()
                walker.reset()
                walk_from = None
                if c != mining_cell:
                    mining_cell, mine_t = c, None
                    solid_set = set(solid)

                    def is_open(p, solid_set=solid_set):
                        if p in solid_set:
                            return False
                        return bool(region.passable(*p))
                    mine_spot = face_point(c, eye, is_open, MINE_SPREAD)
                set_aim(("mine", c), mine_spot)
                tb = m.player_get_targeted_block(max_distance=reach)
                on = tb is not None and tuple(tb.position) in solid
                hold("attack", on)
                if on:
                    mine_t = mine_t or now
                    if now - mine_t > MAX_BREAK_TIME:
                        hold("attack", False)
                        halt(f"couldn't break '{cid}' at {c}.")
                        break
                stop_event.wait(0.02)
                continue

            # column clear: walk forward one block, staying on the center line
            hold("attack", False)
            chest_wait = None
            if not (block_flags(floor_name) & STAND) or block_flags(floor_name) & gf.DANGER:
                release_movement()
                halt(f"no safe floor ahead at {floor} ('{block_id(floor_name)}').")
                break
            fa = t_along(tun, feet)
            # stuck check: the column looks clear but we aren't moving forward, so
            # something the tunnel doesn't account for is in the way - re-measure the
            # tunnel from where we're actually standing
            if walk_from is None or abs(fa - walk_from[0]) > 0.25:
                walk_from = (fa, now)
            elif now - walk_from[1] > 1.5:
                release_movement()
                tun = make_tunnel(feet, start_yaw)
                m.echo(f"[chestFarm] not moving forward - re-measured tunnel: "
                       f"{tun['name']} at y={tun['y']}")
                walk_from = None
                continue
            target = t_point(tun, fa + step * 1.5, feet[1])
            look = t_point(tun, fa + step * 6.0, feet[1] + gf.EYE_HEIGHT - 0.25)
            set_aim(None, None, look)
            walker.drive(angles_to(feet[0], 0, feet[2], target[0], 0, target[2])[0], cam_yaw, now)
            stop_event.wait(0.03)
    finally:
        hold("attack", False)
        hold("use", False)
        release_movement()


# ---------------------------------------------------------------- camera
def camera():
    """Same turn profile / curves / wander / overshoot as ghostFarm, one call per frame."""
    yaw, pitch = m.player_orientation()
    prof = TurnProfile()
    last = time.perf_counter()

    cur_id = None
    react_until = 0.0
    curve = None
    prev_t = None
    ffy = ffp = 0.0
    wander_y = SmoothNoise(gf.AIM_WANDER, 0.8)
    wander_p = SmoothNoise(gf.AIM_WANDER * 0.6, 0.6)
    os_off = None
    os_phase = None
    os_until = 0.0
    base_decel = prof.decel

    def start_overshoot(dir_y, dir_p, amount, now):
        nonlocal os_off, os_phase, os_until, base_decel
        n = math.hypot(dir_y, dir_p)
        if n < 1e-6:
            return
        side = random.uniform(-0.25, 0.25)
        uy, up_ = dir_y / n, dir_p / n
        os_off = ((uy - up_ * side) * amount,
                  (up_ + uy * side * gf.CURVE_PITCH_SCALE) * amount)
        os_phase, os_until = "out", now + 0.6
        base_decel = prof.decel
        prof.decel *= 1.6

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
            aid, aim, look = state["aim_id"], state["aim"], state["look"]
            me = state["me"].predict(now) if state["me"] else None
        state["cam_yaw"] = yaw
        state["cam_pitch"] = pitch

        if me is None or (aim is None and look is None):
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

        tid = aid if aim is not None else "path"
        pt = aim if aim is not None else look
        tyaw, tpitch = angles_to(*me, *pt)
        close = aim is not None and math.hypot(pt[0] - me[0], pt[2] - me[2]) < CLOSE_YAW_LOCK
        if close:
            tyaw = yaw          # right above/below us: hold yaw, only adjust pitch

        if tid != cur_id:
            cur_id = tid
            end_overshoot()
            prof.new_target()
            prev_t, ffy, ffp = None, 0.0, 0.0
            if tid == "path":
                curve = RandomCurve(yaw, pitch, yaw, pitch)   # straight while walking
            else:
                rng = MINE_REACT if tid[0] == "mine" else (0.05, 0.14)
                react_until = now + random.uniform(*rng)
                curve = None

        if close:
            ffy = ffp = 0.0
        elif tid != "path" and prev_t is not None:
            ffy = 0.85 * ffy + 0.15 * max(-150, min(150, wrap_deg(tyaw - prev_t[0]) / dt))
            ffp = 0.85 * ffp + 0.15 * max(-150, min(150, (tpitch - prev_t[1]) / dt))
        prev_t = (tyaw, tpitch)

        if now < react_until:
            gyaw, gpitch, fy, fp = yaw, pitch, 0.0, 0.0
        else:
            if curve is None:
                curve = RandomCurve(yaw, pitch, tyaw, tpitch)
                d0 = math.hypot(wrap_deg(tyaw - yaw), tpitch - pitch)
                if tid[0] == "chest" and d0 > 8 and random.random() < gf.OVERSHOOT_CHANCE:
                    amt = min(random.uniform(*gf.OVERSHOOT_DEG), 0.12 * d0)
                    start_overshoot(wrap_deg(tyaw - yaw), tpitch - pitch, amt, now)

            oy, op = curve.offset(yaw, pitch, tyaw, tpitch)
            gyaw = tyaw + oy + wander_y(now)
            gpitch = tpitch + op + wander_p(now)
            fy, fp = ffy, ffp

            if os_phase == "out":
                gyaw, gpitch = gyaw + os_off[0], gpitch + os_off[1]
                if math.hypot(wrap_deg(gyaw - yaw), gpitch - pitch) < 0.4 or now > os_until:
                    os_phase, os_until = "pause", now + random.uniform(0.04, 0.12)
            elif os_phase == "pause":
                gyaw, gpitch = gyaw + os_off[0], gpitch + os_off[1]
                if now > os_until:
                    end_overshoot()
                    prof.new_target()

        yaw, pitch = prof.step(yaw, pitch, gyaw, gpitch, fy, fp, dt, now)
        m.player_set_orientation(yaw, pitch)


# ---------------------------------------------------------------- main
def start_chat_log():
    if not CHAT_LOG:
        return None
    try:
        import chatlog
    except Exception as e:
        m.echo(f"[chestFarm] chat logging off - couldn't load chatlog.py ({e})")
        return None
    stop = threading.Event()

    def run():
        try:
            chatlog.run(stop)
        except Exception as e:
            m.echo(f"[chestFarm] chat logging stopped: {e}")
    threading.Thread(target=run, daemon=True).start()
    time.sleep(0.2)
    return stop


def farming():
    global running
    chat_stop = start_chat_log()
    m.echo("Chest farming started...")
    running = True
    stop_event.clear()
    reset_state(m.player_orientation()[0])

    workers = [threading.Thread(target=f, daemon=True)
               for f in (stats_reader, scanner, brain, chat_watcher)]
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
        m.player_press_use(False)
        release_movement()
        m.echo(f"Farming stopped. Blocks mined: {blocks_mined} | Chests opened: {chests_opened}")
        if chat_stop is not None:
            time.sleep(0.3)
            chat_stop.set()


if __name__ == "__main__":
    with EventQueue() as event_queue:
        event_queue.register_key_listener()
        m.echo("Press F6 to start chest farming, F7 to stop.")

        while True:
            event = event_queue.get()
            if event.type == EventType.KEY:
                # F6 = Start (Key code 295)
                if event.key == 295 and event.action == 1:
                    if not running:
                        m.echo("Starting farming thread...")
                        threading.Thread(target=farming, daemon=True).start()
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
