#Chest Farming Script (chest pathing)
# F6 = start, F7 = stop.
# Watches the area around you for chests. For each one it:
#   1. paths to a spot it can stand on that is within reach AND has a clear line of
#      sight to the chest (A*, never jumps - same walking rules as ghostFarm.py)
#   2. looks the way it is walking while the chest is hidden - it never aims at a
#      chest through walls
#   3. once the chest is in line of sight, turns onto it with ghostFarm's human-like
#      turn profile / random curves / overshoot
#   4. right-clicks it once when the crosshair is on it, then moves on to the next
# A sudden position change (warp / teleport) stops the script, same as ghostFarm.
# The previous tunnel-mining version is saved as chestFarm_miner.py.
#
# Shares its camera, pathing and line-of-sight code with ghostFarm.py (imported), so
# keep ghostFarm.py in the same folder. Turn speed / curve settings live there.
#
# Threads (each m.*() call waits one frame, so work is split up):
#   - scanner      : player pos, warp detection, cached blocks, chest list + line of sight
#   - brain        : picks a chest, paths to it, WASD, right-click
#   - chat_watcher : "You uncovered a treasure chest!" -> re-scan right away
#   - camera       : one player_set_orientation per frame (runs in the farming thread)
import minescript as m
from minescript import EventQueue, EventType
import heapq
import math
import queue
import time
import random
import threading

import ghostFarm as gf
from ghostFarm import (wrap_deg, angles_to, dist3, hdist, SmoothNoise, RandomCurve,
                       TurnProfile, Motion, Region, block_id, line_of_sight, clear_walk,
                       feet_cell, neighbors, advance_waypoint, wp_center, steer,
                       release_movement)

# ---------------------------------------------------------------- settings
CHEST_TYPES = {"chest", "trapped_chest"}
CHEST_RADIUS = 40               # x/z distance to look for chests
CHEST_Y = (-4, 6)               # blocks below/above your feet to look for chests
CHEST_MESSAGE = "uncovered a treasure chest"   # chat text when a chest spawns -> re-scan
CHEST_SPREAD = 0.18             # blocks: random aim spot on the chest
CHEST_PAUSE = (0.07, 0.17)      # sec to wait after clicking a chest before the next one
CHEST_TIMEOUT = 12.0            # sec before giving up on a chest
NO_PATH_GIVE_UP = 2.0           # sec with no path to a chest before skipping it
REACH_MARGIN = 0.5              # stand this much inside your reach

DEFAULT_REACH = 4.5             # block interaction range fallback (read live from the game)
DEFAULT_MOVE_SPEED = 0.1
SPRINT = True                  # sprint while walking
SCAN_REFRESH = 0.35             # sec between block scans
PATH_NODE_LIMIT = 6000          # A* search budget
CLOSE_YAW_LOCK = 0.6            # aim point closer than this horizontally -> hold yaw
SWITCH_MARGIN = 1.5             # blocks a new chest must be closer by to switch to it
LOOK_AHEAD = 3.0                # blocks along the path to look at while walking
LOOK_SMOOTH = 0.25              # sec: how slowly the walking look point follows the path
PATH_TURN_SPEED = (160, 260)    # deg/sec top turn speed while just looking where we walk
SIGHT_HOLD = 0.5                # sec to keep aiming at a chest after it blinks out of sight
NONE_IS_AIR = True              # get_block_region returns None for air (Minescript's region
                                #   reader stores null for air, and raises instead if chunks
                                #   aren't loaded); treat it as air (fast, one call) instead of
                                #   falling back to the slow getblocklist
threshold = 100                 # sudden position change (teleport) that stops the script
DEBUG = True
CHAT_LOG = True                 # save chat to minescript/chatLogs while farming (chatlog.py)

# ---------------------------------------------------------------- state
stop_event = threading.Event()
rescan = threading.Event()      # set = scanner re-reads the blocks right away
running = False
lock = threading.Lock()
state = {}
chests_opened = 0
_held = {}
_java = None


