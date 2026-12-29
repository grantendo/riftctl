"""riftctl: steers a RiftWii test build's menu, and the game it starts, from the PC. See README.md."""
import argparse
import os
import shlex
import struct
import sys
import time

import game
from link import BUSY, IDLE, MESSAGE, CommandError, DolphinLink, LinkEnd, LinkError, Menu

BUTTONS = ["A", "B", "PLUS", "MINUS", "1", "2", "HOME", "UP", "DOWN", "LEFT", "RIGHT"]
FRAMES_A_SECOND = 60
BACK_SECONDS = 120  # for RiftWii to start again after a game's crash, or for a game to start
BUSY_SECONDS = 600  # for the menu to end what it is doing: the mods of a game, a big drive
CANCEL_SECONDS = 60  # the same on the way back to Home, before it is asked to stop
HANG_SECONDS = 10   # without a new picture at the end of a test
FAILURES = ("launch-failed", "crashed", "out-of-memory", "channel-installer")  # why RiftWii started again, unasked


class WiiGone(LinkEnd):
    """Neither the game nor RiftWii answers."""


class StillBusy(CommandError):
    """RiftWii answers, but goes on with something; `now` is what its hello says."""

    def __init__(self, text, now):
        super().__init__(text)
        self.now = now


class GameGone(CommandError):
    """The game ended by itself and RiftWii's menu is back; `record` is its crash's, if it was one."""

    def __init__(self, text, record=None):
        super().__init__(text)
        self.record = record


def save_shot(menu, path):
    png = menu.shot()
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    with open(path, "wb") as file:
        file.write(png)
    width, height = struct.unpack(">II", png[16:24])
    return f"{path} ({width}x{height})"


def button(name):
    name = name.upper()
    name = {"+": "PLUS", "-": "MINUS"}.get(name, name)
    if name not in BUTTONS:
        raise argparse.ArgumentTypeError(f"no such button: {name} (there are {' '.join(BUTTONS)})")
    return name


def frames(text):
    count = int(text)
    if not 0 <= count <= 36000:
        raise argparse.ArgumentTypeError("frames go from 0 to 36000 (ten minutes)")
    return count


def pad_button(name):
    name = name.upper()
    if name not in game.BUTTONS:
        raise argparse.ArgumentTypeError(f"no such button: {name} (there are {' '.join(game.BUTTONS)})")
    return name


def tilt(text):
    value = int(text)
    if not -128 <= value <= 127:
        raise argparse.ArgumentTypeError("a stick goes from -128 to 127 (left and down are negative)")
    return value


def number(text):
    return int(text, 0)


def commands():
    parser = argparse.ArgumentParser(prog="riftctl", description="Steers a RiftWii test build's menu, and the game it starts, from the PC.")
    parser.add_argument("--port", type=int, help="Dolphin's USB Gecko port, when more than one is running")
    parser.add_argument("--wait", type=float, default=5.0, metavar="S",
                        help="seconds to wait for Dolphin, and for the menu or the game to answer (default 5)")
    parser.add_argument("--log", action="store_true", help="show RiftWii's log lines too (on stderr)")
    add_actions(parser)
    return parser


def add_actions(parser):
    sub = parser.add_subparsers(dest="action", required=True, metavar="<command>")
    sub.add_parser("status", help="which RiftWii is running and the screen it shows")
    one = sub.add_parser("open", help="open a game's page from Home")
    one.add_argument("game", help="the game's ID, such as RMCE01")
    one.add_argument("shot", nargs="?", help="save a picture of the page here (.png)")
    one = sub.add_parser("shot", help="save a picture of the screen")
    one.add_argument("file", help="where to save it (.png)")
    one = sub.add_parser("press", help="press buttons, one after the other")
    one.add_argument("buttons", nargs="+", type=button, metavar="button", help=" ".join(BUTTONS))
    one = sub.add_parser("hold", help="press a button and keep it held until release")
    one.add_argument("button", type=button)
    sub.add_parser("release", help="let go of the held buttons")
    one = sub.add_parser("point", help="aim the pointer (0 0 is the top left, 640 480 the bottom right)")
    one.add_argument("x", type=float)
    one.add_argument("y", type=float)
    sub.add_parser("nopoint", help="take the pointer away")
    one = sub.add_parser("click", help="aim the pointer and press A")
    one.add_argument("x", type=float)
    one.add_argument("y", type=float)
    one = sub.add_parser("wait", help="let the menu run for some frames (60 a second)")
    one.add_argument("frames", type=frames)
    one = sub.add_parser("send", help="send a script line as it is (RiftWii's guiscript.hpp lists them)")
    one.add_argument("words", nargs="+")
    one = sub.add_parser("crash", help="show what RiftWii saved of the crash that ended the last game")
    one.add_argument("file", nargs="?", help="save it here instead (.txt)")
    one = sub.add_parser("game", help="steer the running game instead of the menu (game -h lists how)")
    add_game_actions(one)
    one = sub.add_parser("run", help="run a file of these commands, one per line, on one connection")
    one.add_argument("file", help="the file, or - for what is typed or piped in")
    one = sub.add_parser("test", help="run several such files, each from Home, and go on after a crash")
    one.add_argument("files", nargs="+", metavar="file")


