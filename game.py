"""The way into a running game: RiftWii's built-in WiiRD debugger.

RiftWii starts the game with that debugger's handler (vendor-gecko/
codehandler.s in RiftWii) at 0x80001800. The game calls it as it hands over a
new picture, and each call takes one command from the USB Gecko; while paused
it takes them without end. So a status question sent n times is answered n
frames later.

A game that hangs has no new pictures. So the first thing riftctl does in a
game is to put a routine of its own (still.S) on the video interrupt, which
calls the debugger 60 times a second once there was no picture for a second.

The buttons are RiftWii's own: a test build with "gc_adapter = demo" plays the
GameCube controller at the address it leaves in the handler's second word
(runtime/pad/pad_hook.h, RT_PAD_DRIVEN). Without one, the end of the game's ID
is there.
"""
import struct
import time
import zlib

from link import CommandError, LinkEnd, LinkError

WRITE_WORD, READ, PAUSE, RESUME, STEP, STATUS, VERSION = b"\x03", b"\x04", b"\x06", b"\x07", b"\x08", b"\x50", b"\x99"
IS_WII = b"\x80"         # the answer to VERSION
RUNNING, PAUSED = 0, 1   # the answers to STATUS; 2 is a breakpoint
OK, CANCEL = b"\xAA", b"\xCC"
READ_PACKET = 0xF800
HANDLER = 0x80001800
HANDLER_ENTRY = 0x800018A8  # where the game calls it, every frame
FIRST_WORD = 0x9421FF58     # stwu r1,-168(r1)
TRAP = 0x7FE00008           # an instruction that is always an exception
VIDEO = 0xCC002000       # the video interface's registers

BUTTONS = {"LEFT": 0x0001, "RIGHT": 0x0002, "DOWN": 0x0004, "UP": 0x0008, "Z": 0x0010, "R": 0x0020, "L": 0x0040,
           "A": 0x0100, "B": 0x0200, "X": 0x0400, "Y": 0x0800, "START": 0x1000}
VIDEO_HANDLER = 0x800030A0  # the SDK's table of interrupt handlers, the video one
STILL_AT, STILL_BYTES = 0x80002F00, 0x100  # the end of the cheat list's room
STILL_CODE = 0x10           # past its mark, count, place and the game's handler
# still.sh prints these from still.S
STILL = bytes.fromhex("""
    5243544c000000000000000000000000
    9421ffe07c0802a69001002493e1001c
    93c100187c9e2378480000057fe802a6
    819fffe07d8903a64e80042180de0198
    90dfffdc3ca08000800527782c000000
    408200483ce0800038e718007ce73050
    280710c041800034807fffd838630001
    907fffd82c03003c418000347cc33378
    3d808000398c18a87d8903a64e800421
    807fffd84800000838600000907fffd8
    380000003ca080009005277880010024
    83e1001c83c100187c0803a638210020
    4e800020
""")

MEMORY = [(0x80000000, 0x81800000), (0x90000000, 0x94000000), (0xC0000000, 0xC1800000), (0xD0000000, 0xD4000000)]


def in_memory(address, size):
    return size > 0 and any(start <= address and address + size <= end for start, end in MEMORY)


def check_range(address, size):
    """Only the console's memory: anything else would crash the game."""
    if not in_memory(address, size):
        raise CommandError(f"0x{address:08x} (+{size}) is not in the console's memory")


class Pad:
    """A GameCube controller, as RiftWii's gcad_pad has it in memory."""

    LAYOUT = ">H4b2B"

    def __init__(self, data=bytes(8)):
        self.buttons, self.x, self.y, self.cx, self.cy, self.l, self.r = struct.unpack(self.LAYOUT, data)

    def press(self, names, down=True):
        for name in names:
            self.buttons = self.buttons | BUTTONS[name] if down else self.buttons & ~BUTTONS[name]
            if name == "L":
                self.l = 255 if down else 0
            if name == "R":
                self.r = 255 if down else 0

    def data(self):
        return struct.pack(self.LAYOUT, self.buttons, self.x, self.y, self.cx, self.cy, self.l, self.r)

    def __str__(self):
        held = [name for name, bit in BUTTONS.items() if self.buttons & bit]
        for name, x, y in (("stick", self.x, self.y), ("cstick", self.cx, self.cy)):
            if x or y:
                held.append(f"{name} {x} {y}")
        return ", ".join(held) or "nothing"


