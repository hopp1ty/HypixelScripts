r"""
chatlog.py - saves every chat message to a text file while it runs.

ghostFarm.py starts this automatically when farming starts (F6) and stops it on F7.
It can also run on its own:   \chatlog      (stop with \killjob <id>, see \jobs)

Messages go to minescript/chatLogs/chat_<date>_<time>.txt, one timestamped line per
message. The file is flushed after every line, so it's readable while running.
"""
import os
import queue
import time
from datetime import datetime

from minescript import EventQueue, EventType, echo

LOG_DIR = r"C:\Users\_NAME_\AppData\Roaming\.minecraft\minescript\chatLogs"
FILTER = None          # e.g. "[ghostFarm]" to only save lines containing that text


def run(stop_event=None):
    """Log chat until stop_event is set (or forever if None). Returns the file path."""
    os.makedirs(LOG_DIR, exist_ok=True)
    path = os.path.join(LOG_DIR, datetime.now().strftime("chat_%Y-%m-%d_%H-%M-%S.txt"))
    echo(f"[chatlog] saving chat to {path}")
    with open(path, "a", encoding="utf-8") as f, EventQueue() as events:
        events.register_chat_listener()
        while stop_event is None or not stop_event.is_set():
            try:
                ev = events.get(timeout=0.25)   # wake up regularly to check for stop
            except queue.Empty:
                continue
            if ev.type != EventType.CHAT:
                continue
            if FILTER and FILTER not in ev.message:
                continue
            stamp = datetime.fromtimestamp(getattr(ev, "time", None) or time.time())
            f.write(f"{stamp:%H:%M:%S} {ev.message}\n")
            f.flush()
    return path


if __name__ == "__main__":
    run()
