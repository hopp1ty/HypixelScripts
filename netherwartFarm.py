import minescript as m
import threading
from minescript import EventQueue, EventType

running = False
prev_pos = None
threshold = 20
stop_event = threading.Event()
bot_thread = None
current_pos = None
just_warped = False

def wait(ms: int):
    step = 50
    elapsed = 0
    while elapsed < ms and running and not stop_event.is_set():
        stop_event.wait(step / 1000.0)
        if not running:
            break
        elapsed += step

def position_updater():
    global current_pos
    while running and not stop_event.is_set():
        current_pos = m.player_position()
        stop_event.wait(0.05)

def monitor():
    global prev_pos, running, current_pos, just_warped

    prev_pos = m.player_position()
    current_pos = prev_pos

    while running and not stop_event.is_set():
        yaw_target = 90
        pitch_target = -0.00
        yaw0, pitch0 = m.player_orientation()

        if abs(yaw_target - yaw0) > 2.0 or abs(pitch_target - pitch0) > 2.0:
            m.echo("Yaw or pitch changed! Stopping script.")
            running = False
            stop_event.set()
            break

        pos = current_pos
        if pos is None:
            stop_event.wait(0.05)
            continue

        if abs(pos[0] + 139.5) < 2.5 and abs(pos[2] - 48.5) < 2.5:
            stop_event.wait(2)
            m.echo("Warp point reached! Executing warp...")
            m.execute("/warp garden")
            stop_event.wait(5)
            m.echo("Resuming farming after warp.")
            prev_pos = m.player_position()
            current_pos = prev_pos
            just_warped = True
            stop_event.wait(0.5)
            continue

        # skip threshold check for as long as just_warped is True
        # only monitor() sets it, only farming() clears it
        if just_warped:
            prev_pos = pos
            stop_event.wait(0.05)
            continue

        dx = abs(pos[0] - prev_pos[0])
        dy = abs(pos[1] - prev_pos[1])
        dz = abs(pos[2] - prev_pos[2])
        if dx > threshold or dy > threshold or dz > threshold:
            m.echo("Sudden position change detected! Stopping script.")
            running = False
            stop_event.set()
            break

        prev_pos = pos
        stop_event.wait(0.05)

def check_blocked():
    global prev_pos, running
    last_pos = m.player_position()
    stop_event.wait(0.5)

    while running and not stop_event.is_set():
        stop_event.wait(2)
        
        if just_warped:
            last_pos = m.player_position()
            continue

        current_pos = m.player_position()
        dx = abs(current_pos[0] - last_pos[0])
        dy = abs(current_pos[1] - last_pos[1])
        dz = abs(current_pos[2] - last_pos[2])

        if dx < 0.01 and dy < 0.01 and dz < 0.01:
            m.echo("Player seems blocked by a block! Stopping script.")
            running = False
            stop_event.set()
            break
        last_pos = current_pos

def farming():
    global running, prev_pos, just_warped
    m.echo("Farming started...")
    running = True
    stop_event.clear()
    prev_pos = None

    m.player_set_orientation(yaw=90, pitch=-0.00)
    m.player_press_attack(True)
    m.player_press_forward(True)

    monitor_thread = threading.Thread(target=monitor, daemon=True)
    monitor_thread.start()
    blocked_thread = threading.Thread(target=check_blocked, daemon=True)
    blocked_thread.start()
    pos_thread = threading.Thread(target=position_updater, daemon=True)
    pos_thread.start()

    direction = True  # True = moving left (X decreasing)
    start = m.player_position()[0]

    while running and not stop_event.is_set():
        if just_warped:
            m.echo("Resetting direction after warp.")
            m.player_press_left(False)
            m.player_press_right(False)
            stop_event.wait(3)
            # wait for position_updater to reflect the new location
            stop_event.wait(0.5)
            start = m.player_position()[0]  # fresh blocking call, not current_pos
            m.echo(f"Post-warp start X: {start:.2f}")
            direction = True
            just_warped = False

        pos = m.player_position()
        current = pos[0]

        if direction:
            m.player_press_left(True)
            if current <= start - 5.5:
                m.echo("Flipping to right")
                m.player_press_left(False)
                direction = False
                stop_event.wait(0.4)
                start = current
        else:
            m.player_press_right(True)
            if current <= start - 5.5:
                m.echo("Flipping to left")
                m.player_press_right(False)
                direction = True
                stop_event.wait(0.4)
                start = current

        stop_event.wait(0.1)

    running = False
    m.player_press_left(False)
    m.player_press_right(False)
    m.player_press_forward(False)
    m.player_press_attack(False)
    m.echo("Farming stopped.")


with EventQueue() as event_queue:
    event_queue.register_key_listener()
    m.echo("Press F6 to start farming, F7 to stop farming.")

    while True:
        event = event_queue.get()
        if event.type == EventType.KEY:
            if event.key == 295 and event.action == 1 and not running:
                bot_thread = threading.Thread(target=farming, daemon=True)
                bot_thread.start()
            elif event.key == 296 and event.action == 1 and running:
                m.echo("Stop signal received... stopping farming.")
                stop_event.set()
                running = False