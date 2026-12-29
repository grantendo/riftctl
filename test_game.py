"""Tests of riftctl's in-game half, with a pretend game on a TCP port: python test_game.py"""
import contextlib
import io
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game
import riftctl
from link import CommandError, DolphinLink, LinkEnd, LinkError
from test_riftctl import PretendRiftWii

riftctl.BACK_SECONDS = 4  # the pretend one is back at once
riftctl.CANCEL_SECONDS = 5
PAD = 0x90001236  # not a multiple of 4, as in RiftWii
SCREEN = 0x80100000


class PretendGame:
    """Takes commands as RiftWii's vendor-gecko/codehandler.s does, one a frame while it runs."""

    def __init__(self, controller=True):
        self.slow_pause = 0  # seconds until the next pause is answered
        self.naps = {}  # address: seconds without an answer, at the next read there
        self.memory, self.frozen, self.frame, self.writes = {}, 0, 0, []
        self.put(0x80000000, b"RHAE01")
        self.put(game.HANDLER, b"RHAE" + (struct.pack(">I", PAD) if controller else b"01\0\0"))
        self.put(game.HANDLER_ENTRY, struct.pack(">I", game.FIRST_WORD))
        self.put(PAD, bytes(8))
        # 640x4 in one piece at SCREEN: grey, then the same in two fields.
        self.put(game.VIDEO, bytes(0x4A))
        self.put(game.VIDEO, struct.pack(">H", 2 << 4))
        self.put(game.VIDEO + 0x1C, struct.pack(">I", 0x10000000 | (SCREEN & 0xFFFFFF) >> 5))
        self.put(game.VIDEO + 0x48, struct.pack(">H", 40 << 8 | 80))
        self.put(SCREEN | 0x40000000, bytes([235, 128, 16, 128]) * (320 * 4))
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def put(self, address, data):
        self.memory.update((address + i, value) for i, value in enumerate(data))

    def get(self, address, size):
        return bytes(self.memory.get(address + i, 0) for i in range(size))

    def serve(self):
        with contextlib.suppress(OSError):
            while True:
                self.peer, _ = self.server.accept()
                with self.peer, contextlib.suppress(ConnectionError):
                    while True:
                        self.command(self.take(1)[0])
                        if not self.frozen:
                            self.frame += 1

    def take(self, count):
        data = b""
        while len(data) < count:
            more = self.peer.recv(count - len(data))
            if not more:
                raise ConnectionError
            data += more
        return data

    def command(self, byte):
        if byte == 3:
            address, value = struct.unpack(">2I", self.take(8))
            self.put(address, struct.pack(">I", value))
            self.writes.append((self.frame, address, value))
        elif byte == 4:
            start, end = struct.unpack(">2I", self.take(8))
            time.sleep(self.naps.pop(start, 0))
            self.peer.sendall(b"\xAA")
            while start < end:
                size = min(0xF800, end - start)
                self.peer.sendall(self.get(start, size))
                while (answer := self.take(1)) not in (b"\xAA", b"\xCC"):
                    pass
                if answer == b"\xCC":
                    return
                start += size
        elif byte == 6:
            time.sleep(self.slow_pause)
            self.slow_pause = 0
            self.frozen = 1
        elif byte == 7:
            self.frozen = 0
        elif byte == 8:
            self.frame += self.frozen
        elif byte == 0x50:
            self.peer.sendall(bytes([self.frozen]))
        elif byte == 0x99:
            self.peer.sendall(b"\x80")