class Game:
    """A running game, over the same link as the menu."""

    def __init__(self, link, wait=5.0):
        self.link = link
        self.kept = b""
        self.pad_at = 0
        self.watched = False
        self._find(wait)
        self._watch()

    def _find(self, wait):
        """Asks until the debugger answers; leftovers from before are dropped."""
        end = time.monotonic() + wait
        while True:
            while self.link.read(0.05):
                pass
            # CANCEL first: it ends a memory read a stopped riftctl left open.
            self.link.write(CANCEL + VERSION)
            if self.link.read(2.0)[-1:] == IS_WII:
                while self.link.read(0.3):  # answers to earlier questions
                    pass
                # The ones still to come are all IS_WII, which STATUS never
                # answers: from its answer on, the two are in step.
                self.link.write(STATUS)
                while self._take(1) == IS_WII:
                    pass
                return
            if time.monotonic() >= end:
                raise LinkError("no game answers: it needs RiftWii's WiiRD debugger on (Settings > Help) when it "
                                "starts. In RiftWii's menu, leave out the word \"game\"")

    def _watch(self):
        """Puts still.S in the game, unless it is there or its place is taken.
        A game that starts another of its programs fills the table anew, and
        still.S is left behind, out of use: then it goes in again."""
        self.watched = False
        handler = struct.unpack(">I", self.read(VIDEO_HANDLER, 4))[0]
        if handler != STILL_AT + STILL_CODE:
            if not 0x80003100 <= handler < 0x81800000 or not self._usual():
                return
            place = self.read(STILL_AT, STILL_BYTES)
            left_behind = place[:4] == STILL[:4] and place[STILL_CODE:len(STILL)] == STILL[STILL_CODE:]
            if any(place[len(STILL):] if left_behind else place):
                return
            words = list(struct.unpack(f">{len(STILL) // 4}I", STILL))
            words[3] = handler
            # The table last: from then on it runs.
            self.link.write(b"".join(self._write(STILL_AT + 4 * i, word) for i, word in enumerate(words)) +
                            self._write(VIDEO_HANDLER, STILL_AT + STILL_CODE) + STATUS)
            self._take(1, 15.0)
        self.watched = True

    def _usual(self):
        """Whether the debugger is where riftctl knows it. RiftWii puts it
        elsewhere when a mod has code of its own there: nothing of riftctl's
        may be written or called there then."""
        return struct.unpack(">I", self.read(HANDLER_ENTRY, 4))[0] == FIRST_WORD

    def still(self):
        """Seconds without a new picture (whole ones, from 1 up) and where the game was at the last look."""
        self._watch()
        if not self.watched:
            return 0, 0
        count, where = struct.unpack(">2I", self.read(STILL_AT + 4, 8))
        return count // 60, where

    def _take(self, count, timeout=5.0):
        """`count` bytes; `timeout` is for each piece, not for them all."""
        while len(self.kept) < count:
            more = self.link.read(timeout)
            if not more:
                raise LinkError(f"the game stopped answering ({len(self.kept)} of {count} bytes came)")
            self.kept += more
        data, self.kept = self.kept[:count], self.kept[count:]
        return data

    def read(self, address, size):
        self.link.write(READ + struct.pack(">2I", address, address + size))
        if self._take(1) != OK:
            raise LinkError("the game did not take the question")
        data = bytearray()
        while len(data) < size:
            data += self._take(min(READ_PACKET, size - len(data)))
            self.link.write(OK)
        return bytes(data)

    def write_word(self, address, value):
        self.link.write(self._write(address, value))
        self.state()  # it has been done once this is answered

    @staticmethod
    def _write(address, value):
        return WRITE_WORD + struct.pack(">2I", address, value)

    def state(self):
        self.link.write(STATUS)
        return struct.unpack("B", self._take(1))[0]

    def pause(self):
        self.link.write(PAUSE)
        return self.state()

    def resume(self):
        self.link.write(RESUME)
        return self.state()

    def step(self, frames):
        """Lets a paused game run `frames` frames."""
        self.link.write((STEP + STATUS) * frames)
        self._take(frames, 15.0)

    def crash(self):
        """Crashes the game on purpose, in its next frame. RiftWii then saves
        where it stood and starts its menu again. This also ends a game that
        hangs, as long as its frames still come."""
        if not self._usual():
            raise CommandError("the debugger in this game is not where riftctl knows it (a mod's own code is there), "
                               "so it can't end the game")
        self.link.write(self._write(HANDLER_ENTRY, TRAP) + RESUME)

    def frames(self, count):
        """The bytes that take a running game `count` frames, each answered by one."""
        return STATUS * count

    def wait(self, count):
        self._must_run()
        while count:
            some = min(count, 60)
            self.link.write(self.frames(some))
            self._take(some, 15.0)
            count -= some
        self._watch()  # a new program of the game's may have started

    def _must_run(self):
        if self.state() != RUNNING:
            raise CommandError("the game is paused: resume it first, or use step")

    # The controller

    def _pad(self):
        if not self.pad_at:
            if not self._usual():
                raise CommandError("no controller for riftctl: a mod's own code is where RiftWii's debugger usually "
                                   "goes, and the controller's address with it")
            at = struct.unpack(">I", self.read(HANDLER + 4, 4))[0]
            if not in_memory(at, 8):
                raise CommandError("this game has no controller for riftctl: it needs a TEST=1 build with "
                                   "gc_adapter = demo in settings.txt, and a game RiftWii's controller code works in")
            self.pad_at = at
        return Pad(self.read(self.pad_at, 8))

    def _play(self, pad):
        first, second = struct.unpack(">2I", pad.data())
        return self._write(self.pad_at, first) + self._write(self.pad_at + 4, second)

    def held(self):
        return self._pad()

    def hold(self, names):
        pad = self._pad()
        pad.press(names)
        self._set(pad)

    def stick(self, which, x, y):
        pad = self._pad()
        if which == "stick":
            pad.x, pad.y = x, y
        else:
            pad.cx, pad.cy = x, y
        self._set(pad)

    def release(self):
        self._pad()
        self._set(Pad())

    def _set(self, pad):
        self.link.write(self._play(pad) + STATUS)
        self._take(1)

    def press(self, names, frames):
        """Presses all of `names` together for `frames` frames, then lets go for as long.
        The two writes take a frame each as well."""
        self._must_run()
        pad = self._pad()
        down = Pad(pad.data())
        down.press(names)
        pad.press(names, down=False)
        # In one go, so the game's own frames count, not the PC's clock.
        self.link.write(self._play(down) + self.frames(frames) + self._play(pad) + self.frames(frames))
        self._take(2 * frames, 15.0)

    # The picture

    def picture(self):
        """The frame on the TV: width, lines and its YUYV bytes. The game stands still meanwhile."""
        was = self.state()
        try:
            if was == RUNNING:
                self.pause()
            address, width, lines = frame(self.read(VIDEO, 0x4A))
            return width, lines, self.read(address, width * 2 * lines)
        finally:
            if was == RUNNING:
                self.resume()


