"""The way to a RiftWii test build's menu, and what is said over it.

RiftWii's side is in its wii/menu/guiscript.cpp ("live") and
include/riftwii/livelink.hpp. RiftWii's log shares the way to the PC, so its
lines come between the answers; they are handed on, never mixed up.
"""
import base64
import binascii
import concurrent.futures
import socket
import time
import zlib

PROTOCOL = 3
MARK = b"@riftctl "
# What RiftWii's menu is doing: it goes on by itself; it asks something that B
# closes; it shows something with only an OK (+); it waits on its screen.
BUSY, QUESTION, MESSAGE, IDLE = "busy", "question", "message", "idle"
DOLPHIN_PORTS = range(55020, 55031)  # Dolphin moves on when a port is taken


class LinkError(Exception):
    """The PC and the Wii can't talk (no emulator, no answer, broken data)."""


class LinkEnd(LinkError):
    """No use asking again: the connection is gone, or the two don't speak the same version."""


class CommandError(Exception):
    """RiftWii answered, and the answer is that it can't be done."""


class DolphinLink:
    """Dolphin's emulated USB Gecko in slot B: a TCP port on this PC."""

    def __init__(self, port=None, wait=0.0, host="127.0.0.1"):
        ports = [port] if port else list(DOLPHIN_PORTS)
        end = time.monotonic() + wait
        while True:
            found = [(number, way) for number, way in zip(ports, self._knock(host, ports)) if way]
            if len(found) > 1:
                for _, other in found:
                    other.close()
                listed = ", ".join(str(number) for number, _ in found)
                raise LinkError(f"more than one Dolphin has a USB Gecko (ports {listed}): choose one with --port")
            if found:
                self.name, self.socket = f"Dolphin on port {found[0][0]}", found[0][1]
                return
            if time.monotonic() >= end:
                raise LinkError("no Dolphin with a USB Gecko in slot B is running")
            time.sleep(0.5)

    @staticmethod
    def _knock(host, ports):
        """A connection or None for each port, all tried at once: Windows takes half a second to say no."""
        def one(number):
            try:
                return socket.create_connection((host, number), timeout=0.5)
            except OSError:
                return None
        with concurrent.futures.ThreadPoolExecutor(len(ports)) as pool:
            return list(pool.map(one, ports))

    def write(self, data):
        try:
            self.socket.settimeout(5)
            self.socket.sendall(data)
        except OSError as error:
            raise LinkEnd(f"{self.name} went away: {error}") from error

    def read(self, timeout):
        """Some bytes, or b"" when none came in time."""
        try:
            self.socket.settimeout(max(timeout, 0.001))
            data = self.socket.recv(65536)
        except TimeoutError:
            return b""
        except OSError as error:
            raise LinkEnd(f"{self.name} went away: {error}") from error
        if not data:
            raise LinkEnd(f"{self.name} closed the connection")
        return data

    def close(self):
        self.socket.close()


class Menu:
    """RiftWii's menu, one command at a time."""

    def __init__(self, link, on_log=None):
        self.link = link
        self.on_log = on_log or (lambda line: None)
        # A run's first number differs from the last run's, so an answer left
        # over from a run that was stopped is not taken for this one's.
        self.number = int(time.time() * 10) % 90_000_000 + 1
        self.waiting = b""

    def _lines(self, end):
        while True:
            cut = self.waiting.find(b"\n")
            if cut >= 0:
                line, self.waiting = self.waiting[:cut], self.waiting[cut + 1:]
                yield line.rstrip(b"\r")
                continue
            left = end - time.monotonic()
            if left <= 0:
                return
            self.waiting += self.link.read(min(left, 0.5))

    def command(self, text, timeout=15.0):
        """Runs `text` in the menu; its answer's text and any picture bytes."""
        if "\n" in text or "\r" in text:
            raise ValueError("one command is one line")
        self.number += 1
        # A game that is just starting may read this instead, a byte a command.
        # "0" and "8" are commands to its debugger, so no number has them.
        number = f"{self.number:o}".translate(str.maketrans("01234567", "12345679")).encode()
        self.link.write(b"\n" + number + b" " + text.encode("ascii", "replace") + b"\n")
        data = bytearray()
        broken = False
        end = time.monotonic() + timeout
        for line in self._lines(end):
            if not line.startswith(MARK):
                if line:
                    self.on_log(line.decode("utf-8", "replace"))
                continue
            kind, _, rest = line[len(MARK):].partition(b" ")
            if kind == b"data":
                try:
                    data += base64.b64decode(rest, validate=True)
                except (binascii.Error, ValueError):
                    broken = True
                continue
            how, _, said = rest.partition(b" ")
            if kind == b"0" and how == b"error":
                raise LinkError("RiftWii could not read the command: " + said.decode("utf-8", "replace"))
            if kind != number:
                data.clear()  # an older command's answer
                broken = False
                continue
            said = said.decode("utf-8", "replace")
            if how == b"error":
                raise CommandError(said)
            if broken:
                raise LinkError(f"what '{text}' sent arrived damaged")
            return said, bytes(data)
        raise LinkError(f"RiftWii did not answer '{text}' within {timeout:g} s")

    def hello(self, wait=5.0):
        """What is running. Asks again until the menu is up, up to `wait` s."""
        end = time.monotonic() + wait
        while True:
            try:
                said, _ = self.command("hello", timeout=2.0)
                break
            except LinkEnd:
                raise
            except LinkError:
                if time.monotonic() >= end:
                    raise LinkError("RiftWii's menu does not answer: is it a TEST=1 build with a "
                                    "guiscript.txt that ends in \"live\"?") from None
        protocol = said.split(" ", 1)[0]
        if protocol != str(PROTOCOL):
            raise LinkEnd(f"this RiftWii speaks version {protocol} of the commands, riftctl version {PROTOCOL}")
        _, version, width, height, start, why, state, screen = said.split(" ", 7)
        # start: another one each time RiftWii starts, and why it did, in a
        # word. state: one of the four above.
        return {"version": version, "width": int(width), "height": int(height), "start": start, "why": why,
                "state": state, "screen": screen}

    def why(self):
        """What RiftWii itself says about its start, such as what went wrong with the launch before it."""
        return self.command("why")[0]

    def shot(self, timeout=60.0):
        """The screen, as the bytes of a PNG in the TV's shape."""
        return self._whole("the picture", *self.command("shot", timeout))

    def crash_log(self):
        """What RiftWii saved of the crash that ended the last game, or None."""
        said, data = self.command("crashlog", 30.0)
        return None if said == "none" else self._whole("the crash record", said, data).decode("utf-8", "replace")

    @staticmethod
    def _whole(what, said, data):
        size, check = said.split(" ")
        if len(data) != int(size) or zlib.crc32(data) != int(check, 16):
            raise LinkError(f"{what} arrived damaged")
        return data

    def open_game(self, game_id):
        return self.command(f"open {game_id}", timeout=90.0)[0]
