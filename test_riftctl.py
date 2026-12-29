"""riftctl's tests, with a pretend RiftWii on a TCP port: python test_riftctl.py"""
import base64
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
import riftctl
from link import CommandError, DolphinLink, LinkEnd, LinkError, Menu

PICTURE = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", 853, 480) + bytes(i * 7 % 256 for i in range(200))


class PretendRiftWii:
    """Answers as wii/menu/guiscript.cpp does. `bad` picks a fault."""

    def __init__(self, bad=""):
        self.bad, self.seen, self.screen, self.record = bad, [], "home", b""
        self.state, self.start, self.why, self.held = "idle", 1, "fresh", set()  # as hello and GuiScriptApply have them
        self.message = ""  # what "why" says
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        with contextlib.suppress(OSError):
            while True:
                peer, _ = self.server.accept()
                waiting = b""
                while data := peer.recv(4096):
                    waiting += data
                    while b"\n" in waiting:
                        line, waiting = waiting.split(b"\n", 1)
                        if line:
                            self.answer(peer, line.decode())

    def answer(self, peer, line):
        number, _, text = line.partition(" ")
        self.seen.append(text)
        say = lambda how: peer.sendall(f"\n@riftctl {number} {how}\n".encode())
        peer.sendall(b"[1.234] a log line, unfinished")
        if self.bad == "silent":
            return
        if self.bad == "closes":
            peer.shutdown(socket.SHUT_RDWR)
            return
        if self.bad == "old answer":
            peer.sendall(b"\n@riftctl 1 error from an older run\n")
        if text == "hello":
            say(f"ok {1 if self.bad == 'protocol' else 3} 2612-1 640 480 {self.start:08x} {self.why} {self.state} {self.screen}")
        elif text == "why":
            say(f"ok {self.message}".strip())
        elif text == "crashlog" and not self.record:
            say("ok none")
        elif text in ("shot", "crashlog"):
            whole = PICTURE if text == "shot" else self.record
            sent = whole[:-4] if self.bad == "short" else whole
            peer.sendall(b"\n")  # ends the unfinished log line, as RiftWii does
            for at in range(0, len(sent), 48):
                peer.sendall(b"@riftctl data " + base64.b64encode(sent[at:at + 48]) + b"\n")
                peer.sendall(b"[1.300] a line between\n")
            say(f"ok {len(whole)} {zlib.crc32(whole):08x}")
        elif text.startswith("open ") and text != "open RMCE01":
            say("error no game with that ID on Home")
        elif text == "open RMCE01" and (self.state != "idle" or self.held):
            say("error a message or a held button is in the way")
        else:
            if text == "release":
                self.held.clear()
            elif text.startswith("hold "):
                self.held.add(text[5:])
            elif text == ("press PLUS" if self.state == "message" else "press B"):
                self.state, self.screen = "idle", "home"
            say("ok")


class Tests(unittest.TestCase):
    def menu(self, bad="", log=None):
        wii = PretendRiftWii(bad)
        link = DolphinLink(wii.port)
        self.addCleanup(link.close)
        self.addCleanup(wii.server.close)
        return wii, Menu(link, log)

    def cli(self, wii, *words):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = riftctl.main(["--port", str(wii.port), "--wait", "1", *words])
        return code, out.getvalue(), err.getvalue()

    def test_log_lines_are_kept_apart(self):
        log = []
        _, menu = self.menu(log=log.append)
        self.assertEqual(menu.hello()["screen"], "home")
        self.assertEqual(log, ["[1.234] a log line, unfinished"])

    def test_picture(self):
        _, menu = self.menu()
        self.assertEqual(menu.shot(), PICTURE)

    def test_damaged_picture(self):
        _, menu = self.menu("short")
        with self.assertRaisesRegex(LinkError, "damaged"):
            menu.shot()

    def test_error_answer(self):
        _, menu = self.menu()
        with self.assertRaisesRegex(CommandError, "no game"):
            menu.open_game("XXXX01")

    def test_old_answer_is_skipped(self):
        _, menu = self.menu("old answer")
        self.assertEqual(menu.command("press A")[0], "")

    def test_no_answer(self):
        _, menu = self.menu("silent")
        with self.assertRaisesRegex(LinkError, "did not answer"):
            menu.command("press A", timeout=0.3)

    def test_other_protocol(self):
        _, menu = self.menu("protocol")
        with self.assertRaisesRegex(LinkEnd, "version 1"):
            menu.hello()

    def test_open_with_picture(self):
        wii = PretendRiftWii()
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "new", "page.png")
            code, out, err = self.cli(wii, "open", "RMCE01", path)
            self.assertEqual((code, err), (0, ""))
            self.assertIn("opened RMCE01", out)
            self.assertIn("853x480", out)
            self.assertTrue(os.path.getsize(path) > 0)
        self.assertEqual(wii.seen, ["hello", "open RMCE01", "shot"])

    def test_crash_record(self):
        wii = PretendRiftWii()
        self.assertIn("no game's crash", self.cli(wii, "crash")[1])
        wii.record = "Program exception\nin RHAE01, the \u00e9 included\n".encode()
        self.assertEqual(self.cli(wii, "crash")[1], wii.record.decode())
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "crash.txt")
            self.assertEqual(self.cli(wii, "crash", path)[0], 0)
            with open(path, "rb") as file:
                self.assertEqual(file.read(), wii.record)

    def test_a_closed_connection_ends_at_once(self):
        wii, menu = self.menu("closes")
        asked = []
        command = menu.command
        menu.command = lambda *how, **more: asked.append(how) or command(*how, **more)
        started = time.monotonic()
        with self.assertRaises(LinkEnd):
            menu.hello(20)
        self.assertLess(time.monotonic() - started, 5)
        self.assertLess(len(asked), 5)

    def test_numbers_are_no_commands_to_a_game(self):
        sent = []
        link = type("Link", (), {"write": lambda _, data: sent.append(data), "read": lambda *_: b""})()
        menu = Menu(link)
        for _ in range(200):
            with self.assertRaises(LinkError):
                menu.command("hello", timeout=0)
        self.assertFalse(set(b"08") & set(b"".join(sent)))
        self.assertEqual(len(set(sent)), 200)

    def test_letters_the_code_page_lacks(self):
        wii = PretendRiftWii()
        wii.record = "\u30b2\u30fc\u30e0\n".encode()
        out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        with contextlib.redirect_stdout(out):
            self.assertEqual(riftctl.main(["--port", str(wii.port), "crash"]), 0)
        out.flush()
        self.assertIn(b"\\u30b2", out.buffer.getvalue())

    def test_exit_codes(self):
        self.assertEqual(self.cli(PretendRiftWii(), "open", "XXXX01")[0], 1)
        self.assertEqual(self.cli(PretendRiftWii("silent"), "status")[0], 2)

    def test_run_file(self):
        wii = PretendRiftWii()
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "steps.txt")
            with open(path, "w", encoding="utf-8") as file:
                file.write("# a comment\nclick 320 240\n\npress down +\nwait 5\n")
            self.assertEqual(self.cli(wii, "run", path)[0], 0)
            self.assertEqual([t for t in wii.seen if not t.startswith("wait")],
                             ["hello", "point 320 240", "press A", "hello", "press DOWN", "press PLUS", "hello"])
            with open(path, "w", encoding="utf-8") as file:
                file.write("press A\njump\n")
            code, _, err = self.cli(PretendRiftWii(), "run", path)
            self.assertEqual(code, 1)
            self.assertIn("line 2", err)


if __name__ == "__main__":
    unittest.main()