def add_game_actions(parser):
    sub = parser.add_subparsers(dest="game_action", required=True, metavar="<command>")
    sub.add_parser("status", help="which game answers, running or paused, and the buttons held")
    one = sub.add_parser("shot", help="save a picture of the game")
    one.add_argument("file", help="where to save it (.png)")
    one = sub.add_parser("press", help="press buttons, one after the other; A+B is both at once")
    one.add_argument("buttons", nargs="+", type=lambda text: [pad_button(name) for name in text.split("+")],
                     metavar="button", help=" ".join(game.BUTTONS))
    one.add_argument("--frames", type=frames, default=6, help="how long each is held, and let go after (default 6)")
    one = sub.add_parser("hold", help="press buttons and keep them held until release")
    one.add_argument("buttons", nargs="+", type=pad_button, metavar="button")
    for name in ("stick", "cstick"):
        one = sub.add_parser(name, help=f"tilt the {'control stick' if name == 'stick' else 'C stick'} and leave it there")
        one.add_argument("x", type=tilt)
        one.add_argument("y", type=tilt)
    sub.add_parser("release", help="let go of the buttons and both sticks")
    one = sub.add_parser("wait", help="let the game run for some frames")
    one.add_argument("frames", type=frames)
    sub.add_parser("pause", help="hold the game still")
    sub.add_parser("resume", help="let it go on")
    one = sub.add_parser("restart", help="end the game, hung or not, and wait for RiftWii's menu")
    one.add_argument("file", nargs="?", help="save where the game stood here (.txt)")
    one = sub.add_parser("step", help="let a paused game run for some frames (1 if left out)")
    one.add_argument("frames", type=frames, nargs="?", default=1)
    one = sub.add_parser("read", help="show or save some of the game's memory")
    one.add_argument("address", type=number, help="such as 0x80000000")
    one.add_argument("size", type=number, help="in bytes")
    one.add_argument("file", nargs="?", help="save it here instead of showing it")
    one = sub.add_parser("write", help="write one 32-bit word of the game's memory")
    one.add_argument("address", type=number)
    one.add_argument("value", type=number)


def run_game(playing, args):
    """Runs one command in the game; what to print."""
    action = args.game_action
    if action == "status":
        disc = playing.read(0x80000000, 6).decode("ascii", "replace")
        state = {game.RUNNING: "running", game.PAUSED: "paused"}.get(playing.state(), "at a breakpoint")
        try:
            held = f"holding {playing.held()}"
        except CommandError:
            held = "with no controller for riftctl"
        seconds, where = playing.still()
        hangs = f", no new picture for {seconds} s (at {where:08x})" if seconds else ""
        return f"{disc}, {state}{hangs}, {held}"
    if action == "shot":
        picture = game.to_png(*playing.picture())
        os.makedirs(os.path.dirname(os.path.abspath(args.file)), exist_ok=True)
        with open(args.file, "wb") as file:
            file.write(picture)
        return "saved %s (%dx%d)" % (args.file, *struct.unpack_from(">2I", picture, 16))
    if action == "press":
        for names in args.buttons:
            playing.press(names, args.frames)
        return "pressed " + " ".join("+".join(names) for names in args.buttons)
    if action == "hold":
        playing.hold(args.buttons)
        return "holding " + " ".join(args.buttons)
    if action in ("stick", "cstick"):
        playing.stick(action, args.x, args.y)
        return f"{action} at {args.x} {args.y}"
    if action == "release":
        playing.release()
        return "released"
    if action == "wait":
        playing.wait(args.frames)
        return f"waited {args.frames} frames"
    if action == "pause":
        playing.pause()
        return "paused"
    if action == "resume":
        playing.resume()
        return "running"
    if action == "step":
        if playing.state() == game.RUNNING:
            raise CommandError("the game is running: pause it first, or use wait")
        playing.step(args.frames)
        return f"stepped {args.frames} frames"
    if action == "read":
        game.check_range(args.address, args.size)
        data = playing.read(args.address, args.size)
        if args.file:
            with open(args.file, "wb") as file:
                file.write(data)
            return f"saved {args.file} ({len(data)} bytes)"
        return "\n".join(f"{args.address + at:08x}  {data[at:at + 16].hex(' ', 4)}" for at in range(0, len(data), 16))
    if action == "write":
        game.check_range(args.address, 4)
        if args.address % 4 or not 0 <= args.value <= 0xFFFFFFFF:
            raise CommandError("a word is 32 bits, at an address that divides by 4")
        playing.write_word(args.address, args.value)
        return f"wrote {args.value:08x} at {args.address:08x}"
    raise AssertionError(action)