class PretendWii(PretendGame):
    """RiftWii's menu, whose + starts the game. The game crashes at a trap in
    the debugger, and by itself when it holds START; the menu comes back
    `returns` times."""

    def __init__(self, returns=9, works=0.2, loads=0.0, start=b"", fails=""):
        """`works`: seconds the menu is at work before a launch; `loads`: seconds a game takes to answer after
        that; `start`: the crash record when it doesn't get that far; `fails`: why RiftWii can't start it."""
        self.menu, self.launch_at, self.in_game, self.returns = PretendRiftWii(), None, False, returns
        self.works, self.loads, self.record, self.fails = works, loads, start, fails
        self.menu.server.close()
        super().__init__()

    def command(self, byte):
        if self.in_game:
            super().command(byte)
            trapped = self.get(game.HANDLER_ENTRY, 4) != struct.pack(">I", game.FIRST_WORD) and not self.frozen
            if trapped or self.get(PAD, 1) == b"\x10":
                self.menu.record = b"Program exception on purpose\n" if trapped else b"The game crashed: RHAE01\nWhat: DSI exception\n"
                self.put(game.HANDLER_ENTRY, struct.pack(">I", game.FIRST_WORD))
                self.put(PAD, bytes(8))
                self.in_game = False
                self.back()
        elif self.returns >= 0:
            line = b""
            while byte != 10:
                line, byte = line + bytes([byte]), self.take(1)[0]
            if self.launch_at and time.monotonic() >= self.launch_at:  # nobody listens any more
                self.launch_at = None
                time.sleep(self.loads)
                if self.fails:
                    self.back("launch-failed", self.fails)
                elif self.record:
                    self.menu.record = self.record
                    self.back()
                else:
                    self.in_game = True
            elif line[:1] in (game.CANCEL, game.VERSION, game.RESUME, b"\x03"):  # meant for a game
                self.peer.sendall(b"\n@riftctl 0 error no number\n")
            elif line.endswith(b" press MINUS"):  # a new theme: RiftWii starts again instead of answering
                self.back("theme")
            elif line:
                if line.endswith(b" press PLUS") and self.menu.screen == "home" and self.menu.state == "idle":
                    self.menu.state, self.launch_at = "busy", time.monotonic() + self.works
                self.menu.answer(self.peer, line.decode())

    def back(self, why="fresh", message=""):
        self.returns -= 1
        self.menu.start, self.menu.screen, self.menu.state, self.menu.held = self.menu.start + 1, "home", "idle", set()
        self.menu.why, self.menu.message = why, message
        if why != "fresh":
            self.menu.record = b""


