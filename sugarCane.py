import minescript as m
import threading
from minescript import EventQueue, EventType
from minescript_plus import Util

running = False
prev_pos = None
threshold = 20
stop_event = threading.Event()
bot_thread = None
current_pos = None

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
    """Check yaw/pitch, warp point, and sudden movement every 50ms."""
    global prev_pos, running, current_pos

    prev_pos = m.player_position()
    current_pos = prev_pos

    while running and not stop_event.is_set():
        yaw_target = 135
        pitch_target = 0                   #constantly checks the set position for Farming
        yaw0, pitch0 = m.player_orientation()

        if abs(yaw_target - yaw0) > 2.0 or abs(pitch_target - pitch0) > 2.0:
            m.echo("Yaw or pitch changed! Stopping script.")
            running = False
            Util.play_sound(Util.get_soundevents().BELL_BLOCK, Util.get_soundsource().BLOCKS)
            stop_event.set()
            break

        pos = current_pos
        if pos  is None:
            continue

    pos = m.player_position()
    if abs(pos[0] + 238.5) < 2.5 and abs(pos[2] + 51.5) < 2.5:         #Coords X&Z for the sound
           m.echo("Warp point reached! Executing warp...")             #Plays a sound to let you know when end is near

           m.execute("/warp garden")
           stop_event.wait(5)
           Util.play_sound(Util.get_soundevents().BELL_BLOCK, Util.get_soundsource().BLOCKS)
           prev_pos = m.player_position()
           
       


    dx = abs(pos[0] - prev_pos[0])
    dy = abs(pos[1] - prev_pos[1])
    dz = abs(pos[2] - prev_pos[2])
    if dx > threshold or dy > threshold or dz > threshold:
            m.echo("Sudden position change detected! Stopping script.")
            running = False
            Util.play_sound(Util.get_soundevents().BELL_BLOCK, Util.get_soundsource().BLOCKS)
            stop_event.set()
            

    prev_pos = pos
    stop_event.wait(0.05)
def check_blocked():
    """Check every 300ms if the player is stuck and stop the script."""
    global prev_pos, running
    last_pos = m.player_position()
    stop_event.wait(0.5)

    while running and not stop_event.is_set():
        stop_event.wait(2)  # 300 ms
        current_pos = m.player_position()
        dx = abs(current_pos[0] - last_pos[0])
        dy = abs(current_pos[1] - last_pos[1])
        dz = abs(current_pos[2] - last_pos[2])

        if dx < 0.01 and dy < 0.01 and dz < 0.01:
            m.echo("Player seems blocked by a block! Stopping script.")
            running = False
            Util.play_sound()
            break
        last_pos = current_pos

def farming():
    global running, prev_pos
    m.echo("Farming started...")
    running = True
    stop_event.clear()
    prev_pos = None

    m.player_set_orientation(yaw=135, pitch= 0)
    m.player_press_attack(True)

    monitor_thread = threading.Thread(target=monitor, daemon=True)
    monitor_thread.start()
    blocked_thread = threading.Thread(target=check_blocked, daemon=True)
    blocked_thread.start()

    direction = True
    start = m.player_position()[2]  # z is [2], [0] is x instead

    while running and not stop_event.is_set():
        pos = m.player_position()
        current = pos[2] # z is [2], x is [0]

        
        if direction:
            m.player_press_left(True)

            # if Z or x decreased by 2, flip direction
            if current >= start + 3:    #if going direction where z or x increases , just add 2 instead
                m.echo("this should have flipped right")
                m.player_press_left(False)
                direction = not direction
                stop_event.wait(0.25)
                start = current  # update reference point
        else:
            m.player_press_backward(True)

            # if Z increased by 2, flip direction
            if current >= start + 3:        #if going direction where z or x increases , just add 2 instead
                m.echo("this should have flipped left")
                m.player_press_backward(False)
                direction = not direction
                stop_event.wait(0.25)
                start = current  # update reference point
        stop_event.wait(0.05)
    running = False
    m.player_press_left(False)
    m.player_press_backward(False)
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
                pos_thread = threading.Thread(target=position_updater, daemon=True)
                pos_thread.start()
            elif event.key == 296 and event.action == 1 and running:
                m.echo("Stop signal received... stopping farming.")
                stop_event.set()
                running = False