class Wii:
    """The two ends a command can go to, the menu and the game, each found
    when first asked for. What the Wii is doing is decided in settle() alone.

    With `patient` (a file of commands, whose lines follow each other at once)
    a game that is still starting is waited for."""

    def __init__(self, link, wait, on_log, patient=False):
        self.link, self.wait_s, self.on_log, self.patient = link, wait, on_log, patient
        self.menu = self.playing = None
        self.start = None  # which start of RiftWii is known, and what became of it told

    def settle(self, games=True, busy_s=None):
        """Waits until the Wii no longer goes on by itself: a game runs
        (self.playing is set, None comes back) or RiftWii's menu waits for the
        player (self.menu is set, what its hello says comes back)."""
        ask_game = games and bool(self.playing)  # the one that spoke last goes first: silence takes 2 s
        self.menu = self.playing = None
        menu = Menu(self.link, self.on_log)
        silent_s, busy_s = max(self.wait_s, BACK_SECONDS), busy_s or BUSY_SECONDS
        began = heard = time.monotonic()
        while True:
            if ask_game:
                try:
                    self.playing = game.Game(self.link, 0)
                    return None
                except LinkEnd:
                    raise
                except LinkError:
                    pass
            try:
                now = menu.hello(1.0)
            except LinkEnd:
                raise
            except LinkError:
                ask_game = games
                if time.monotonic() - heard >= silent_s:
                    raise WiiGone(f"neither a game nor RiftWii's menu answered in {silent_s:.0f} s: "
                                  "the Wii may need its power button") from None
                continue
            heard, ask_game = time.monotonic(), False
            if now["state"] != BUSY:
                self.menu = menu
                return now
            if heard - began >= busy_s:
                self.menu = menu
                raise StillBusy(f"RiftWii is still busy after {busy_s:.0f} s, on its {now['screen']} screen", now)
            time.sleep(0.2)

    def told(self, now, after_game=False):
        """Compares with the start of RiftWii known so far. False when it is
        the same one, True when it started again as it was asked to (a theme,
        a setting); raises what went wrong when a game or RiftWii ended."""
        before, self.start = self.start, now["start"]
        if not after_game and before in (None, self.start):
            return False
        if now["why"] in FAILURES:
            raise GameGone(f"{self.menu.why() or now['why']}; RiftWii is back")
        if now["why"] != "fresh":
            return True
        record = self.menu.crash_log()
        if not record:
            raise GameGone("the game ended, and RiftWii has no record of a crash; RiftWii is back")
        what = next((line[6:] for line in record.splitlines() if line.startswith("What: ")), record.splitlines()[0])
        raise GameGone(f"the game crashed: {what}; RiftWii is back", record)

    def run(self, args):
        in_game = args.action == "game"
        if in_game and not self.playing:
            self.join()
        if not in_game and not self.find_menu():
            if args.action == "wait":
                return "a game started"
            raise CommandError("a game started before this line: start the line with \"game\"")
        try:
            if in_game and args.game_action == "restart":
                started = time.monotonic()
                record = self.restart()
                said = f"RiftWii is back after {time.monotonic() - started:.0f} s"
                return said + (f", saved {save_text(args.file, record)}" if args.file and record else "")
            return run_game(self.playing, args) if in_game else run(self.menu, args)
        except LinkEnd:
            raise
        except LinkError as error:
            if not self.lost(error):
                raise
            # The game or RiftWii started before the press that asked for it, or a wait after it, was answered.
            what = "a game started" if self.playing else "RiftWii started again, as it was asked to"
            if args.action not in ("press", "click", "wait") or getattr(args, "left", None):
                raise CommandError(f"{what}, before this line was done") from error
            return what if self.playing else f"{what} ({self.menu.hello()['why']})"

    def join(self):
        """Finds the running game."""
        if not self.patient:
            self.menu = None
            self.playing = game.Game(self.link, self.wait_s)
            return
        now = self.settle()
        if now:
            self.told(now)
            raise CommandError(f"no game is running: RiftWii is on its {now['screen']} screen" +
                               ("" if now["state"] == IDLE else ", with a message open"))

    def find_menu(self):
        """Finds the menu, unless it was the last one spoken to. In a file of
        commands it is asked each time whether it is still the same start: a
        new one may answer once a launch has failed. False when it has just
        started a game."""
        known, self.playing, now = self.menu, None, None
        if known and not self.patient:
            return True
        if not self.patient:
            menu = Menu(self.link, self.on_log)
            self.start = menu.hello(self.wait_s)["start"]
            self.menu = menu
            return True
        if known:
            try:
                now = known.hello(0)
            except LinkEnd:
                raise
            except LinkError:  # silent: something is starting
                pass
        now = now or self.settle()
        if now:
            self.told(now)
        elif not known:
            raise CommandError("a game is running: start the line with \"game\", or end it with \"game restart\"")
        return bool(now)

    def lost(self, error):
        """An answer did not come, or came damaged. Raises what became of the
        game or the menu; True when the menu only started a game, or RiftWii
        again as it was asked to; False when nothing has changed."""
        was_playing = bool(self.playing)
        now = self.settle()
        if self.playing:
            if not was_playing:
                return True
            raise CommandError(f"{error}; the game answers again, and goes on") from error
        return self.told(now, was_playing)

    def restart(self):
        """Ends the game; the record of where it stood."""
        self.playing.crash()
        self.start = self.settle(games=False)["start"]
        return self.menu.crash_log()

    def finish(self):
        """The end of a test: a game it started must be there, and not stand still."""
        if not self.playing:
            now = self.settle()
            if now:
                self.told(now)
                return
        try:
            seconds, where = self.playing.still()
            if seconds < HANG_SECONDS:
                return
            record = self.restart()
        except LinkEnd:
            raise
        except LinkError as error:
            self.lost(error)
        else:
            raise GameGone(f"the game hangs: no new picture for {seconds} s, at {where:08x}; RiftWii is back", record)

    def home(self):
        """RiftWii's Home, with nothing open or held, from wherever the last test stopped."""
        let_go = False
        for _ in range(20):
            try:
                now = self.settle(busy_s=CANCEL_SECONDS)
            except StillBusy as error:  # B is Cancel where one can be had
                now = error.now
            if not now:  # it was running, or the last press started it only now
                let_go = False
                try:
                    self.restart()
                except LinkEnd:
                    raise
                except LinkError:  # it ended by itself just now: the next look tells
                    pass
                continue
            self.start = now["start"]
            if let_go and now["state"] == IDLE and now["screen"] == "home":
                return
            try:
                if let_go:
                    self.menu.command("press PLUS" if now["state"] == MESSAGE else "press B")
                else:
                    self.menu.command("release")
                    self.menu.command("nopoint")
                    let_go = True
            except LinkEnd:
                raise
            except LinkError:  # a game starts, or RiftWii starts again: the next look tells
                pass
        raise CommandError("RiftWii does not go back to Home" +
                           (f": it stays on its {now['screen']} screen, {now['state']}" if now else ""))