class Tests(unittest.TestCase):
    def start(self, **how):
        pretend = PretendGame(**how)
        self.addCleanup(pretend.server.close)
        return pretend

    def playing(self, pretend):
        link = DolphinLink(pretend.port)
        self.addCleanup(link.close)
        return game.Game(link, 1)

    def cli(self, pretend, *words):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = riftctl.main(["--port", str(pretend.port), "--wait", "1", *words])
        return code, out.getvalue().strip(), err.getvalue().strip()

    def test_read_in_packets(self):
        pretend = self.start()
        want = bytes(i * 31 % 251 for i in range(2 * game.READ_PACKET + 5))
        pretend.put(0x90100000, want)
        playing = self.playing(pretend)
        self.assertEqual(playing.read(0x90100000, len(want)), want)
        self.assertEqual(playing.read(0x90100000, game.READ_PACKET), want[:game.READ_PACKET])
        self.assertEqual(playing.state(), game.RUNNING)

    def test_a_read_left_open_is_ended(self):
        pretend = self.start()
        link = DolphinLink(pretend.port)
        self.addCleanup(link.close)
        link.write(b"\x04" + struct.pack(">2I", 0x80000000, 0x80000004))  # and riftctl was stopped here
        self.assertEqual(game.Game(link, 1).state(), game.RUNNING)

    def test_press_lasts_its_frames(self):
        pretend = self.start()
        self.playing(pretend).press(["A", "R"], 6)
        (down, at, first), (_, _, second), (up, _, last), _ = pretend.writes
        self.assertEqual((at, first, second), (PAD, 0x01200000, 0x000000FF))
        self.assertEqual((up - down, last), (2 + 6, 0))

    def test_hold_and_stick_add_up_until_release(self):
        pretend = self.start()
        for words, held in ((["hold", "b"], "B"), (["stick", "-100", "0"], "B, stick -100 0"),
                            (["press", "a"], "B, stick -100 0"), (["release"], "nothing")):
            self.assertEqual(self.cli(pretend, "game", *words)[0], 0)
            self.assertEqual(self.cli(pretend, "game", "status")[1], f"RHAE01, running, holding {held}")

    def test_pause_step_resume(self):
        pretend = self.start()
        self.assertEqual(self.cli(pretend, "game", "step")[0], 1)
        self.assertEqual(self.cli(pretend, "game", "pause")[0], 0)
        before = pretend.frame
        self.assertEqual(self.cli(pretend, "game", "step", "5")[0], 0)
        self.assertEqual(pretend.frame - before, 5)
        self.assertEqual(self.cli(pretend, "game", "press", "A")[0], 1)
        self.assertEqual(self.cli(pretend, "game", "resume")[1], "running")
        self.assertEqual(self.cli(pretend, "game", "wait", "150")[0], 0)

    def test_picture(self):
        pretend = self.start()
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "new", "game.png")
            code, out, err = self.cli(pretend, "game", "shot", path)
            self.assertEqual((code, err), (0, ""))
            with open(path, "rb") as file:
                picture = file.read()
        self.assertIn("(640x8)", out)
        self.assertEqual(struct.unpack_from(">2I", picture, 16), (640, 8))
        rows = zlib.decompress(picture[picture.index(b"IDAT") + 4:])
        self.assertEqual((len(rows), rows[:7]), (8 * (1 + 640 * 3), b"\0" + b"\xff" * 3 + bytes(3)))
        self.assertEqual(pretend.frozen, 0)
        pretend.frozen = 1  # a paused game stays paused
        self.playing(pretend).picture()
        self.assertEqual(pretend.frozen, 1)

    def test_a_late_answer_to_the_pause_leaves_the_game_running(self):
        pretend = self.start()
        playing = self.playing(pretend)
        pretend.slow_pause = 5.5
        with self.assertRaises(LinkError):
            playing.picture()
        game.Game(playing.link, 1).wait(1)
        self.assertEqual(pretend.frozen, 0)

    def test_no_picture(self):
        with self.assertRaises(CommandError):
            game.frame(bytes(0x4A))

    def test_only_real_memory(self):
        pretend = self.start()
        self.assertEqual(self.cli(pretend, "game", "read", "0x817ffff0", "32")[0], 1)
        self.assertEqual(self.cli(pretend, "game", "write", "0", "1")[0], 1)
        self.assertEqual(pretend.writes, [])
        self.assertEqual(self.cli(pretend, "game", "write", "0x80001000", "0x12345678")[0], 0)
        self.assertEqual(self.cli(pretend, "game", "read", "0x80001000", "4")[1], "80001000  12345678")

    def test_no_controller(self):
        pretend = self.start(controller=False)
        code, _, err = self.cli(pretend, "game", "press", "A")
        self.assertEqual(code, 1)
        self.assertIn("no controller", err)
        self.assertIn("with no controller", self.cli(pretend, "game", "status")[1])
        self.assertEqual(pretend.writes, [])

    def files(self, **texts):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        paths = [os.path.join(folder.name, name + ".txt") for name in texts]
        for path, text in zip(paths, texts.values()):
            with open(path, "w", encoding="utf-8") as file:
                file.write(text)
        return folder.name, paths

    def test_restart_ends_a_paused_game(self):
        wii = PretendWii()
        self.addCleanup(wii.server.close)
        folder, (path,) = self.files(steps="press +\ngame pause\ngame restart where.txt\nstatus\n")
        with contextlib.chdir(folder):
            code, out, err = self.cli(wii, "run", path)
            self.assertEqual((code, err), (0, ""))
            self.assertIn("RiftWii is back", out)
            self.assertIn("on the home screen", out)
            with open("where.txt", encoding="utf-8") as file:
                self.assertEqual(file.read(), "Program exception on purpose\n")

    def test_a_crash_is_told(self):
        wii = PretendWii()
        self.addCleanup(wii.server.close)
        _, (path,) = self.files(steps="press +\ngame press A\ngame hold START\ngame press A\n")
        code, _, err = self.cli(wii, "run", path)
        self.assertEqual(code, 1)
        self.assertRegex(err, r"line [34]: the game crashed: DSI exception; RiftWii is back")

    def test_tests_go_on_after_a_crash(self):
        wii = PretendWii()
        self.addCleanup(wii.server.close)
        folder, paths = self.files(one="press +\ngame press A\n", two="press +\ngame hold START\ngame press A\n",
                                   three="press +\ngame press B\n", four="open XXXX01\n", five="status\n")
        code, out, _ = self.cli(wii, "test", *paths)
        self.assertEqual(code, 1)
        ends = [line.split(".txt ", 1)[1].split(",")[0].split(":")[0] for line in out.split("\n\n")[-1].splitlines()]
        self.assertEqual(ends, ["worked", "failed", "worked", "failed", "worked"])
        with open(os.path.join(folder, "two.crash.log"), encoding="utf-8") as file:
            self.assertIn("What: DSI exception", file.read())

    def test_a_dead_wii_ends_the_tests(self):
        wii = PretendWii(returns=0)
        self.addCleanup(wii.server.close)
        _, paths = self.files(one="press +\ngame hold START\ngame press A\n", two="status\n")
        before, riftctl.BACK_SECONDS = riftctl.BACK_SECONDS, 1
        self.addCleanup(setattr, riftctl, "BACK_SECONDS", before)
        code, out, err = self.cli(wii, "test", *paths)
        self.assertEqual(code, 2)
        self.assertIn("power button", err)
        self.assertIn("two.txt not run", out)

    def test_the_hang_watch_goes_in_once(self):
        pretend = self.start()
        pretend.put(game.VIDEO_HANDLER, struct.pack(">I", 0x800D4414))
        first = self.playing(pretend)
        self.assertTrue(first.watched)
        first.link.close()  # the pretend game talks to one at a time
        self.assertEqual(pretend.writes[-1][1:], (game.VIDEO_HANDLER, game.STILL_AT + game.STILL_CODE))
        want = game.STILL[:12] + struct.pack(">I", 0x800D4414) + game.STILL[16:]
        self.assertEqual(pretend.get(game.STILL_AT, len(want)), want)
        writes = len(pretend.writes)
        again = self.playing(pretend)
        self.assertEqual(again.still(), (0, 0))
        again.link.close()
        self.assertEqual(len(pretend.writes), writes)
        pretend.put(game.STILL_AT + 4, struct.pack(">2I", 750, 0x80156798))
        self.assertIn("no new picture for 12 s (at 80156798)", self.cli(pretend, "game", "status")[1])

    def test_the_hang_watch_leaves_a_taken_place(self):
        pretend = self.start()
        pretend.put(game.VIDEO_HANDLER, struct.pack(">I", 0x800D4414))
        pretend.put(game.STILL_AT + 0x80, b"cheat")
        self.assertFalse(self.playing(pretend).watched)
        self.assertEqual(pretend.writes, [])

    def test_a_hang_fails_its_test(self):
        wii = PretendWii()
        self.addCleanup(wii.server.close)
        wii.put(game.VIDEO_HANDLER, struct.pack(">I", 0x800D4414))
        folder, paths = self.files(one="press +\ngame write 0x80002F04 750\ngame wait 5\n", two="status\n")
        code, out, _ = self.cli(wii, "test", *paths)
        self.assertEqual(code, 1)
        self.assertIn("one.txt failed: the game hangs: no new picture for 12 s", out)
        self.assertIn("two.txt worked", out)
        self.assertTrue(os.path.exists(os.path.join(folder, "one.crash.log")))

    def test_the_hang_watch_comes_back_after_a_new_program(self):
        pretend = self.start()
        pretend.put(game.VIDEO_HANDLER, struct.pack(">I", 0x800D4414))
        playing = self.playing(pretend)
        pretend.put(game.STILL_AT + 4, struct.pack(">I", 750))  # a long load, then the switch
        pretend.put(game.VIDEO_HANDLER, struct.pack(">I", 0x800E0000))
        self.assertEqual(playing.still(), (0, 0))
        self.assertTrue(playing.watched)
        self.assertEqual(pretend.get(game.VIDEO_HANDLER, 4), struct.pack(">I", game.STILL_AT + game.STILL_CODE))
        self.assertEqual(pretend.get(game.STILL_AT + 12, 4), struct.pack(">I", 0x800E0000))

    def test_a_moved_debugger_is_left_alone(self):
        pretend = self.start()
        pretend.put(game.VIDEO_HANDLER, struct.pack(">I", 0x800D4414))
        pretend.put(game.HANDLER, bytes(range(1, 201)))  # a mod's own code
        code, _, err = self.cli(pretend, "game", "press", "A")
        self.assertEqual(code, 1)
        self.assertIn("mod's own code", err)
        self.assertEqual(self.cli(pretend, "game", "restart")[0], 1)
        self.assertEqual(self.cli(pretend, "game", "status")[0], 0)
        self.assertEqual(pretend.writes, [])

    def ends(self, wii, *paths):
        """How a test run ended: its exit code and each file's line."""
        self.addCleanup(wii.server.close)
        code, out, err = self.cli(wii, "test", *paths)
        return code, [line.split(".txt ", 1)[1] for line in out.split("\n\n")[-1].splitlines()], err

    def test_a_game_still_starting_is_waited_for(self):
        _, paths = self.files(one="press +\n", two="press +\ngame wait 5\n", three="status\n")
        before, riftctl.BACK_SECONDS = riftctl.BACK_SECONDS, 20
        self.addCleanup(setattr, riftctl, "BACK_SECONDS", before)
        code, ends, err = self.ends(PretendWii(loads=2.6), *paths)
        self.assertEqual((code, err), (0, ""), ends)

    def test_a_crash_while_starting_fails_its_test(self):
        folder, paths = self.files(one="press +\n", two="status\n")
        code, ends, _ = self.ends(PretendWii(loads=0.5, start=b"The game crashed\nWhat: DSI exception\n"), *paths)
        self.assertEqual(code, 1)
        self.assertRegex(ends[0], "^failed: the game crashed: DSI exception")
        self.assertRegex(ends[1], "^worked")
        self.assertTrue(os.path.exists(os.path.join(folder, "one.crash.log")))

    def test_bad_lines_fail_only_their_own_test(self):
        folder, paths = self.files(quote="send it's\n", path="shot folder/x.png\n", good="status\n")
        with open(os.path.join(folder, "folder"), "w", encoding="utf-8"):
            pass  # a file where the picture's folder should go
        with contextlib.chdir(folder):
            code, ends, _ = self.ends(PretendWii(), *paths)
        self.assertEqual(code, 1)
        self.assertRegex(ends[0], "^failed: line 1: No closing quotation")
        self.assertRegex(ends[1], "^failed: line 1: ")
        self.assertRegex(ends[2], "^worked")

    def test_each_test_starts_clean(self):
        for state in ("question", "message"):
            wii = PretendWii()
            wii.menu.state = state
            _, paths = self.files(one="open RMCE01\nhold A\nsend x\n", two="open RMCE01\n")
            code, ends, _ = self.ends(wii, *paths)
            self.assertEqual(code, 0, ends)
            self.assertIn("nopoint", wii.menu.seen)

    def test_no_game_was_started(self):
        _, paths = self.files(one="game wait 5\n", two="status\n")
        code, ends, _ = self.ends(PretendWii(), *paths)
        self.assertEqual(code, 1)
        self.assertRegex(ends[0], "^failed: line 1: no game is running: RiftWii is on its home screen")
        self.assertRegex(ends[1], "^worked")

    def test_a_launch_that_takes_long_to_prepare(self):
        crash = b"The game crashed\nWhat: DSI exception\n"
        _, paths = self.files(one="press +\n", two="status\n")
        code, ends, _ = self.ends(PretendWii(works=3, start=crash), *paths)
        self.assertRegex(ends[0], "^failed: the game crashed: DSI exception")
        self.assertRegex(ends[1], "^worked")
        _, paths = self.files(one="press +\ngame wait 5\n", two="press +\nsend it's\n", three="status\n")
        code, ends, _ = self.ends(PretendWii(works=3), *paths)
        self.assertRegex(ends[0], "^worked")
        self.assertRegex(ends[1], "^failed: line 2: No closing quotation")
        self.assertRegex(ends[2], "^worked")  # the game that came up on the way back to Home was ended

    def test_a_launch_that_fails(self):
        _, paths = self.files(one="press +\ngame wait 5\n", two="status\n")
        code, ends, _ = self.ends(PretendWii(fails="The launch failed: no such file"), *paths)
        self.assertRegex(ends[0], "^failed: line 2: The launch failed: no such file; RiftWii is back")
        self.assertRegex(ends[1], "^worked")

    def test_a_failed_launch_is_not_forgotten(self):
        wii = PretendWii(fails="The launch failed: no such file")
        ask = wii.menu.answer
        def answer(peer, line):
            ask(peer, line)
            time.sleep(0.3 if line.endswith(" wait 5") else 0)
        wii.menu.answer = answer
        _, paths = self.files(one="press +\nwait 5\npress +\ngame wait 5\n")
        _, ends, _ = self.ends(wii, *paths)
        self.assertRegex(ends[0], "^failed: line 3: The launch failed: no such file")
        wii.fails = ""
        _, paths = self.files(two="press +\nwait 5\nwait 5\ngame wait 5\n", three="press +\nwait 5\nopen RMCE01\n")
        _, ends, _ = self.ends(wii, *paths)
        self.assertRegex(ends[0], "^worked")
        self.assertRegex(ends[1], "^failed: line 3: a game started before this line")

    def test_a_game_that_starts_before_the_press_is_answered(self):
        self.addCleanup(setattr, riftctl.Menu.command, "__defaults__", riftctl.Menu.command.__defaults__)
        riftctl.Menu.command.__defaults__ = (3.0,)  # the pretend one is quick
        _, paths = self.files(one="press +\ngame wait 5\n", two="press + 1\n")
        _, ends, _ = self.ends(PretendWii(works=0), *paths)
        self.assertRegex(ends[0], "^worked")
        self.assertRegex(ends[1], "^failed: line 1: a game started, before this line was done")

    def test_a_game_that_crashes_as_it_is_ended(self):
        crash, wii = game.Game.crash, PretendWii()
        def late(playing):
            wii.put(PAD, b"\x10")
            playing.state()
            crash(playing)
        self.addCleanup(setattr, game.Game, "crash", crash)
        game.Game.crash = late
        _, paths = self.files(one="press +\ngame wait 5\ngame restart\n", two="press +\ngame wait 5\nsend it's\n",
                              three="status\n")
        _, ends, _ = self.ends(wii, *paths)
        self.assertRegex(ends[0], "^failed: line 3: the game crashed: DSI exception")
        self.assertRegex(ends[2], "^worked")

    def test_a_name_that_reads_like_a_result(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "it worked, once.txt")
            with open(path, "w") as file:
                file.write("send it's\n")
            code, out, _ = self.cli(PretendWii(), "test", path)
        self.assertEqual(code, 1)
        self.assertIn("failed: line 1", out)

    def test_a_restart_that_was_asked_for(self):
        self.addCleanup(setattr, riftctl.Menu.command, "__defaults__", riftctl.Menu.command.__defaults__)
        riftctl.Menu.command.__defaults__ = (3.0,)  # the pretend one is quick
        _, paths = self.files(one="press B -\n", two="press - B\n", three="press -\nstatus\npress +\ngame wait 5\n")
        code, ends, _ = self.ends(PretendWii(), *paths)
        self.assertRegex(ends[0], "^worked")
        self.assertRegex(ends[1], "^failed: line 1: RiftWii started again, as it was asked to, before this line")
        self.assertRegex(ends[2], "^worked")

    def test_a_box_that_waits_is_cancelled(self):
        wii = PretendWii()
        wii.menu.state = "busy"
        before, riftctl.CANCEL_SECONDS = riftctl.CANCEL_SECONDS, 1
        self.addCleanup(setattr, riftctl, "CANCEL_SECONDS", before)
        _, paths = self.files(one="status\n")
        self.assertEqual(self.ends(wii, *paths)[0], 0)

    def test_a_late_answer_ends_no_game(self):
        wii = PretendWii()
        self.addCleanup(wii.server.close)
        wii.in_game, wii.naps[0x80000000] = True, 5.5
        code, _, err = self.cli(wii, "game", "read", "0x80000000", "4")
        self.assertEqual(code, 1)
        self.assertIn("goes on", err)
        self.assertEqual(self.cli(wii, "game", "status")[0], 0)

    def test_a_closed_dolphin_ends_the_tests_at_once(self):
        wii = PretendWii()
        ask = wii.menu.answer
        def answer(peer, line):
            if line.endswith(" wait 7"):
                peer.shutdown(socket.SHUT_RDWR)
            else:
                ask(peer, line)
        wii.menu.answer = answer
        _, paths = self.files(one="wait 7\n", two="status\n")
        before, riftctl.BACK_SECONDS = riftctl.BACK_SECONDS, 60
        self.addCleanup(setattr, riftctl, "BACK_SECONDS", before)
        started = time.monotonic()
        code, ends, err = self.ends(wii, *paths)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual((code, ends[1]), (2, "not run"))
        self.assertNotIn("power button", err)

    def test_nobody_answers(self):
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)
        link = DolphinLink(server.getsockname()[1])
        self.addCleanup(link.close)
        with self.assertRaisesRegex(LinkError, "no game answers"):
            game.Game(link, 0)


if __name__ == "__main__":
    unittest.main()
