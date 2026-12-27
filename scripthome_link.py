# scripthome_link.py - tiny shared helper so scriptHome.py can ask a running script to
# exit cleanly (stop farming, release keys, unregister its key listener) instead of
# having to relog. Not a script to run by itself.
#
# How it works: scriptHome writes a flag file named after the target's Minescript job
# id; the script checks for it every half second (see quit_requested) and exits.
#
# Using it in a script with an EventQueue loop:
#     import scripthome_link as link
#     my_job = link.my_job_id()
#     while True:
#         try:
#             event = event_queue.get(timeout=0.5)
#         except queue.Empty:
#             event = None
#         if link.quit_requested(my_job):
#             ...stop cleanly...
#             break
#     link.clear(my_job)
import os

FLAG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".scripthome")


def _flag(job_id):
    return os.path.join(FLAG_DIR, f"quit_{job_id}")


def my_job_id():
    """This script's Minescript job id (None if it can't be found)."""
    try:
        import minescript as m
        return next((j.job_id for j in m.job_info() if j.self), None)
    except Exception:
        return None


def request_quit(job_id):
    os.makedirs(FLAG_DIR, exist_ok=True)
    with open(_flag(job_id), "w") as f:
        f.write("quit")


def quit_requested(job_id):
    return job_id is not None and os.path.exists(_flag(job_id))


def clear(job_id):
    try:
        os.remove(_flag(job_id))
    except OSError:
        pass


def clear_all():
    """Remove leftover flags (job ids restart from 1 when Minecraft restarts)."""
    try:
        for name in os.listdir(FLAG_DIR):
            if name.startswith("quit_"):
                os.remove(os.path.join(FLAG_DIR, name))
    except OSError:
        pass