def reset_state():
    with lock:
        state.clear()
        state.update(
            me=None,          # Motion of the player's eye
            feet=None,
            region=None,
            chests={},        # (x, y, z) -> visible aim point or None (hidden)
            aim_id=None,      # what the camera is aiming at: ("chest", pos)
            aim=None,         # point the camera aims at
            look=None,        # point to look at while walking (no visible chest)
            cam_yaw=0.0,
            cam_pitch=0.0,
            mode="idle",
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


def set_mode(md):
    with lock:
        state["mode"] = md


# ---------------------------------------------------------------- player stats
def stats_reader():
    global _java
    last, warned = None, False
    while running and not stop_event.is_set():
        try:
            if _java is None:
                from java import JavaClass
                mc = JavaClass("net.minecraft.client.Minecraft").getInstance()
                attrs = JavaClass("net.minecraft.world.entity.ai.attributes.Attributes")
                _java = (mc, attrs)
            mc, attrs = _java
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


# ---------------------------------------------------------------- blocks / chests
_use_region_api = True
_region_warned = False


def fetch_area(feet, now):
    """Blocks around the player: (Region for pathing / sight, raw block list)."""
    global _use_region_api, _region_warned
    fx, fy, fz = (math.floor(v) for v in feet)
    r = CHEST_RADIUS + 2
    p1 = (fx - r, fy + CHEST_Y[0] - 2, fz - r)
    p2 = (fx + r, fy + CHEST_Y[1] + 2, fz + r)
    if _use_region_api:
        try:
            br = m.get_block_region(p1, p2)
            size = (br.x_length, br.y_length, br.z_length)
            blocks = br.blocks
            if NONE_IS_AIR:
                # every None is air (unloaded chunks make the call fail instead), so this
                # holds however much of the area is open space
                blocks = ["minecraft:air" if b is None else b for b in blocks]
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
    """Points on the chest facing the eye (top / bottom / sides), most-facing first."""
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


def chest_aim(region, eye, c):
    """First point on the chest facing the eye that is in line of sight, else None."""
    for p in chest_points(eye, c):
        if line_of_sight(region, eye, p):
            return p
    return None


# ---------------------------------------------------------------- pathing
def astar_to_chest(region, start, chest, reach):
    """
    A* over walkable cells (ghostFarm's neighbor rules: no jumping, short drops) to the
    nearest cell where the player can stand, reach the chest, and SEE it (no walls in
    between). Returns the list of cells or None.
    """
    gx, gy, gz = chest[0] + 0.5, chest[1] + 0.45, chest[2] + 0.5
    goal_cache = {}

    def is_goal(c):
        r = goal_cache.get(c)
        if r is None:
            eye = (c[0] + 0.5, c[1] + gf.EYE_HEIGHT, c[2] + 0.5)
            r = (dist3(eye, (gx, gy, gz)) <= reach
                 and chest_aim(region, eye, chest) is not None)
            goal_cache[c] = r
        return r

    def h(c):
        eye = (c[0] + 0.5, c[1] + gf.EYE_HEIGHT, c[2] + 0.5)
        return max(0.0, dist3(eye, (gx, gy, gz)) - reach)

    g = {start: 0.0}
    came = {start: None}
    heap = [(h(start), 0.0, start)]
    expanded = 0
    while heap and expanded < PATH_NODE_LIMIT:
        _, gc, c = heapq.heappop(heap)
        if gc > g[c]:
            continue
        if is_goal(c):
            path = []
            while c is not None:
                path.append(c)
                c = came[c]
            return path[::-1]
        expanded += 1
        for n, cost in neighbors(region, c):
            ng = gc + cost
            if ng < g.get(n, math.inf):
                g[n] = ng
                came[n] = c
                heapq.heappush(heap, (ng + h(n), ng, n))
    return None


class Walker:
    """Follows an A* path to a chest, same steering rules as ghostFarm's mover."""

    def __init__(self):
        self.path, self.key, self.t, self.idx = None, None, 0.0, 0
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

    def walk(self, feet, region, chest, reach, cam_yaw, bps, now):
        """
        Walk toward a spot with reach + sight of the chest. Returns (status, look):
          "walking" - moving along the path; look = point ahead on the path
          "arrived" - standing on a goal cell
          "nopath"  - no way there was found
        """
        stuck = False
        if self.stuck_pos is None or hdist(feet, self.stuck_pos) > max(0.2, bps * 0.2):
            self.stuck_pos, self.stuck_t = feet, now
        elif now - self.stuck_t > 0.9 and any(gf._keys.get(k) for k in
                                               ("forward", "backward", "left", "right")):
            stuck = True
            self.stuck_pos, self.stuck_t = feet, now

        if self.path is None or chest != self.key or now - self.t > 1.5 or stuck:
            self.path = astar_to_chest(region, feet_cell(region, feet), chest, reach)
            self.key, self.t, self.idx = chest, now, 1
        if self.path is None:
            release_movement()
            return "nopath", None
        if len(self.path) < 2 or (self.idx >= len(self.path) - 1
                                  and hdist(feet, wp_center(self.path[-1])) < 0.3):
            release_movement()
            return "arrived", None

        fy = feet_cell(region, feet)[1]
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
        return "walking", path_look(self.path, self.idx, feet)


def path_look(path, idx, feet):
    """
    A point LOOK_AHEAD blocks ahead along the path (measured along the path, starting
    from where we stand), at roughly eye level. It slides smoothly as we walk instead
    of hopping from block to block; near the end of the path it keeps going in the
    direction of the last step so the camera doesn't swing around.
    """
    pts = [tuple(feet)] + [wp_center(c) for c in path[idx:]]
    remaining = LOOK_AHEAD
    p = pts[-1]
    last_dir = None
    for a, b in zip(pts, pts[1:]):
        d = math.hypot(b[0] - a[0], b[2] - a[2])
        if d < 1e-6:
            continue
        last_dir = ((b[0] - a[0]) / d, (b[2] - a[2]) / d)
        if d >= remaining:
            t = remaining / d
            p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)
            remaining = 0.0
            break
        remaining -= d
    if remaining > 0 and last_dir is not None:    # path ran out: extend straight on
        p = (p[0] + last_dir[0] * remaining, p[1], p[2] + last_dir[1] * remaining)
    return (p[0], p[1] + gf.EYE_HEIGHT - 0.2, p[2])


