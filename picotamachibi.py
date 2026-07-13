# from icons import food_icon
#
# ESP8266 deploy note: this file must be precompiled before flashing.
# The ESP8266 only has ~36KB free RAM, and MicroPython compiles a .py
# file's source into bytecode at import time - once this file grew past
# ~400 lines (adding the watchdog/animations), that compile step alone
# started throwing MemoryError before a single line of the game ever ran.
# Fix: compile ahead of time and let the board import bytecode directly.
#
#   cp picotamachibi.py game.py && mpy-cross game.py -o game.mpy
#   mpremote cp game.mpy :game.mpy
#   mpremote cp main.py :main.py   # the 1-line "import game" stub
#
from machine import I2C, Pin, WDT
from gui.ssd1306 import *
from icon import Animate, Icon, Toolbar, Button, Event, GameState
from time import sleep, sleep_ms
import framebuf
import math
import sys

# Hardware watchdog: if the main loop ever stops feeding this (a true
# hang - I2C lockup, infinite loop, etc), the board force-reboots on its
# own instead of sitting frozen forever. On this ESP8266 build the SDK
# only accepts exactly 5000ms - it's not a configurable range.
wdt = WDT(timeout=5000)

# Not every MicroPython port ships randint (ESP8266's random module only
# has getrandbits/seed), so fall back to building it ourselves.
import random
try:
    from random import randint
except ImportError:
    def randint(a, b):
        return a + random.getrandbits(16) % (b - a + 1)

def clamp(value, low=0, high=99):
    return max(low, min(high, value))

# --- Board wiring ---
# Raspberry Pi Pico:      sda=Pin(0),  scl=Pin(1),  buttons on Pin(2,3,4)
# ESP8266 NodeMCU (this build): sda=D2/GPIO4, scl=D1/GPIO5, buttons D5/D6/D7
sda = Pin(4)
scl = Pin(5)

i2c = I2C(scl=scl, sda=sda)

oled = SSD1306_I2C(width=128, height=64, i2c=i2c)
oled.init_display()
print(f"oled: {oled}")

# load icons
food = Icon('food.pbm', width=16, height=16, name="food")
lightbulb = Icon('lightbulb.pbm', width=16, height=16, name="lightbulb")
game = Icon('game.pbm', width=16, height=16, name="game")
firstaid = Icon('firstaid.pbm', width=16, height=16, name="firstaid")
toilet = Icon('toilet.pbm', width=16, height=16, name="toilet")
heart = Icon('heart.pbm', width=16, height=16, name="heart")
call = Icon('call.pbm', width=16, height=16, name="call")

# Set Animations
poopy =    Animate(x=96, y=48, width=16, height=16, filename='poop')
baby =     Animate(x=48, y=16, width=48, height=48, animation_type="bounce", filename='baby_bounce')
eat =      Animate(x=48, y=16, width=48, height=48, filename='eat')
babyzzz =  Animate(x=48, y=16, width=48, height=48, animation_type="loop", filename='baby_zzz')
death =    Animate(x=48, y=16, animation_type='bounce', filename="skull")
go_potty = Animate(filename="potty", animation_type='bounce',x=64,y=16, width=48, height=48)

# Set the game state
gamestate = GameState()

# Append states to the states dictionary
gamestate.states["sleeping"] = False      # Baby is not sleeping
gamestate.states["feeding_time"] = False  # Baby is not eating
gamestate.states["cancel"] = False
gamestate.states["unwell"] = False
gamestate.states["health"] = 10
gamestate.states["happiness"] = 10
gamestate.states["sleepiness"] = 10
gamestate.states["tired"] = False

# Game Variables
TIREDNESS = 5 # seconds
POOP_MIN = 5 # seconds
POOP_MAX = 100 # seconds
SLEEP_DURATION = 5 # seconds


def tired():
    gamestate.states["sleepiness"] -= 1
    if gamestate.states["sleepiness"] < 0:
        gamestate.states["sleepiness"] = 0
    tiredness.start(TIREDNESS * 1000)
    