def frame(registers):
    """Where the TV's picture is (as RiftWii's runtime/rtshot.c, rtshot_frame)."""
    active = struct.unpack_from(">H", registers, 0x00)[0] >> 4 & 0x3FF  # lines a field
    top = struct.unpack_from(">I", registers, 0x1C)[0]
    picture = struct.unpack_from(">H", registers, 0x48)[0]
    stride, wide = picture & 0xFF, picture >> 8 & 0x7F                  # both in 16 pixels
    if not active or not wide or stride not in (wide, 2 * wide):
        raise CommandError("the game shows no picture now")
    address = (top & 0xFFFFFF) << (5 if top & 0x10000000 else 0)
    address |= 0xC0000000                                               # past the processor's cache
    lines = active * (stride // wide)
    check_range(address, wide * 32 * lines)
    return address, wide * 16, lines


def to_png(width, lines, data):
    """The YUYV bytes as a PNG file's; a field on its own gets its lines twice."""
    level = [(value - 16) * 1.164 for value in range(256)]
    limit = [0] * 512 + list(range(256)) + [255] * 512  # what a sum has to be kept within, from -512 up
    rows = bytearray()
    for start in range(0, width * 2 * lines, width * 2):
        row = bytearray(1)  # each row begins with its filter: none
        for at in range(start, start + width * 2, 4):
            first, u, second, v = data[at:at + 4]
            red, green, blue = 1.596 * (v - 128), -0.392 * (u - 128) - 0.813 * (v - 128), 2.017 * (u - 128)
            for y in (level[first], level[second]):
                row += bytes((limit[round(y + red) + 512], limit[round(y + green) + 512], limit[round(y + blue) + 512]))
        rows += row * (2 if lines <= 288 else 1)
    if lines <= 288:
        lines *= 2

    def chunk(kind, content):
        return struct.pack(">I", len(content)) + kind + content + struct.pack(">I", zlib.crc32(kind + content))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", width, lines, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(bytes(rows))) + chunk(b"IEND", b""))
