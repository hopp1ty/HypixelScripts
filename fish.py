import minescript as m
from minescript import EventQueue, EventType
import time
import random
import threading

fish_caught = 0
stop_event = threading.Event()
running = False

def monitorJumper():
    global running
    while running and not stop_event.is_set():
        jumper = m.entities(name="Puddle Jumper", max_distance=7)
        if jumper:
            m.echo("Puddle Jumper detected, stopping.")
            stop_event.set()
            running = False
            return
        time.sleep(0.2)

def monitorEntity():
    global fish_caught, running
    running = True
    stop_event.clear()

    monitor_thread = threading.Thread(target=monitorJumper, daemon=True)
    monitor_thread.start()

    m.echo("cast rod")
    m.player_inventory_select_slot(3)
    for i in range(2):
        useItem()
    m.echo("finish rod cast")
    last_catch_time = time.time()

    while running and not stop_event.is_set():
#        if time.time() - last_catch_time > 20:
#            m.echo("Stuck state detected, recasting...")
#            killFish()
#            m.player_press_forward(True)
#            time.sleep(random.uniform(0.05, 0.15))
#            m.player_press_forward(False)
#            last_catch_time = time.time()

        fish_found = m.entities(name="!!!", max_distance=40)
        if fish_found:
            m.echo("Reeling in..")
            time.sleep(random.uniform(0.1, 0.3))
            #            for _ in range(2):
            useItem()
            time.sleep(random.uniform(0.1, 0.15))

#            killFish()
#            last_catch_time = time.time()
            fish_caught += 1
            m.echo(f"Fish caught: {fish_caught}")

            m.echo("fish after killFish ends")
            time.sleep(random.uniform(0.5,0.7))
            m.player_inventory_select_slot(3)
            m.echo("rod cast")
            useItem()
            m.echo("finish rod cast")
#            last_catch_time = time.time()

        time.sleep(0.2)
    m.player_press_sneak(False)
    running = False
    stop_event.set()
    m.echo("Fishing stopped")

def killFish():
    m.player_inventory_select_slot(0)
    for i in range(4):
        useItem()
        time.sleep(random.uniform(0.1, 0.25))
    m.echo("killed")
    time.sleep(1)
    m.echo("loop ended for killFish")

def useItem():
    m.player_press_use(True)
    m.player_press_use(False)

with EventQueue() as event_queue:
    event_queue.register_key_listener()
    m.echo("Press F6 to start fishing, F7 to stop fishing.")

    while True:
        event = event_queue.get()
        if event.type == EventType.KEY:
            # F6 = Start (Key code 295)
            if event.key == 295 and event.action == 1:
                if not running:
                    m.echo("Starting fishing thread...")
                    fishing_thread = threading.Thread(target=monitorEntity, daemon=True)
                    fishing_thread.start()
                else:
                    m.echo("Already fishing")

            # F7 = Stop (Key code 296)
            elif event.key == 296 and event.action == 1:
                if running:
                    m.echo("Stop signal received... stopping fishing.")
                    stop_event.set()
                    running = False
                else:
                    m.echo("Not fishing")