# ---------------------------------------------------------------- tracker thread
def tracker():
    """
    Player position every frame, on its own so the camera always has a fresh eye
    position no matter how long a block scan takes (a slow scan used to make the
    camera jump). Also does the warp detection.
    """
    prev_pos = None
    while running and not stop_event.is_set():
        try:
            me = m.player_position()
        except Exception as e:
            m.echo(f"position read failed: {e}")
            stop_event.wait(0.2)
            continue
        now = time.perf_counter()
        if prev_pos is not None and any(abs(a - b) > threshold for a, b in zip(me, prev_pos)):
            halt("Sudden position change detected!")
            break
        prev_pos = me
        eye = (me[0], me[1] + gf.EYE_HEIGHT, me[2])
        with lock:
            if state["me"] is None:
                state["me"] = Motion(eye, now)
            else:
                state["me"].update(eye, now)
            state["feet"] = tuple(me)


# ---------------------------------------------------------------- scanner thread
def scanner():
    region, chest_list = None, []
    last_debug = 0.0
    while running and not stop_event.is_set():
        now = time.perf_counter()
        with lock:
            me = state["feet"]
        if me is None:
            stop_event.wait(0.05)
            continue
        try:
            if (region is None or rescan.is_set() or now - region.t > SCAN_REFRESH
                    or hdist(me, region.center) > 1.5 or abs(me[1] - region.center[1]) > 1):
                rescan.clear()
                region, blocks = fetch_area(me, now)
                chest_list = find_chests(region, blocks)
        except Exception as e:
            m.echo(f"scan failed: {e}")
            stop_event.wait(0.2)
            continue

        with lock:
            me = state["feet"]      # fresh position for the line-of-sight checks
        eye = (me[0], me[1] + gf.EYE_HEIGHT, me[2])
        chests = {c: chest_aim(region, eye, c) for c in chest_list
                  if hdist(me, (c[0] + 0.5, 0, c[2] + 0.5)) <= CHEST_RADIUS + 0.5}

        with lock:
            state["region"] = region
            state["chests"] = chests
            mode = state["mode"]

        if DEBUG and now - last_debug > 3.0:
            last_debug = now
            vis = sum(1 for v in chests.values() if v is not None)
            m.echo(f"[chestFarm] mode={mode} opened={chests_opened} nearby={len(chests)} "
                   f"visible={vis} blocks={region.source} {region.known:.0%} known")
        rescan.wait(0.04)       # wakes early when a chest message asks for it


# ---------------------------------------------------------------- chat watcher
def chat_watcher():
    """'You uncovered a treasure chest!' -> re-scan right away."""
    with EventQueue() as events:
        events.register_chat_listener()
        while running and not stop_event.is_set():
            try:
                ev = events.get(timeout=0.25)
            except queue.Empty:
                continue
            if ev.type == EventType.CHAT and CHEST_MESSAGE in ev.message.lower():
                rescan.set()


# ---------------------------------------------------------------- brain thread
def click_use():
    hold("use", True)
    stop_event.wait(random.uniform(0.03, 0.07))
    hold("use", False)


