#Waypoint Tracker
# Records the route you walk so zealotFarm.py (ROUTE_FILE) can follow it.
#   F8 = start / stop recording
#   F9 = mark this spot as a STOP (zealotFarm clears zealots around it before moving on)
#
# While recording, your position is sampled every SAMPLE_INTERVAL seconds. When you stop
# (or every SAVE_EVERY seconds, so nothing is lost if the game closes) it's saved to
#   minescript/routes/route_<date>_<time>.json   (this recording)
#   minescript/routes/latest.json                (copy of the newest one - what zealotFarm
#                                                  loads with ROUTE_FILE = "latest")
#
# The file has both the raw samples and a cleaned-up list of waypoints (straight stretches
# merged, every climb/drop and corner kept, points at most MAX_SPACING apart). zealotFarm
# walks the waypoints in order and loops back to the first one.
#
# Tips: walk the loop the way you want the farm script to walk it, at a normal pace, and
# end where you started (it notices and marks the route as a loop). Press F9 at each spot
# you want it to stop and clear zealots.
import minescript as m
from minescript import EventQueue, EventType
import json
import math
import os
import queue
import shutil
import threading
import time
from datetime import datetime

# ---------------------------------------------------------------- settings
SAMPLE_INTERVAL = 0.2       # seconds between position samples (Minescript calls are paced
                            #   by frames, so ~0.016 s is the fastest that's possible)
MIN_MOVE = 0.05             # skip samples that moved less than this (standing still)
TELEPORT_DIST = 12.0        # a jump this big between samples = warp/teleport: recording stops
SAVE_EVERY = 5.0            # seconds between autosaves while recording
LOOP_CLOSE = 6.0            # end this close to the start -> route is marked as a loop
SIMPLIFY_TOL = 0.6          # blocks a straight stretch may wander and still be merged
MAX_SPACING = 8.0           # never leave more than this many blocks between waypoints
KEY_RECORD = 297            # F8
KEY_STOP = 298              # F9
ROUTE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "routes")

# ---------------------------------------------------------------- state
lock = threading.Lock()
recording = False
samples = []                # [t, x, y, z]
stops = []                  # [x, y, z] marked with F9
started = None              # datetime the recording started
out_path = None
stop_sampling = threading.Event()


def dist(a, b):
    return math.sqrt(sum((p - q) ** 2 for p, q in zip(a, b)))


def hdist(a, b):
    return math.hypot(a[0] - b[0], a[2] - b[2])


# ---------------------------------------------------------------- simplification
def _seg_dist(p, a, b):
    """Distance from p to segment a-b (3D)."""
    ab = [b[i] - a[i] for i in range(3)]
    ap = [p[i] - a[i] for i in range(3)]
    L = sum(v * v for v in ab)
    t = 0.0 if L < 1e-9 else max(0.0, min(1.0, sum(ab[i] * ap[i] for i in range(3)) / L))
    return dist(p, [a[i] + ab[i] * t for i in range(3)])