def wakeup():
    gamestate.states["sleepiness"] = 10
    gamestate.states["sleeping"] = False
    gamestate.states["happiness"] = clamp(gamestate.states["happiness"] + 1)
    gamestate.states["health"] = clamp(gamestate.states["health"] + 1)
    babyzzz.set = False
    baby.set = True
    print("Waking up")
    
def poop_check():
    if not gamestate.states["sleeping"]:
        go_potty.loop(no=1)
        baby.set = False
        go_potty.set = True
        print("poop time")
    
def clear():
    """ Clear the screen """
    oled.fill_rect(0,0,128,64,0)

def draw_stats():
    """ Show health/energy/happiness in the side margins that the baby
    animation (x=48..96) never touches, so stats are always visible """
    oled.fill_rect(0, 16, 46, 48, 0)
    oled.text("HP", 0, 18)
    oled.text(str(gamestate.states["health"]), 0, 27)
    oled.text("NRG", 0, 40)
    oled.text(str(gamestate.states["sleepiness"]), 0, 49)

    oled.fill_rect(98, 16, 30, 48, 0)
    oled.text("FUN", 98, 18)
    oled.text(str(gamestate.states["happiness"]), 98, 27)

# --- Procedural feedback animations ---
# Every toolbar action used to show a static text popup (a MemoryError trap
# on this board, see the icon.py fix). These replace that with tiny shapes
# drawn frame-by-frame straight to the framebuffer - same trick as the
# smiley-face test, so there are no extra sprite assets or RAM cost beyond
# a handful of draw calls.

def _play(frame_fn, n=8, delay=70):
    """ Clear the popup area, draw n procedural frames, then clear again """
    for i in range(n):
        wdt.feed()
        oled.fill_rect(0, 16, 128, 48, 0)
        frame_fn(i)
        oled.show()
        sleep_ms(delay)
    oled.fill_rect(0, 16, 128, 48, 0)

def _anim_yum(i):
    """ Food finished: a ring pulsing outward """
    r = 2 + i * 3
    oled.ellipse(64, 40, r, r, 1)

def _anim_game(i):
    """ Play: a ball bouncing along the ground """
    bounce = (0, -4, -8, -12, -8, -4, 0, 0)
    cx = 40 + i * 6
    cy = 44 + bounce[i % 8]
    oled.fill_rect(20, 54, 88, 1, 1)
    oled.ellipse(cx, cy, 5, 5, 1, True)

def _anim_firstaid(i):
    """ First aid: a flashing plus sign """
    if i % 2 == 0:
        oled.fill_rect(59, 24, 10, 28, 1)
        oled.fill_rect(50, 33, 28, 10, 1)

