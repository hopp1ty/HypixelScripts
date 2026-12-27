r"""
fusion.py - Repeatedly clicks the fusion button in the "Fusion Box" menu,
then the green confirm box in the "Confirm Fusion" menu.

Usage:  \fusion      (then F6 = start, F7 = stop)
Run \killjob to exit the script entirely.
"""
import threading
import time
import traceback
import minescript as m
from minescript import EventQueue, EventType
from minescript_plus import Inventory

KEY_START = 295  # GLFW F6
KEY_STOP = 296   # GLFW F7
KEY_PRESS = 1

COLS = 9

def slot(row, col):
    """Chest slot index for a 0-based row/column in a 9-wide container."""
    return row * COLS + col

# Fusion Box: bottom row (row 5), the box right of the sign (sign is col 1)
FUSION_BUTTON = slot(5, 2)   # 47
# Confirm Fusion: green box, row 3, col 6
CONFIRM_BUTTON = slot(3, 6)  # 33

DELAY_AFTER_CONFIRM = 0.5    # seconds between fusions
CHAT_LOG = True              # save chat to minescript/chatLogs while running (chatlog.py)

stop_event = threading.Event()
worker = None
chat_stop = None


def start_chat_log():
    """Run chatlog.py in a background thread; returns its stop event (or None)."""
    if not CHAT_LOG:
        return None
    try:
        import chatlog
    except Exception as e:
        m.echo(f"[fusion] chat logging off - couldn't load chatlog.py ({e})")
        return None
    stop = threading.Event()

    def run():
        try:
            chatlog.run(stop)
        except Exception as e:
            m.echo(f"[fusion] chat logging stopped: {e}")
    threading.Thread(target=run, daemon=True).start()
    time.sleep(0.2)   # let the chat listener register before the first message
    return stop


def stop_chat_log():
    global chat_stop
    if chat_stop is not None:
        time.sleep(0.3)   # give the last messages time to reach the log
        chat_stop.set()
        chat_stop = None

def wait_for_screen(title, timeout=5.0):
    """Waits for a screen whose name contains title. False on timeout or stop."""
    end = time.time() + timeout
    while time.time() < end and not stop_event.is_set():
        name = m.screen_name()
        if name and title.lower() in name.lower():
            return True
        time.sleep(0.05)
    return False

def fusion_loop():
    try:
        run_fusions()
    except Exception as e:
        # Echo the error (and where it happened) so it lands in the chat log.
        m.echo(f"[fusion] error: {e!r}")
        for line in traceback.format_exc().strip().splitlines():
            m.echo(f"[fusion] {line}")
    finally:
        stop_event.set()
        m.echo("[fusion] stopped.")
        stop_chat_log()

def run_fusions():
    while not stop_event.is_set():
        if not wait_for_screen("Fusion Box", timeout=1.0):
            continue  # keep waiting until the Fusion Box is open

        Inventory.click_slot(FUSION_BUTTON)

        if not wait_for_screen("Confirm Fusion"):
            continue
        time.sleep(0.15)  # let the items load into the menu
        if stop_event.is_set():
            break

        Inventory.click_slot(CONFIRM_BUTTON)
        stop_event.wait(DELAY_AFTER_CONFIRM)

def start():
    global worker, chat_stop
    if worker and worker.is_alive():
        m.echo("[fusion] already running.")
        return
    stop_event.clear()
    chat_stop = start_chat_log()
    worker = threading.Thread(target=fusion_loop, daemon=True)
    worker.start()
    m.echo("[fusion] started (F7 to stop).")

def stop():
    if not (worker and worker.is_alive()):
        m.echo("[fusion] not running.")
        return
    m.echo("[fusion] stop signal received...")
    stop_event.set()
    worker.join(timeout=6)

def main():
    m.echo("Fusion ready: F6 = start, F7 = stop.")
    with EventQueue() as events:
        events.register_key_listener()
        while True:
            event = events.get()
            if event.type != EventType.KEY or event.action != KEY_PRESS:
                continue
            if event.key == KEY_START:
                start()
            elif event.key == KEY_STOP:
                stop()

main()
