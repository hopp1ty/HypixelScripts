# Minescript scripts

Python scripts for Minecraft, run in-game through the [Minescript](https://minescript.net/) mod. Most of them automate farming on Hypixel SkyBlock. A few are general tools: a script launcher, a chat logger, a route recorder and an entity/block inspector.

Script status was last checked on 2026-12-27 against Minecraft 26.2 and Minescript 5.0b11.

## ⚠️ Read this first: these scripts can get you banned

**Hypixel does not allow macros, bots or scripts that play for you.** Every farming, fishing, chest and fusion script here does that. Running one on Hypixel, even once and even while you watch, puts your account at risk of a temporary or permanent ban, and you could lose your SkyBlock progress.

- **No setting makes them safe.** The random delays and curved camera movement do not make a script allowed or undetectable.
- **Leaving one unattended is worse.** Scripts keep pressing keys if you are moved, messaged or stuck. The built-in stop checks do not catch everything.
- **Other servers have their own rules.** Check them before running anything.
- **Use a singleplayer world, or a server where you have permission.** That is the only use that doesn't risk your account.

You run these at your own risk.

## Requirements

| What | Version in use | Notes |
|---|---|---|
| Minecraft Java Edition | 26.2 | This Minescript build only accepts 26.2 |
| [Fabric Loader](https://fabricmc.net/use/installer/) | 0.19.3 | 0.19.3 or newer |
| [Fabric API](https://modrinth.com/mod/fabric-api) | 0.158.0+26.2 | Needed by Minescript and `scriptHome` |
| [Minescript](https://modrinth.com/mod/minescript) | 5.0b11 (Fabric, 26.2) | Goes in `.minecraft\mods` |
| [Java](https://www.java.com/en/download/manual.jsp) | 25 or newer | The official launcher normally supplies this |
| Python | 3.13 | Needed by every `.py` script |

No `pip` packages are needed. `scriptHomeWindow.py` uses `tkinter`, which comes with the standard Windows Python installer.

Skyblocker, SkyHanni and the other installed mods are not required.

## Setup

1. Install Fabric Loader for Minecraft 26.2.
3. Put the Fabric API and Minescript `.jar` files in `%APPDATA%\.minecraft\mods`.
4. Install Python 3.13.
5. Put this folder's contents in `%APPDATA%\.minecraft\minescript`. Keep the scripts together, because several import each other.
6. Edit `config.txt` so it points to your Python:

   ```text
   python="C:\Path\To\Python313\python.exe"
   ```

7. Edit `LOG_DIR` near the top of `chatlog.py`. It is a fixed path that includes the original Windows username, so it must be changed on another PC.
8. Start the Fabric 26.2 profile and join a world.

`system\` belongs to Minescript. Don't edit or delete it.

## User guide

### Your first run

Try this in a singleplayer world:

1. Open chat and type `\grabEntityID`. It should list nearby entities and blocks. If it does, Minescript and Python are working.
2. Type `\scriptHome` to open the launcher menu.
3. Choose a script and press **Start**, then close the menu.
4. Press **F6** to begin and **F7** to stop.

Starting a script only loads it. Most do nothing until you press F6.

### Commands and keys

| Input | What it does |
|---|---|
| `\scriptName` | Load a script. Leave off the `.py` |
| `\jobs` | List running scripts and their job IDs |
| `\killjob <id>` | End a script completely |
| **F6** / **F7** | Start / stop (farming, fishing, chest and fusion scripts) |
| **F8** / **F9** | Start or stop recording / mark a stop (`waypointTracker` only) |

**F7 pauses the action but leaves the script loaded.** Before loading another script, end the first one with `\killjob <id>` or through `scriptHome`. Otherwise F6 starts both.

If a key stays held down after you kill a script, tap that key once. **Stop** in `scriptHome` releases held keys for you.

### Using scriptHome

- **Stop others: ON** ends running scripts before starting the new one. Leave this on.
- **Stop** and **Restart** act on the selected script. **Stop all** ends everything.
- **Entity target** chooses which mob to farm. It edits `GHOST_TYPE` in **both** `ghostFarm.py` and `zealotFarm.py`, so set it again when you switch between them, then restart the script.

### Recording a route for zealotFarm

1. Run `\waypointTracker` and stand at the start of your route.
2. Press **F8** and walk the loop at a normal pace.
3. Press **F9** at each spot where the script should stop and clear mobs.
4. Finish near where you started and press **F8** again.

The route is saved in `routes\`, and `routes\latest.json` is replaced by the newest recording. `zealotFarm` uses `latest` by default. Change `ROUTE_FILE` to use another one. If the file is missing, it uses its built-in waypoints.

### Changing settings

Open a script in a text editor, change the values in capitals near the top, save, and restart it. The older crop scripts have their coordinates and angles written directly into the code.

## Script status

**Working** means game logs or saved output show it running on 26.2. It doesn't mean bug-free, and nothing was re-run in-game for this check. **Untested** means no such record was found. **Broken** means it can't run as it is.

### Working

| Script | What it does | Before you use it |
|---|---|---|
| `scriptHome.pyj` | In-game launcher menu | Needs Fabric API |
| `ghostFarm.py` | Finds, walks to and attacks ghosts (creepers) | Tied to one area: ignores mobs below x = 120 and returns to (142, 65). Change `MIN_X` and `IDLE_LOOK` for anywhere else |
| `zealotFarm.py` | Farms zealots along a route in the Dragon's Nest | **Currently set to target creepers.** Choose Zealot in `scriptHome` > Entity target first |
| `waypointTracker.py` | Records routes for `zealotFarm` | Overwrites `routes\latest.json` |
| `chestFarm.py` | Walks to nearby chests and opens them | Only opens chests it can reach without jumping |
| `chestFarm_miner.py` | Older version that mines a straight tunnel and opens chests | Its few logged runs were short. It breaks blocks, so test it in a spare world |
| `fish.py` | Reels in and recasts when `!!!` appears | Rod must be in hotbar slot 4. Stops if a Puddle Jumper appears |
| `ShardFarm.py` | Right-clicks when `REEL` appears nearby | Hold the right item first |
| `melonFarming.py` | Farms melons, then runs `/warp garden` | Angles and end point fit one specific Garden layout |
| `netherwartFarm.py` | Farms nether wart, then runs `/warp garden` | Angles and end point fit one specific Garden layout |
| `chatlog.py` | Saves chat to `chatLogs\` | Set `LOG_DIR` first. Logs can include private messages |

### Working with a known bug

| Script | Problem |
|---|---|
| `grabEntityID.py` | The chat list works, but saving to `grabbedIDs.txt` crashes when a nearby name contains certain symbols, such as SkyBlock mob nametags. The file is then left incomplete |

### Untested

| Script | Notes |
|---|---|
| `scriptHomeWindow.py` | Older desktop-window launcher. Use `scriptHome` instead |

### Broken or outdated

| Script | Why |
|---|---|
| `minescript_plus.py` | Version 0.14.0-alpha, written for Minecraft 1.21.8. It crashes on 26.2 because game classes it uses were renamed or removed, including `ClickType` |
| `fusion.py` | Needs `minescript_plus`, so it crashes on load |
| `mushroomFarming.py` | Written for a different API. It imports `system`, which Minescript 5.0b11 doesn't have |
| `nftest.py` | Unfinished nether wart test with syntax errors in `bug_spray()`. Use `netherwartFarm.py` |

`fusion.py` needs a 26.2-compatible `minescript_plus`, or that import replaced.

### Not meant to be run

| File | Purpose |
|---|---|
| `scripthome_link.py` | Lets `scriptHome` ask a script to exit cleanly |
| `lib_nbt.py` | NBT text parser used by `minescript_plus` |
| `hypixelFish.py` | Lists of sea creature names. No other script uses it |

`scriptHome` still lists `hypixelFish` and the broken scripts, so appearing in the menu doesn't mean a script works.

## Which files each script needs

Every `.py` script also needs `config.txt` and the `system\` folder.

| Script | Must have | Optional |
|---|---|---|
| `ghostFarm.py` | `scripthome_link.py` | `chatlog.py` |
| `zealotFarm.py` | `scripthome_link.py` | `chatlog.py`, `routes\latest.json` |
| `chestFarm.py` | `ghostFarm.py` | `chatlog.py` |
| `chestFarm_miner.py` | `ghostFarm.py` | `chatlog.py` |
| `waypointTracker.py` | `scripthome_link.py` | |
| `scriptHome.pyj` | `system\`, Fabric API | `ghostFarm.py` and `zealotFarm.py` for Entity target |
| `scriptHomeWindow.py` | `scripthome_link.py`, `tkinter` | |
| `fusion.py` | `minescript_plus.py`, `lib_nbt.py` | `chatlog.py` |
| `minescript_plus.py` | `lib_nbt.py` | |
| All others | Nothing else | |

Editing `ghostFarm.py` can also affect both chest scripts, because they reuse its movement and camera code.

### Files created by the scripts

| Path | Created by |
|---|---|
| `chatLogs\` | `chatlog.py`, including when a farm script starts it |
| `routes\` | `waypointTracker.py` |
| `grabbedIDs.txt` | `grabEntityID.py` |
| `.scripthome\` | `scriptHome` settings and stop signals |

`chatLogs\` is never cleaned up automatically. Delete old logs when you no longer want them, and don't share them without checking for private messages.

## Troubleshooting

| Problem | Try this |
|---|---|
| No `.py` script runs | Check the Python path in `config.txt` |
| `ClassNotFoundException: ...ClickType` | The script uses `minescript_plus.py`, which doesn't work on 26.2 |
| F6 does nothing | Close chat, then check with `\jobs` that the script is loaded |
| F6 starts two scripts | End the extra one with `\killjob <id>` |
| `zealotFarm` ignores zealots | Set Entity target to Zealot and restart it |
| `ghostFarm` ignores mobs or walks away | Check `MIN_X` and `IDLE_LOOK` |
| "Yaw or pitch changed! Stopping script." | You moved the mouse. The crop scripts stop when that happens |
| Farming runs but no chat log appears | Check `LOG_DIR` in `chatlog.py` |
| Everything broke after an update | Minescript must match your Minecraft version exactly |