def _rdp(pts, keep, tol):
    """Ramer-Douglas-Peucker on index range, never dropping indices in `keep`."""
    out = {0, len(pts) - 1} | keep
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        inner = [k for k in keep if i < k < j]
        if inner:                       # split at forced points first
            k = inner[len(inner) // 2]
            stack += [(i, k), (k, j)]
            continue
        best, bd = None, tol
        for k in range(i + 1, j):
            d = _seg_dist(pts[k], pts[i], pts[j])
            if d > bd:
                best, bd = k, d
        if best is not None:
            out.add(best)
            stack += [(i, best), (best, j)]
    return sorted(out)


def build_waypoints(raw, stop_pts):
    """Cleaned-up waypoint list from raw samples: [{x, y, z, stop}]."""
    pts = [s[1:4] for s in raw]
    if len(pts) < 2:
        return [{"x": p[0], "y": p[1], "z": p[2], "stop": False} for p in pts]
    keep = set()
    # height changes (stairs, slabs, drops) are always kept so the path follows them
    for k in range(1, len(pts)):
        if abs(pts[k][1] - pts[k - 1][1]) >= 0.25:
            keep.update((k - 1, k))
    # each F9 stop snaps to the nearest sample
    stop_idx = set()
    for sp in stop_pts:
        k = min(range(len(pts)), key=lambda i: dist(pts[i], sp))
        stop_idx.add(k)
    keep |= stop_idx
    idx = _rdp(pts, keep, SIMPLIFY_TOL)
    # enforce MAX_SPACING by adding samples in long gaps
    final = [idx[0]]
    for k in idx[1:]:
        for s in range(final[-1] + 1, k):
            if hdist(pts[final[-1]], pts[s + 1]) > MAX_SPACING:   # next sample too far
                final.append(s)
        final.append(k)
    return [{"x": round(pts[k][0], 2), "y": round(pts[k][1], 2), "z": round(pts[k][2], 2),
             "stop": k in stop_idx} for k in final]


# ---------------------------------------------------------------- saving
def save(final=False):
    with lock:
        raw = list(samples)
        stop_pts = list(stops)
        path, t0 = out_path, started
    if path is None or not raw:
        return None
    wps = build_waypoints(raw, stop_pts)
    length = sum(dist(raw[k][1:4], raw[k - 1][1:4]) for k in range(1, len(raw)))
    loop = len(raw) > 10 and dist(raw[0][1:4], raw[-1][1:4]) <= LOOP_CLOSE
    try:
        world = m.world_info().name
    except Exception:
        world = None
    data = {
        "version": 1,
        "created": t0.isoformat(timespec="seconds"),
        "world": world,
        "sample_interval": SAMPLE_INTERVAL,
        "complete": final,
        "loop": loop,
        "length_blocks": round(length, 1),
        "duration_s": round(raw[-1][0], 1),
        "stops": [{"x": round(p[0], 2), "y": round(p[1], 2), "z": round(p[2], 2)}
                  for p in stop_pts],
        "waypoints": wps,
        "samples": [[round(v, 3) for v in s] for s in raw],   # [t, x, y, z]
    }
    os.makedirs(ROUTE_DIR, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)
    shutil.copyfile(path, os.path.join(ROUTE_DIR, "latest.json"))
    return data


# ---------------------------------------------------------------- recording
def sampler():
    """Samples the player's position every SAMPLE_INTERVAL while recording."""
    global recording
    t_start = time.perf_counter()
    last_save = t_start
    last_report = t_start
    next_t = t_start
    while not stop_sampling.is_set():
        now = time.perf_counter()
        try:
            p = m.player_position()
        except Exception as e:
            m.echo(f"[waypointTracker] couldn't read position ({e})")
            stop_sampling.wait(0.5)
            continue
        with lock:
            prev = samples[-1][1:4] if samples else None
            if prev is not None and dist(p, prev) > TELEPORT_DIST:
                m.echo(f"[waypointTracker] jumped {dist(p, prev):.0f} blocks (warp?) - "
                       "stopping the recording here")
                recording = False
                stop_sampling.set()
                break
            if prev is None or dist(p, prev) >= MIN_MOVE:
                samples.append([now - t_start, p[0], p[1], p[2]])
            n = len(samples)
        if now - last_save >= SAVE_EVERY:
            last_save = now
            save()
        if now - last_report >= 10.0:
            last_report = now
            m.echo(f"[waypointTracker] recording... {n} points")
        next_t += SAMPLE_INTERVAL
        delay = next_t - time.perf_counter()
        if delay < 0:                        # fell behind (slow frame): don't burst-catch-up
            next_t = time.perf_counter()
            delay = 0
        stop_sampling.wait(delay)


def start_recording():
    global recording, samples, stops, started, out_path, sampler_thread
    with lock:
        samples, stops = [], []
        started = datetime.now()
        out_path = os.path.join(ROUTE_DIR, f"route_{started:%Y-%m-%d_%H-%M-%S}.json")
        recording = True
    stop_sampling.clear()
    sampler_thread = threading.Thread(target=sampler, daemon=True)
    sampler_thread.start()
    m.echo("[waypointTracker] RECORDING - walk your route. F9 = mark a stop, F8 = finish.")


def finish_recording():
    global recording
    recording = False
    stop_sampling.set()
    if sampler_thread is not None:
        sampler_thread.join(timeout=2.0)
    data = save(final=True)
    if data is None:
        m.echo("[waypointTracker] nothing recorded")
        return
    m.echo(f"[waypointTracker] saved {os.path.basename(out_path)} (also routes/latest.json): "
           f"{len(data['samples'])} samples -> {len(data['waypoints'])} waypoints, "
           f"{len(data['stops'])} stops, {data['length_blocks']:.0f} blocks, "
           f"{'loop' if data['loop'] else 'not a loop (ends away from the start)'}")


def mark_stop():
    try:
        p = m.player_position()
    except Exception as e:
        m.echo(f"[waypointTracker] couldn't read position ({e})")
        return
    with lock:
        stops.append(list(p))
        n = len(stops)
    m.echo(f"[waypointTracker] stop {n} marked at {p[0]:.0f}, {p[1]:.0f}, {p[2]:.0f}")


# ---------------------------------------------------------------- key listener
sampler_thread = None

if __name__ == "__main__":
    import scripthome_link as link

    my_job = link.my_job_id()
    with EventQueue() as event_queue:
        event_queue.register_key_listener()
        m.echo("[waypointTracker] F8 = start/stop recording, F9 = mark a stop")
        while True:
            try:
                event = event_queue.get(timeout=0.5)
            except queue.Empty:
                event = None
            if link.quit_requested(my_job):
                if recording:
                    finish_recording()
                m.echo("[waypointTracker] exiting (requested by scriptHome)")
                break
            # the sampler may have stopped by itself (warp detected): save what we have
            if not recording and sampler_thread is not None and not sampler_thread.is_alive() \
                    and out_path is not None and samples:
                finish_recording()
                sampler_thread = None
            if event is None or event.type != EventType.KEY or event.action != 1:
                continue
            if event.key == KEY_RECORD:
                if recording:
                    finish_recording()
                    sampler_thread = None
                else:
                    start_recording()
            elif event.key == KEY_STOP:
                if recording:
                    mark_stop()
                else:
                    m.echo("[waypointTracker] not recording - press F8 first")
    link.clear(my_job)
