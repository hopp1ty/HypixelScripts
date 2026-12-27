# scriptHomeWindow - desktop-window version of the scriptHome launcher (tkinter).
#   Run in-game with:  \scriptHomeWindow
#   (The in-game menu version is scriptHome.pyj, run with \scriptHome.)
#
# Pick a script from the dropdown and press Start. Starting a script first stops the
# script that's already running (toggle "Stop other scripts first"), so you can switch
# from ghostFarm to zealotFarm without relogging.
#
# Stopping a script:
#   - scripts that use scripthome_link.py (ghostFarm, zealotFarm) are asked to exit
#     cleanly: farming stops, keys are released, the chat log is closed.
#   - any other script (or one that doesn't exit within STOP_TIMEOUT) is killed with
#     \killjob, and then all movement/attack keys are released so nothing stays held.
#
# The window is a normal desktop window (tkinter), shown on top of Minecraft.
import json
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

import minescript as m
import scripthome_link as link

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(link.FLAG_DIR, "settings.json")
STOP_TIMEOUT = 6.0      # sec to wait for a script to exit on its own before killing it
POLL_EVERY = 1.0        # sec between job-list refreshes

# .py files in the folder that are helpers/libraries, not scripts to launch
EXCLUDE = {"scripthome", "scripthomewindow", "scripthome_link", "chatlog", "lib_nbt", "minescript_plus"}
RELEASE_KEYS = ("forward", "backward", "left", "right", "jump", "sprint", "sneak",
                "attack", "use")


# ---------------------------------------------------------------- script discovery
def list_scripts():
    names = []
    for f in os.listdir(SCRIPT_DIR):
        base, ext = os.path.splitext(f)
        if ext == ".py" and not base.startswith("_") and base.lower() not in EXCLUDE:
            names.append(base)
    return sorted(names, key=str.lower)


def script_path(name):
    return os.path.join(SCRIPT_DIR, name + ".py")


