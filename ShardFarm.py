import minescript as m
import threading
from minescript import EventQueue, EventType
import random
import time
running = False
shard = 0
stop_event = threading.Event()



def monitorEntity():
    global shard, running
    running = True
    stop_event.clear()
    m.echo("Taking over")
    
    while running and not stop_event.is_set():
        pull = m.entities(name="REEL", max_distance = 15)
        if pull:
            time.sleep(random.uniform(0.01, 0.05))
            m.echo("Pulling")
            useItem()
            time.sleep(3)

            
            

def useItem():
    m.player_press_use(True)
    m.player_press_use(False)

with EventQueue() as event_queue:
    event_queue.register_key_listener()
    m.echo("Press F6 to start, F7 to stop.")

    while True:
        event = event_queue.get()
        if event.type == EventType.KEY:
            # F6 = Start (Key code 295)
            if event.key == 295 and event.action == 1:
                if not running:
                    m.echo("Starting thread...")
                    thread = threading.Thread(target=monitorEntity, daemon=True)
                    thread.start()
                else:
                    m.echo("Already running")

            # F7 = Stop (Key code 296)
            elif event.key == 296 and event.action == 1:
                if running:
                    m.echo("Stop signal received... stopping.")
                    stop_event.set()
                    running = False
                else:
                    m.echo("Not running")