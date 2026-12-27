from minescript import player, system
running = False


def farming():

    global running
    running = True

    player.set_orientation(yaw=154.1, pitch=0)

    while running:
        player.press_backward(True)
        system.wait(40)
        player.press_backward(False)
        player.press_forward(True)
        system.wait(40)
        player.press_forward(False)

def on_tick():
    global running
    pos = player.pos();
    if abs(pos.x + 45.7) < 0.5 and abs(pos.z + 235.488) < 0.5:
        player.play_sound("minecraft:block.bell.use")
        running = False

@system.keybind("key.keyboard.f6")
def start_farming():
    global running
    if not running:
        farming()

@system.keybind("key.keyboard.f7")
def stop_farming():
    global running
    if running:
        running = False
