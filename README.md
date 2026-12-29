# riftctl

Steers [RiftWii](https://github.com/KakarottoCake/Riftwii) from a PC: its menu first, then the Wii game it starts. It presses buttons, aims the pointer, reads memory, brings back pictures of both, and runs whole test files that go on after a crash or a hang.

> **Work in progress, and a concept so far.** It works in the Dolphin emulator only. It has never been tried with a real USB Gecko or on a real Wii, and it can't connect to a real USB Gecko yet. Commands and the way the two sides talk still change without notice.

It needs a test build of RiftWii from [a branch of my fork](https://github.com/grantendo/Riftwii/tree/riftctl-live-script). The released RiftWii doesn't listen to it. riftctl isn't part of RiftWii, and RiftWii's maintainers don't support it: please report problems here, not there.

## What you need

- Python 3.11 or newer on the PC, nothing else to install. It was tried with Python 3.12 on Windows.
- [Dolphin](https://dolphin-emu.org). 2609a works.
- RiftWii's test build, and your own copy of a Wii game.

## Set it up in Dolphin

1. Build the branch as its [docs/DEVELOPING.md](https://github.com/grantendo/Riftwii/blob/riftctl-live-script/docs/DEVELOPING.md) says, with `make -f Makefile.wii TEST=1`.
2. Put it on Dolphin's SD card: `riftwii.dol` as `sd:/apps/riftwii/boot.dol`, `wii/font/menu.ttf` as `sd:/apps/riftwii/font.ttf`, and the `.rwp` files from `build-plugins/plugins` into `sd:/apps/riftwii/plugins`.
3. Make the file `sd:/riftwii/guiscript.txt` with the one word `live` in it. Without it nothing listens to the PC.
4. Have these lines in `sd:/riftwii/settings.txt`, in place of any others with the same names: `wiird_debugger = on`, `gc_adapter = demo` and `view = all`. The first two are for playing games, the last one has Home show games without mods too.
5. In Dolphin, set Slot B to **USB Gecko** (Config > GameCube) and turn off **Store XFB Copies to Texture Only** (Graphics > Hacks), or the pictures show old memory.
6. Choose the game as Dolphin's default disc and start RiftWii, best from its channel installed on Dolphin's Wii: after a game's crash RiftWii comes back through that channel.

Then, in Git Bash or on Linux or macOS (in PowerShell it is `.\riftctl.cmd`, with the same words after it):

```bash
./riftctl.sh --wait 90 status            # which RiftWii answers, and its screen
./riftctl.sh open disc page.png          # opens the disc's page and saves a picture
./riftctl.sh press +                     # starts the game
./riftctl.sh --wait 60 game status       # answers once the game runs
./riftctl.sh game press A
./riftctl.sh game shot game.png
```

In Dolphin, start games from the disc: one from the SD card stops at "Opening the game image", because Dolphin lacks the IOS that takes. To play as a Wii Remote and not as a GameCube controller, choose it under the game's **Controllers act as** in RiftWii. A game that has no use for GameCube controllers, such as Wii Play, needs that before riftctl can press anything in it.

## Commands

| Command                        | What it does                                                                                                                         |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------ |
| `status`                       | which RiftWii is running and the screen it shows                                                                                     |
| `open <game ID> [picture.png]` | from Home, opens a game's page (`open disc`: the disc's); with a file name, saves a picture of it                                    |
| `shot <picture.png>`           | saves a picture of the screen                                                                                                        |
| `press <button> ...`           | presses A, B, PLUS, MINUS, 1, 2, HOME, UP, DOWN, LEFT or RIGHT, one after the other                                                  |
| `hold <button>`, `release`     | keeps a button held; lets go of it                                                                                                   |
| `point <x> <y>`, `nopoint`     | aims the pointer; takes it away. 0 0 to 640 480 is the middle of a widescreen picture: x is the picture's x less 107, so -107 to 747 |
| `click <x> <y>`                | aims and presses A                                                                                                                   |
| `wait <frames>`                | lets the menu run, 60 frames a second                                                                                                |
| `run <file>`                   | runs a file of these commands, one per line (`-` reads what is piped in)                                                             |
| `test <file> ...`              | runs several such files as tests, each from Home, and goes on after a crash or a hang (see below)                                    |
| `crash [file]`                 | shows, or saves, what RiftWii recorded of the crash that ended the last game                                                         |
| `send <line>`                  | sends one of RiftWii's own script lines as it is, such as `glide 500 300 40` or `mem here`                                           |

In a running game, with `game` in front:

| Command                                                               | What it does                                                                                                                                            |
| --------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `game status`                                                         | which game answers, running or paused, and what is held                                                                                                 |
| `game shot <picture.png>`                                             | saves a picture of the game, which stands still meanwhile                                                                                               |
| `game press <button> ...`                                             | presses A, B, X, Y, Z, L, R, START, UP, DOWN, LEFT or RIGHT, one after the other; `A+B` is both at once; `--frames N` holds each longer (6 if left out) |
| `game hold <button> ...`, `game stick <x> <y>`, `game cstick <x> <y>` | stay as they are (sticks from -128 to 127) until `game release`                                                                                         |
| `game wait <frames>`                                                  | lets the game run, counted in its own frames                                                                                                            |
| `game pause`, `game step [frames]`, `game resume`                     | holds it still, lets it run a few frames, lets it go on                                                                                                 |
| `game read <address> <size> [file]`, `game write <address> <value>`   | the game's memory                                                                                                                                       |
| `game restart [file]`                                                 | ends the game, hung or not, and waits for RiftWii's menu; saves where the game stood                                                                    |

`game press L+R+Z+START --frames 130` opens the HOME Menu. A `run` file can mix both kinds of commands.

In a `run` or `test` file a game that is still starting is waited for by itself: as long as RiftWii says it is at work (up to 10 minutes, for a big mod pack or drive), and then up to 2 minutes without any answer. For a single command, `--wait S` says how long.

An answer that comes too late never ends a game: riftctl says so, and the game goes on. Only `game restart`, a hang at the end of a test and the way back to Home for the next test end one.

Before the command: `--wait S` waits up to S seconds for Dolphin and for the menu or the game, `--port N` picks one of two running Dolphins, `--log` shows RiftWii's log lines too.

It ends with 0 when it worked, 1 when it couldn't be done (no such game on Home, for instance) and 2 when the two couldn't talk or the command was mistyped.

Pictures have the TV's shape: 854x480 for a widescreen menu, 640x480 otherwise. One takes 7 to 12 seconds in Dolphin (29 Dec 2026), and the menu stands still meanwhile. `press` and `click` answer after the button was pressed, not when the new screen has settled (a press that comes while a screen is still sliding in waits for it): add a `wait 60` before a picture. `open` waits for the page by itself.

A picture of a game is as the game made it, 640 pixels wide before the TV widens it, and takes about 22 seconds in Dolphin: it is not compressed, and Dolphin passes on about 21,000 to 27,000 bytes a second.

## When a game crashes or hangs

RiftWii saves the crash and starts its own menu again, without anyone at the Wii. In Dolphin that takes about 8 seconds. riftctl notices that the game went silent, waits for the menu (up to 2 minutes) and says what crashed and where.

```bash
./riftctl.sh test start.txt level1.txt level2.txt
```

`test` starts each file from Home, with no message open, no button held and the pointer away, and ends the game that the one before left running. A test fails when a line can't be run, when the game crashes (also while it is still starting), when RiftWii could not start the game (its own words say why), or when the game has shown no new picture for 10 seconds at the test's end. The crash record is saved beside it, `level1.crash.log`, and the next test starts. The last lines say what became of each. A restart of RiftWii that the test asked for, such as the one for a new menu font, is no failure; what came after that press in the same line isn't done, so put it in the next one.

| What happens                                  | What riftctl can do                                                                                         |
| --------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| The game crashes                              | RiftWii comes back by itself, with the record                                                               |
| RiftWii can't start the game, or crashes itself | It starts again after 10 seconds and listens to the PC again; the test fails and the next one starts |
| The game hangs, its interrupts still run      | `game status` says for how long and where, `game shot` and `game read` still work, `game restart` ends it   |
| A lock-up with interrupts off, or IOS is stuck | Nothing: riftctl stops with "may need its power button". That takes a hand, or a relay on the power button |

For the hangs, riftctl puts 196 bytes of its own into each game it talks to ([still.S](still.S)). They call the debugger 60 times a second once there was no new picture for a second. The debugger alone is called only when the game hands over a picture. Where a long cheat list needs that place, riftctl leaves it out, and a hung game then stays silent. A game that starts another of its programs drops them; riftctl puts them back at the next `game wait`, `game status` or end of a test.

A mod can have its own code where the debugger usually goes. RiftWii then puts the debugger elsewhere, and riftctl changes nothing there: `game status`, `shot`, `read`, `pause` and `wait` work, but there is no controller, no hang watch and no `game restart`.

How RiftWii comes back:

- **Its channel**, with `live` in guiscript.txt. RiftWii starts the channel straight from the crashed game. This is the way tried in Dolphin.
- **The whole console**, with `live restart` in guiscript.txt, or when the channel isn't installed or IOS refuses it. Priiloader's autoboot then has to start RiftWii. Dolphin ignores this request, so it has never been seen to work.

Neither has been tried on a real Wii. If the channel's start hangs there after a crash, use `live restart`.

It only works where RiftWii records crashes. "Crash logs" has to be on, and the start's log says "Game crashes: a PC steers, so the Wii then starts the RiftWii channel".

## Which games

The game part works in Wii games where RiftWii starts its WiiRD debugger. That leaves out GameCube games, the Brawl code builds (Project+, REX), Resident Evil 4, 007: Quantum of Solace and Ghostbusters. The PC plays one controller, in the first GameCube port that has none; adapters and USB controllers are left out while `gc_adapter = demo`. A game file of 4 GB or more doesn't fit on the card Dolphin makes from a folder: open that one with `open disc`.

## What it costs in the game

- The controller part takes no more memory than before: it replaces a test mode that pressed A once a second, is 20 to 28 bytes smaller, and keeps its 8 bytes where an unused port's record was (29 Dec 2026).
- The debugger is 1,552 bytes larger than the plain cheat code handler. Both sit in the low corner of MEM1 that games don't use.
- The way back after a crash makes the crash recorder 1,056 bytes larger in MEM1 (4,032 instead of 2,976) and its stack 256 bytes larger in MEM2. Every `TEST=1` build pays that, so a game that is very tight on memory can behave differently from a release build.
- The hang watch is 196 bytes in the same low corner as the debugger.
- Release builds are unchanged: all of it is behind the `TEST=1` switch.

## How they talk

The PC sends `<number> <command>`. RiftWii answers `@riftctl <number> ok [text]` or `@riftctl <number> error <text>` once the command's frames have passed. A picture comes first, a PNG as `@riftctl data <base64>` lines, and its `ok` carries the size and a checksum. RiftWii's log lines may come between answers, never inside one. The format is in RiftWii's `include/riftwii/livelink.hpp`; [link.py](link.py) is this side of it.

What the Wii is doing comes from RiftWii itself. `hello` says one of four things: `busy` (it goes on by itself: a launch, mods being prepared, a box that only waits), `question` (B closes it), `message` (only an OK, which + presses) or `idle`. It also says which start of RiftWii answers and why it started. Only `Wii.settle()` in [riftctl.py](riftctl.py) decides from that, and from who answers at all, whether a game runs or the menu waits; everything else asks it.

A game speaks the WiiRD debugger's own language, one command for each new picture ([game.py](game.py), RiftWii's `vendor-gecko/codehandler.s`). The buttons are 8 bytes the PC writes into RiftWii's controller code, which then treats them like any GameCube controller, "Controllers act as" included. Their address is in the word at 0x80001804.

## Tests

`python test_riftctl.py` runs against a pretend RiftWii and `python test_game.py` against a pretend game. Neither needs Dolphin.

Tried in Dolphin on 29 Dec 2026:

- Wii Play as a pointed Wii Remote: title, pointer, save file made.
- New Super Mario Bros. Wii as a sideways Wii Remote: HOME Menu, file, map, into 1-1.
- Super Smash Bros. Brawl (5.95 GB) opened from the disc.
- `test` runs with Wii Play: crashes and hangs made on purpose, a launch made to fail, a test that ends while its game is still starting, a line with an open quote, a button left held, the HOME Menu left open, a mod pack of 4,000 files, and a new menu font whose restart the test asked for.

To make a crash in Dolphin, write the word `0x7FE00008` over code that runs: Dolphin ignores other broken instructions that would crash a Wii.

Tried only against the pretend Wii: mods that take longer to prepare than about a second, a box that only waits, and an answer that comes too late.

Not tried: a real game that starts another of its programs, a mod with its own code where the debugger goes, a real USB Gecko or console, the Nunchuk and Classic Controller choices, and a game that reads the GameCube controller itself.

## Next

1. A real USB Gecko, on a Wii with GameCube ports. Needs a second way to connect in `link.py`; the RiftWii side should be the same.
2. The network, for the Wii U, which has no slot for a USB Gecko.
3. The game's own debug text, which would need a hook of its own in the game.

## License

GPL v3, like RiftWii: [LICENSE](LICENSE).

**How it was made:** written with AI assistance (Claude), and tried in Dolphin as listed above.