def _anim_heart(i):
    """ Love: a heart pulsing bigger then smaller """
    sizes = (4, 6, 8, 10, 10, 8, 6, 4)
    r = sizes[i % 8]
    cx, cy = 64, 36
    half = r // 2
    oled.ellipse(cx - half, cy, half, half, 1, True)
    oled.ellipse(cx + half, cy, half, half, 1, True)
    for row in range(r):
        w = r * 2 - row * 2
        if w <= 0:
            break
        oled.fill_rect(cx - w // 2, cy + row, w, 1, 1)

def _anim_call(i):
    """ Call: a phone with expanding ring waves """
    cx, cy = 64, 40
    oled.fill_rect(cx - 6, cy - 10, 12, 20, 1)
    for k in range(1, (i % 4) + 1):
        r = 10 + k * 6
        oled.ellipse(cx, cy, r, r, 1, False)

def _anim_sleep(i):
    """ Going to sleep: a crescent moon plus growing zzz's """
    cx, cy = 60, 36
    oled.ellipse(cx, cy, 12, 12, 1, True)
    oled.ellipse(cx + 6, cy - 4, 10, 10, 0, True)
    for k in range((i % 3) + 1):
        oled.text("z", 78 + k * 6, 26 - k * 6, 1)

def _anim_wake(i):
    """ Waking up: a sun with growing rays """
    cx, cy = 64, 38
    oled.ellipse(cx, cy, 8, 8, 1, True)
    for a in range(0, 360, 45):
        rad = math.radians(a)
        x1 = int(cx + 11 * math.cos(rad))
        y1 = int(cy + 11 * math.sin(rad))
        x2 = int(cx + (14 + i) * math.cos(rad))
        y2 = int(cy + (14 + i) * math.sin(rad))
        oled.line(x1, y1, x2, y2, 1)

def _anim_clean(i):
    """ Toilet: an expanding cleaning-sparkle starburst """
    cx, cy = 64, 38
    for k in range(8):
        rad = math.radians(k * 45 + i * 10)
        length = 6 + i * 2
        x2 = int(cx + length * math.cos(rad))
        y2 = int(cy + length * math.sin(rad))
        oled.line(cx, cy, x2, y2, 1)

def build_toolbar():
    print("building toolbar")
    toolbar = Toolbar()
    toolbar.spacer = 2
    toolbar.additem(food)    
    toolbar.additem(lightbulb)
    toolbar.additem(game)
    toolbar.additem(firstaid)
    toolbar.additem(toilet)
    toolbar.additem(heart)
    toolbar.additem(call)
    return toolbar

def do_toolbar_stuff():
    if tb.selected_item == "food":
        gamestate.states["feeding_time"] = True
        gamestate.states["sleeping"] = False
        baby.set = False
        babyzzz.set = False
        eat.set = True
            
    if tb.selected_item == "game":
        print("game")
        _play(_anim_game)
        clear()
        gamestate.states["happiness"] = clamp(gamestate.states["happiness"] + 10)
    if tb.selected_item == "toilet":
        _play(_anim_clean)
        poopy.set = False
        baby.set = True
        clear()
        baby.animate(oled)
        poop_event.start(randint(POOP_MIN * 1000, POOP_MAX * 1000))
    if tb.selected_item == "lightbulb":
        # Sleeping
        if not gamestate.states["sleeping"]:
            gamestate.states["sleeping"] = True
            baby.set = False
            babyzzz.set = True
#             babyzzz.load()
            _play(_anim_sleep)
            clear()
            sleep_time.start(SLEEP_DURATION * 1000) # sleep for 1 second

            # need to add an event that increases energy level after sleeping for 1 minute
        else:
            gamestate.states["sleeping"] = False
            babyzzz.set = False
            baby.set = True
            _play(_anim_wake)
            clear()
        print("lightbulb")
    if tb.selected_item == "firstaid":
        _play(_anim_firstaid)
        gamestate.states["health"] = clamp(gamestate.states["health"] + 1)
        clear()
    if tb.selected_item == "heart":
        _play(_anim_heart)
        clear()
        gamestate.states["happiness"] = clamp(gamestate.states["happiness"] + 10)

    if tb.selected_item == "call":
        _play(_anim_call)
        clear()
        gamestate.states["happiness"] = clamp(gamestate.states["happiness"] + 5)

def unhealthy_environment():
    gamestate.states["health"] -= 1
    gamestate.states["happiness"] -= 1
    print("Unhealthy Environment")
    if gamestate.states["health"] <= 0:
        gamestate.states["health"] = 0
        death.set = True
    if gamestate.states["happiness"] < 0:
        gamestate.states["happiness"] = 0
    gamestate.states["unwell"] = False 

_tick = 0

def update_gamestate():
    global _tick
    _tick += 1
    if _tick % 20 == 0:  # ~once/sec instead of every 50ms - the constant
        print(gamestate)  # spam was flooding the serial line and made every
                           # USB reconnect (mpremote, flashing, etc.) flaky
    if gamestate.states["feeding_time"]:
        babyzzz.set = False
        baby.set = False
        eat.set = True
        eat.animate(oled)
        # NOTE: `done` resets itself the moment it's read (see Animate.done),
        # so it must only be checked once per tick - checking it twice (as
        # the original code did) always consumed the flag before this branch
        # could see it, and feeding_time never cleared. That's what caused
        # the "frozen" eating animation.
        if eat.done:
            gamestate.states["feeding_time"] = False
            _play(_anim_yum)
            gamestate.states["health"] = clamp(gamestate.states["health"] + 10)
            gamestate.states["happiness"] = clamp(gamestate.states["happiness"] + 2)
            
            clear()
#             eat.unload()
            eat.set = False
            baby.set = True
        
    if gamestate.states["sleeping"]:
#             babyzzz.load()
        babyzzz.set = True
        babyzzz.animate(oled)
            
    if go_potty.set:
#         baby.set = False
        go_potty.animate(oled)

    if go_potty.done:
        go_potty.set = False
        poopy.set = True
        baby.set = True
        
    if baby.set:
        baby.animate(oled)

    if poopy.set:
        poopy.animate(oled)
        # Check for the poop and if there is poop, decrease the health every 5 seconds
        if not gamestate.states["unwell"]:
            gamestate.states["unwell"] = True    
            decrease_health.start(5000)
        
    if death.set:
        death.animate(oled)
    
    if gamestate.states["health"] >= 1:
        death.set = False
    
    if gamestate.states["health"] == 0:
        death.set = True
    
    if not gamestate.states["tired"]:
        gamestate.states["tired"] = True
        tiredness.start(5000)
    if gamestate.states["sleepiness"] == 0:
        if not go_potty.set:
            baby.set = False
            babyzzz.set = True
            babyzzz.animate(oled)
tb = build_toolbar()

# Setup buttons
button_a = Button(14)  # D5 - cycle toolbar
button_b = Button(12)  # D6 - select/activate
button_x = Button(13)  # D7 - cancel

# Set toolbar index
index = 0

# Set the toolbar
tb.select(index, oled)

# Set up Events. Note: firstaid/toilet used to get reassigned here from
# Icon to Event (for the old text popups) - now that feedback is procedural
# animation instead, they stay as the Icons the toolbar actually needs.
poop_event = Event(name="poop time", sprite=toilet, callback=poop_check)
poop_event.start(randint(POOP_MIN * 1000, POOP_MAX * 1000))
sleep_time = Event(name="sleep time", sprite=lightbulb, value=1, callback=wakeup)
decrease_health = Event(name="decrease health", callback=unhealthy_environment)
tiredness = Event(name="tiredness", callback=tired)

baby.loop(no=-1)
poopy.bounce()
death.loop(no=-1)
death.speed='very slow'
babyzzz.speed = 'very slow'
# go_potty.loop(no=1)
# go_potty.set = True
poopy.set = False
# go_potty.load() # duplicate if go_potty.set is True

# death.set = True
baby.set = True

# Main Game Loop
while True:
    wdt.feed()  # hardware watchdog: skipping this for 5s force-reboots the board

    try:
        key = ' '
#     baby.animate(oled)

        if not gamestate.states["cancel"]:
            tb.unselect(index, oled)

        if button_a.is_pressed:
            index += 1
            if index == 7:
                index = 0
            gamestate.states["cancel"] = False

        if button_x.is_pressed:
            gamestate.states["cancel"] = True
            index = -1

        if not gamestate.states["cancel"]:
            tb.select(index, oled)

        if button_b.is_pressed:
            do_toolbar_stuff()

        tb.show(oled)
        update_gamestate()
        draw_stats()
        oled.show()
    except Exception as e:
        # A bug in one frame shouldn't kill the whole pet - log it and
        # keep looping. The watchdog above is the last-resort backstop
        # for hangs this can't catch (e.g. a blocked I2C call).
        print("frame error:")
        sys.print_exception(e)

    sleep(0.05)
    