def brain():
    global chests_opened
    walker = Walker()
    done = set()            # chests clicked / given up on (until they disappear)
    locked = None
    lock_t = 0.0
    nopath_since = None
    seen_t = -1e9           # last time the locked chest was in line of sight
    aiming_since = None     # when we started trying to put the crosshair on the chest
    chest_off = (0.0, 0.0, 0.0)
    pause_until = 0.0
    try:
        while running and not stop_event.is_set():
            now = time.perf_counter()
            with lock:
                feet, region, chests = state["feet"], state["region"], state["chests"]
                cam_yaw, reach, bps = state["cam_yaw"], state["reach"], state["bps"]
            if feet is None or region is None:
                stop_event.wait(0.05)
                continue
            eye = (feet[0], feet[1] + gf.EYE_HEIGHT, feet[2])
            done &= set(chests)     # forget chests that are gone (a new one may spawn there)

            if locked is not None and locked not in chests:
                locked = None       # chest vanished
                walker.reset()

            if now < pause_until:
                release_movement()
                set_aim(None, None)
                stop_event.wait(0.03)
                continue

            def cdist(c):
                return dist3(eye, (c[0] + 0.5, c[1] + 0.45, c[2] + 0.5))

            # always head for the chest closest to the player; switch to a new one only
            # if it's clearly closer (SWITCH_MARGIN) and we're not about to click ours
            cands = [c for c in chests if c not in done]
            if not cands:
                locked = None
                release_movement()
                set_aim(None, None)
                set_mode("idle")
                stop_event.wait(0.05)
                continue
            best = min(cands, key=cdist)
            clicking = (locked is not None and chests.get(locked) is not None
                        and cdist(locked) <= reach - 0.3)
            if locked is None or (best != locked and not clicking
                                  and cdist(best) < cdist(locked) - SWITCH_MARGIN):
                locked = best
                lock_t, nopath_since, seen_t, aiming_since = now, None, -1e9, None
                chest_off = tuple(random.uniform(-CHEST_SPREAD, CHEST_SPREAD) for _ in range(3))
                walker.reset()
                set_mode("chest")
                m.echo(f"[chestFarm] going to chest at {locked} ({cdist(locked):.1f} blocks)")

            if now - lock_t > CHEST_TIMEOUT:
                m.echo(f"[chestFarm] giving up on chest at {locked}")
                done.add(locked)
                locked = None
                release_movement()
                continue

            # aim at a fixed spot on the chest (center + small random offset) rather than
            # whichever face happens to be visible, so the target doesn't jump around
            vis = chests.get(locked)
            if vis is not None:
                seen_t = now
            in_sight = vis is not None or now - seen_t < SIGHT_HOLD   # ignore brief flicker
            aim = None
            if in_sight:
                aim = (locked[0] + 0.5 + chest_off[0], locked[1] + 0.45 + chest_off[1] * 0.6,
                       locked[2] + 0.5 + chest_off[2])

            # visible and in reach: stand still, aim, click
            if vis is not None and dist3(eye, aim) <= reach - 0.3:
                release_movement()
                walker.reset()
                nopath_since = None
                aiming_since = aiming_since or now
                if now - aiming_since > 0.8:
                    # center seems covered (corner in the way): aim at the visible face
                    aim = (vis[0] + chest_off[0] * 0.5, vis[1] + chest_off[1] * 0.3,
                           vis[2] + chest_off[2] * 0.5)
                set_aim(("chest", locked), aim)
                tb = m.player_get_targeted_block(max_distance=reach)
                if (tb is not None and tuple(tb.position) == locked
                        and block_id(tb.type) in CHEST_TYPES):
                    aiming_since = None
                    click_use()
                    chests_opened += 1
                    m.echo(f"[chestFarm] chest opened. Chests: {chests_opened}")
                    done.add(locked)
                    locked = None
                    pause_until = time.perf_counter() + random.uniform(*CHEST_PAUSE)
                stop_event.wait(0.03)
                continue

            # otherwise walk there; look along the path until the chest is in sight
            aiming_since = None
            status, look = walker.walk(feet, region, locked, reach - REACH_MARGIN,
                                       cam_yaw, bps, now)
            if aim is not None:
                set_aim(("chest", locked), aim)     # in sight: track it while walking
            else:
                set_aim(None, None, look)           # hidden: look where we're going
            if status == "nopath":
                nopath_since = nopath_since or now
                if now - nopath_since > NO_PATH_GIVE_UP:
                    m.echo(f"[chestFarm] no path to chest at {locked} - skipping")
                    done.add(locked)
                    locked = None
            else:
                nopath_since = None
            stop_event.wait(0.04)
    finally:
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
    sm_look = None          # smoothed walking look point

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
            # nothing to look at: coast to a stop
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
            sm_look = None
            end_overshoot()
            continue

        tid = aid if aim is not None else "path"
        if aim is not None:
            pt, sm_look = aim, None
        else:
            # walking: glide the look point after the path instead of snapping to it
            if sm_look is None:
                sm_look = look
            else:
                k = 1 - math.exp(-dt / LOOK_SMOOTH)
                sm_look = tuple(s + (l - s) * k for s, l in zip(sm_look, look))
            pt = sm_look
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
                # just looking where we walk: calm turns, not flicks
                prof.max_speed = random.uniform(*PATH_TURN_SPEED)
            else:
                react_until = now + random.uniform(0.05, 0.14)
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
                if d0 > 8 and random.random() < gf.OVERSHOOT_CHANCE:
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
    rescan.clear()
    reset_state()

    workers = [threading.Thread(target=f, daemon=True)
               for f in (stats_reader, tracker, scanner, brain, chat_watcher)]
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
        m.player_press_use(False)
        release_movement()
        m.echo(f"Farming stopped. Chests opened: {chests_opened}")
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