def save_text(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        file.write(text)
    return path


def run(menu, args):
    """Runs one command in the menu; what to print."""
    if args.action == "status":
        now = menu.hello()
        doing = {BUSY: ", busy", IDLE: ""}.get(now["state"], f", with a {now['state']} open")
        return f"RiftWii {now['version']}, on the {now['screen']} screen{doing}, {now['width']}x{now['height']}"
    if args.action == "open":
        menu.open_game(args.game)
        said = f"opened {args.game}"
        return said + ", saved " + save_shot(menu, args.shot) if args.shot else said
    if args.action == "shot":
        return "saved " + save_shot(menu, args.file)
    if args.action == "crash":
        record = menu.crash_log()
        if not record:
            return "RiftWii found no game's crash when it started"
        return f"saved {save_text(args.file, record)}" if args.file else record.rstrip()
    if args.action == "press":
        args.left = list(args.buttons)  # Wii.run asks what was not pressed any more
        while args.left:
            menu.command(f"press {args.left.pop(0)}")
            menu.command("wait 10")  # let go and seen, before the next one
        return "pressed " + " ".join(args.buttons)
    if args.action == "hold":
        menu.command(f"hold {args.button}")
        return f"holding {args.button}"
    if args.action == "release":
        menu.command("release")
        return "released"
    if args.action == "point":
        menu.command(f"point {args.x:g} {args.y:g}")
        return f"pointing at {args.x:g} {args.y:g}"
    if args.action == "nopoint":
        menu.command("nopoint")
        return "pointer away"
    if args.action == "click":
        menu.command(f"point {args.x:g} {args.y:g}")
        menu.command("wait 6")  # what is under the pointer lights up first
        menu.command("press A")
        menu.command("wait 10")
        return f"clicked {args.x:g} {args.y:g}"
    if args.action == "wait":
        menu.command(f"wait {args.frames}", timeout=args.frames / FRAMES_A_SECOND * 4 + 15)
        return f"waited {args.frames} frames"
    if args.action == "send":
        said, _ = menu.command(" ".join(args.words), timeout=90)
        return said or "ok"
    raise AssertionError(args.action)


def run_file(wii, name):
    parser = argparse.ArgumentParser(prog="", add_help=False)
    add_actions(parser)
    source = sys.stdin if name == "-" else open(name, encoding="utf-8")
    try:
        for number, line in enumerate(source, 1):
            try:
                words = shlex.split(line.replace("\\", "/"), comments=True)
                if not words:
                    continue
                args = parser.parse_args(words)
                if args.action in ("run", "test"):
                    raise CommandError("a file can't run another file")
                print(wii.run(args), flush=True)
            except SystemExit:
                raise CommandError(f"line {number} is not a riftctl command: {line.strip()}") from None
            except (CommandError, LinkError) as error:
                error.args = (f"line {number}: {error}",)
                raise
            except (OSError, ValueError) as error:  # a file that can't be written, an open quote
                raise CommandError(f"line {number}: {error}") from error
    except UnicodeDecodeError as error:
        raise CommandError(f"not a text file: {error}") from error
    finally:
        if source is not sys.stdin:
            source.close()


def run_tests(wii, names):
    """Each file from Home, whatever became of the one before. Whether all of them worked."""
    for name in names:  # a wrong name now, not after an hour
        with open(name, encoding="utf-8"):
            pass
    results, all_worked = [], True
    for name in names:
        print(f"--- {name}", flush=True)
        started = time.monotonic()
        said = "worked"
        try:
            wii.home()
            run_file(wii, name)
            wii.finish()
        except LinkEnd as error:  # no way to go on
            results.append(f"{name} failed: {error}")
            results += [f"{other} not run" for other in names[len(results):]]
            print("\n".join(["", *results]), flush=True)
            raise
        except (CommandError, LinkError) as error:
            said, all_worked = f"failed: {error}", False
            if getattr(error, "record", None):
                try:
                    said += f" ({save_text(os.path.splitext(name)[0] + '.crash.log', error.record)})"
                except OSError as problem:
                    said += f" (its record could not be saved: {problem})"
        results.append(f"{name} {said}, {time.monotonic() - started:.0f} s")
    print("\n".join(["", *results]), flush=True)
    return all_worked


def main(argv=None):
    args = commands().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # RiftWii's words may have letters that Windows' code page lacks
        sys.stdout.reconfigure(errors="backslashreplace")
    show = (lambda line: print(line, file=sys.stderr, flush=True)) if args.log else None
    link = None
    try:
        link = DolphinLink(args.port, args.wait)
        wii = Wii(link, args.wait, show, patient=args.action in ("run", "test"))
        if args.action == "run":
            run_file(wii, args.file)
        elif args.action == "test":
            return 0 if run_tests(wii, args.files) else 1
        else:
            print(wii.run(args))
        return 0
    except CommandError as error:
        print(f"riftctl: {error}", file=sys.stderr)
        return 1
    except (LinkError, OSError) as error:
        print(f"riftctl: {error}", file=sys.stderr)
        return 2
    finally:
        if link:
            link.close()


if __name__ == "__main__":
    sys.exit(main())