def describe(name):
    """First comment line of the script, as a short description."""
    try:
        with open(script_path(name), encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if s.startswith("#"):
                    s = s.lstrip("#").strip()
                    if s:
                        return s
                elif s:
                    break
    except OSError:
        pass
    return ""


def supports_clean_exit(name):
    """True if the script checks scripthome_link for quit requests."""
    try:
        with open(script_path(name), encoding="utf-8", errors="replace") as f:
            return "scripthome_link" in f.read()
    except OSError:
        return False


def job_script(job):
    """Script name a Minescript job is running, e.g. 'ghostFarm'."""
    if not job.command:
        return ""
    cmd = os.path.basename(str(job.command[0]).lstrip("\\"))
    return cmd[:-3] if cmd.lower().endswith(".py") else cmd


# ---------------------------------------------------------------- settings
def load_settings():
    try:
        with open(SETTINGS_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(data):
    try:
        os.makedirs(link.FLAG_DIR, exist_ok=True)
        with open(SETTINGS_FILE, "w") as f:
            json.dump(data, f, indent=2)
    except OSError:
        pass


# ---------------------------------------------------------------- minescript actions
# All Minescript calls run on background threads (each call waits for a game frame),
# so the window never freezes. Results come back to the UI through ui_queue.
ui_queue = queue.Queue()
task_queue = queue.Queue()
stop_flag = threading.Event()


def status(msg):
    ui_queue.put(("status", msg))


def other_jobs():
    return [j for j in m.job_info() if not j.self]


def release_keys():
    for k in RELEASE_KEYS:
        try:
            getattr(m, "player_press_" + k)(False)
        except Exception:
            pass


def stop_job(job):
    name = job_script(job)
    if supports_clean_exit(name):
        status(f"Asking {name} (job {job.job_id}) to exit...")
        link.request_quit(job.job_id)
        deadline = time.time() + STOP_TIMEOUT
        while time.time() < deadline:
            if not any(j.job_id == job.job_id for j in other_jobs()):
                link.clear(job.job_id)
                status(f"{name} stopped.")
                return
            time.sleep(0.25)
        status(f"{name} didn't exit in time - killing it")
    m.execute(f"\\killjob {job.job_id}")
    time.sleep(0.3)
    release_keys()
    link.clear(job.job_id)
    status(f"{name} (job {job.job_id}) killed.")


def do_stop_ids(job_ids):
    jobs = [j for j in other_jobs() if j.job_id in job_ids]
    if not jobs:
        status("Nothing to stop.")
    for j in jobs:
        stop_job(j)


def do_stop_all():
    jobs = other_jobs()
    if not jobs:
        status("No scripts running.")
    for j in jobs:
        stop_job(j)


def do_start(name, args, stop_others):
    if stop_others:
        for j in other_jobs():
            stop_job(j)
    cmd = "\\" + name + (" " + args if args else "")
    m.execute(cmd)
    m.echo(f"[scriptHome] started {name}")
    status(f"Started {name}.")


def do_restart(name, args):
    for j in other_jobs():
        if job_script(j).lower() == name.lower():
            stop_job(j)
    do_start(name, args, stop_others=False)


def task_worker():
    """Runs start/stop actions one at a time, in order."""
    while not stop_flag.is_set():
        try:
            fn, a = task_queue.get(timeout=0.25)
        except queue.Empty:
            continue
        try:
            fn(*a)
        except Exception as e:
            status(f"Error: {e}")
        ui_queue.put(("busy", task_queue.qsize() > 0))


def job_poller():
    while not stop_flag.is_set():
        try:
            ui_queue.put(("jobs", other_jobs()))
        except Exception as e:
            ui_queue.put(("status", f"Can't read jobs: {e}"))
        stop_flag.wait(POLL_EVERY)


# ---------------------------------------------------------------- window
class ScriptHome:
    def __init__(self, root):
        self.root = root
        self.settings = load_settings()
        self.jobs = []

        root.title("scriptHome")
        root.resizable(False, False)
        pad = {"padx": 6, "pady": 3}
        frm = ttk.Frame(root, padding=8)
        frm.grid(sticky="nsew")

        # script picker
        ttk.Label(frm, text="Script").grid(row=0, column=0, sticky="w", **pad)
        self.script_var = tk.StringVar()
        self.combo = ttk.Combobox(frm, textvariable=self.script_var, state="readonly",
                                  width=28)
        self.combo.grid(row=0, column=1, sticky="ew", **pad)
        self.combo.bind("<<ComboboxSelected>>", lambda e: self.on_select())
        ttk.Button(frm, text="Refresh", width=8,
                   command=self.refresh_scripts).grid(row=0, column=2, **pad)

        self.desc_var = tk.StringVar()
        ttk.Label(frm, textvariable=self.desc_var, foreground="#555", wraplength=330
                  ).grid(row=1, column=0, columnspan=3, sticky="w", **pad)

        ttk.Label(frm, text="Args").grid(row=2, column=0, sticky="w", **pad)
        self.args_var = tk.StringVar(value=self.settings.get("args", ""))
        ttk.Entry(frm, textvariable=self.args_var).grid(row=2, column=1, columnspan=2,
                                                        sticky="ew", **pad)

        # start / stop
        btns = ttk.Frame(frm)
        btns.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(6, 2))
        for i, (txt, cmd) in enumerate((("Start", self.start), ("Stop", self.stop_selected_script),
                                        ("Restart", self.restart))):
            ttk.Button(btns, text=txt, command=cmd).grid(row=0, column=i, padx=4, sticky="ew")
            btns.columnconfigure(i, weight=1)

        self.stop_others = tk.BooleanVar(value=self.settings.get("stop_others", True))
        self.on_top = tk.BooleanVar(value=self.settings.get("on_top", True))
        ttk.Checkbutton(frm, text="Stop other scripts first", variable=self.stop_others,
                        command=self.save).grid(row=4, column=0, columnspan=2, sticky="w", **pad)
        ttk.Checkbutton(frm, text="Always on top", variable=self.on_top,
                        command=self.apply_on_top).grid(row=4, column=2, sticky="w", **pad)

        # running jobs
        ttk.Label(frm, text="Running").grid(row=5, column=0, columnspan=3, sticky="w",
                                            padx=6, pady=(8, 0))
        self.job_list = tk.Listbox(frm, height=6, activestyle="none")
        self.job_list.grid(row=6, column=0, columnspan=3, sticky="ew", **pad)
        self.job_list.insert(tk.END, "(no scripts running)")
        jb = ttk.Frame(frm)
        jb.grid(row=7, column=0, columnspan=3, sticky="ew")
        ttk.Button(jb, text="Stop selected", command=self.stop_selected_job
                   ).grid(row=0, column=0, padx=4, sticky="ew")
        ttk.Button(jb, text="Stop all", command=self.stop_all
                   ).grid(row=0, column=1, padx=4, sticky="ew")
        jb.columnconfigure(0, weight=1)
        jb.columnconfigure(1, weight=1)

        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(frm, textvariable=self.status_var, relief="sunken", anchor="w",
                  padding=(4, 2)).grid(row=8, column=0, columnspan=3, sticky="ew",
                                       padx=6, pady=(8, 0))

        self.refresh_scripts()
        self.apply_on_top()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.pump)

    # ---- helpers
    def selected_script(self):
        return self.script_var.get().strip()

    def save(self):
        self.settings.update(last_script=self.selected_script(),
                             args=self.args_var.get(),
                             stop_others=self.stop_others.get(),
                             on_top=self.on_top.get())
        save_settings(self.settings)

    def apply_on_top(self):
        self.root.attributes("-topmost", self.on_top.get())
        self.save()

    def refresh_scripts(self):
        names = list_scripts()
        self.combo["values"] = names
        cur = self.selected_script() or self.settings.get("last_script", "")
        if cur in names:
            self.script_var.set(cur)
        elif names:
            self.script_var.set(names[0])
        self.on_select()

    def on_select(self):
        name = self.selected_script()
        d = describe(name) if name else ""
        if name and not supports_clean_exit(name):
            d = (d + "\n" if d else "") + "(no clean-exit support - Stop will \\killjob it)"
        self.desc_var.set(d)
        self.save()

    def queue_task(self, fn, *args):
        task_queue.put((fn, args))
        self.status_var.set("Working...")

    # ---- buttons
    def start(self):
        name = self.selected_script()
        if not name:
            return
        running = [j for j in self.jobs if job_script(j).lower() == name.lower()]
        if running and not self.stop_others.get():
            self.status_var.set(f"{name} is already running (use Restart).")
            return
        self.save()
        self.queue_task(do_start, name, self.args_var.get().strip(), self.stop_others.get())

    def restart(self):
        name = self.selected_script()
        if name:
            self.save()
            self.queue_task(do_restart, name, self.args_var.get().strip())

    def stop_selected_script(self):
        name = self.selected_script()
        ids = [j.job_id for j in self.jobs if job_script(j).lower() == name.lower()]
        if not ids:
            self.status_var.set(f"{name} isn't running.")
            return
        self.queue_task(do_stop_ids, ids)

    def stop_selected_job(self):
        sel = self.job_list.curselection()
        if not sel or sel[0] >= len(self.jobs):
            self.status_var.set("Select a job in the list first.")
            return
        self.queue_task(do_stop_ids, [self.jobs[sel[0]].job_id])

    def stop_all(self):
        self.queue_task(do_stop_all)

    # ---- updates from the worker threads
    def pump(self):
        try:
            while True:
                kind, data = ui_queue.get_nowait()
                if kind == "status":
                    self.status_var.set(data)
                elif kind == "jobs":
                    self.show_jobs(data)
        except queue.Empty:
            pass
        self.root.after(100, self.pump)

    def show_jobs(self, jobs):
        key = [(j.job_id, j.status) for j in jobs]
        if key == [(j.job_id, j.status) for j in self.jobs]:
            return
        sel = self.job_list.curselection()
        sel_id = self.jobs[sel[0]].job_id if sel and sel[0] < len(self.jobs) else None
        self.jobs = jobs
        self.job_list.delete(0, tk.END)
        for i, j in enumerate(jobs):
            args = " ".join(str(a) for a in j.command[1:])
            self.job_list.insert(tk.END, f"[{j.job_id}] {job_script(j)} {args}  ({j.status})")
            if j.job_id == sel_id:
                self.job_list.selection_set(i)
        if not jobs:
            self.job_list.insert(tk.END, "(no scripts running)")

    def close(self):
        self.save()
        stop_flag.set()
        self.root.destroy()


def main():
    link.clear_all()
    threading.Thread(target=task_worker, daemon=True).start()
    threading.Thread(target=job_poller, daemon=True).start()
    root = tk.Tk()
    ScriptHome(root)
    m.echo("[scriptHome] window open - close it to exit scriptHome "
           "(scripts it started keep running)")
    root.mainloop()


if __name__ == "__main__":
    main()
