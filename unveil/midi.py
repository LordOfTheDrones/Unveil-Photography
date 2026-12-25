"""MIDI controllers: finding them, reading their knobs and buttons, and sending values back (no GUI).

Uses what the system already has, so nothing needs installing: winmm.dll on Windows and the
ALSA sequencer (libasound) on Linux. One thread looks after everything: it notices controllers
being plugged in or out, and hands each message on as (controller name, bytes)."""
from __future__ import annotations

import collections
import ctypes as ct
import os
import re
import select
import sys
import threading

LOOK_EVERY = 2.0                       # seconds between looks for controllers plugged in or out


class MidiError(Exception):
    """Why MIDI can't be used here, in words for the user."""


def parse(data):
    """(control, value, top) of a message, or None if it isn't a knob or button.
    control: "cc/11/1", "note/11/8", "bend/1/0" or "prog/1/5" (kind, channel from 1, number).
    A note's value is its velocity, 0 when it is let go."""
    if len(data) < 2 or not 0x80 <= data[0] < 0xF0:
        return None
    kind, ch, a = data[0] & 0xF0, (data[0] & 15) + 1, data[1] & 127
    b = data[2] & 127 if len(data) > 2 else 0
    if kind == 0x90:
        return f"note/{ch}/{a}", b, 127
    if kind == 0x80:
        return f"note/{ch}/{a}", 0, 127
    if kind == 0xB0:
        return f"cc/{ch}/{a}", b, 127
    if kind == 0xE0:
        return f"bend/{ch}/0", a | b << 7, 16383
    if kind == 0xC0:
        return f"prog/{ch}/{a}", 127, 127
    return None


def message(control, part):
    """The bytes that put a control at part (0-1) of its way, or None if it can't be set."""
    kind, ch, n = control.split("/")
    ch, n = int(ch) - 1, int(n)
    if kind == "cc":
        return bytes((0xB0 | ch, n, round(part * 127)))
    if kind == "bend":
        v = round(part * 16383)
        return bytes((0xE0 | ch, v & 127, v >> 7))
    return None


def number_doubles(names):
    """Two of the same controller: "X", "X (2)"."""
    seen, out = collections.Counter(), []
    for n in names:
        seen[n] += 1
        out.append(n if seen[n] == 1 else f"{n} ({seen[n]})")
    return out


# ------------------------------------------------------------------ Windows
class InCaps(ct.Structure):
    _pack_ = 1
    _fields_ = [("mid", ct.c_uint16), ("pid", ct.c_uint16), ("version", ct.c_uint32), ("name", ct.c_uint16 * 32),
                ("support", ct.c_uint32)]


class OutCaps(ct.Structure):
    _pack_ = 1
    _fields_ = [("mid", ct.c_uint16), ("pid", ct.c_uint16), ("version", ct.c_uint32), ("name", ct.c_uint16 * 32),
                ("technology", ct.c_uint16), ("voices", ct.c_uint16), ("notes", ct.c_uint16),
                ("channels", ct.c_uint16), ("support", ct.c_uint32)]


def windows_name(raw):
    """A port's name without what Windows adds: "2- X" for a USB socket used before, and
    MIDIIN2 (X) / MIDIOUT2 (X) for a controller's second port."""
    raw = re.sub(r"^\d+\s*-\s*", "", raw.strip())
    return re.sub(r"^MIDI(?:IN|OUT)(\d+)\s*\((.*)\)$", r"\2 port \1", raw)


class WindowsMidi:
    """winmm. Messages arrive on a thread of Windows' own."""

    ALLOCATED, FUNCTION, DATA = 4, 0x30000, 0x3C3

    def __init__(self, deliver, dll="winmm"):
        self.deliver = deliver
        d = self.dll = ct.WinDLL(dll)
        p, u, h = ct.c_size_t, ct.c_uint32, ct.c_void_p
        self._proc_type = ct.WINFUNCTYPE(None, h, u, p, p, p)
        for name, args in (("midiInGetNumDevs", ()), ("midiOutGetNumDevs", ()),
                           ("midiInGetDevCapsW", (p, ct.POINTER(InCaps), u)),
                           ("midiOutGetDevCapsW", (p, ct.POINTER(OutCaps), u)),
                           ("midiInOpen", (ct.POINTER(h), u, self._proc_type, p, u)),
                           ("midiOutOpen", (ct.POINTER(h), u, p, p, u)), ("midiOutShortMsg", (h, u)),
                           *((f, (h,)) for f in ("midiInStart", "midiInStop", "midiInReset", "midiInClose",
                                                 "midiOutClose"))):
            fn = getattr(d, name)
            fn.argtypes, fn.restype = args, u
        self._proc = self._proc_type(self._arrived)        # (kept: Windows calls it for as long as a port is open)
        self.ins, self.outs, self.by_number, self.count = {}, {}, {}, 0
        self.event = threading.Event()

    def _arrived(self, _handle, kind, number, data, _time):
        name = self.by_number.get(number)
        if kind == self.DATA and name:
            self.deliver(name, bytes((data & 255, data >> 8 & 255, data >> 16 & 255)))

    def _names(self, out):
        caps = (OutCaps if out else InCaps)()
        get = self.dll.midiOutGetDevCapsW if out else self.dll.midiInGetDevCapsW
        names = []
        for i in range(self.dll.midiOutGetNumDevs() if out else self.dll.midiInGetNumDevs()):
            ok = get(i, ct.byref(caps), ct.sizeof(caps)) == 0
            raw = bytes(caps.name).decode("utf-16-le", "replace").split("\0")[0] if ok else ""
            names.append(windows_name(raw) or f"Controller {i + 1}")
        return number_doubles(names)

    def refresh(self):
        """Open what was plugged in and close what is gone: (names in use, {name: problem})."""
        found, trouble = self._names(False), {}
        for name in [n for n in self.ins if n not in found]:
            self._close(name)
        for i, name in enumerate(found):
            if name in self.ins:
                continue
            h = ct.c_void_p()
            self.count += 1
            self.by_number[self.count] = name
            err = self.dll.midiInOpen(ct.byref(h), i, self._proc, self.count, self.FUNCTION)
            if err:
                del self.by_number[self.count]
                trouble[name] = "in use by another program" if err == self.ALLOCATED else f"Windows error {err}"
                continue
            self.ins[name] = (h, self.count)
            self.dll.midiInStart(h)
            outs = self._names(True)
            if name in outs:
                o = ct.c_void_p()
                if not self.dll.midiOutOpen(ct.byref(o), outs.index(name), 0, 0, 0):
                    self.outs[name] = o
        return list(self.ins), trouble

    def _close(self, name):
        h, number = self.ins.pop(name)
        self.by_number.pop(number, None)
        self.dll.midiInStop(h)
        self.dll.midiInReset(h)
        self.dll.midiInClose(h)
        o = self.outs.pop(name, None)
        if o is not None:
            self.dll.midiOutClose(o)

    def send(self, name, data):
        if name in self.outs:
            self.dll.midiOutShortMsg(self.outs[name], int.from_bytes(data, "little"))

    def wait(self, secs):
        self.event.wait(secs)
        self.event.clear()

    def wake(self):
        self.event.set()

    def close(self):
        for name in list(self.ins):
            self._close(name)


# ------------------------------------------------------------------ Linux
class SeqNote(ct.Structure):
    _fields_ = [("channel", ct.c_uint8), ("note", ct.c_uint8), ("velocity", ct.c_uint8), ("off", ct.c_uint8),
                ("duration", ct.c_uint32)]


class SeqControl(ct.Structure):
    _fields_ = [("channel", ct.c_uint8), ("unused", ct.c_uint8 * 3), ("param", ct.c_uint32), ("value", ct.c_int32)]


class SeqData(ct.Union):
    _fields_ = [("note", SeqNote), ("control", SeqControl)]


class SeqEvent(ct.Structure):
    """snd_seq_event_t"""
    _fields_ = [("type", ct.c_uint8), ("flags", ct.c_uint8), ("tag", ct.c_uint8), ("queue", ct.c_uint8),
                ("time", ct.c_uint32 * 2), ("source", ct.c_uint8 * 2), ("dest", ct.c_uint8 * 2), ("data", SeqData)]


class PollFd(ct.Structure):
    _fields_ = [("fd", ct.c_int), ("events", ct.c_short), ("revents", ct.c_short)]


NOTE_ON, NOTE_OFF, CONTROLLER, PROGRAM, BEND = 6, 7, 10, 11, 13


def event_bytes(e):
    """An ALSA event as the MIDI bytes it stands for (b"" for anything else)."""
    n, c = e.data.note, e.data.control
    if e.type in (NOTE_ON, NOTE_OFF):
        return bytes(((0x90 if e.type == NOTE_ON else 0x80) | n.channel & 15, n.note & 127, n.velocity & 127))
    if e.type == CONTROLLER:
        return bytes((0xB0 | c.channel & 15, c.param & 127, c.value & 127))
    if e.type == PROGRAM:
        return bytes((0xC0 | c.channel & 15, c.value & 127))
    if e.type == BEND:
        v = min(16383, max(0, c.value + 8192))
        return bytes((0xE0 | c.channel & 15, v & 127, v >> 7))
    return b""


def fill_event(e, data):
    """The other way: a knob position (control change or pitch bend) as an ALSA event."""
    e.data.control.channel = data[0] & 15
    if data[0] & 0xF0 == 0xE0:
        e.type, e.data.control.value = BEND, (data[1] | data[2] << 7) - 8192
    else:
        e.type, e.data.control.param, e.data.control.value = CONTROLLER, data[1], data[2]
    return e


class LinuxMidi:
    """The ALSA sequencer, which shares a controller with other programs."""

    READ, WRITE = 1 << 0 | 1 << 5, 1 << 1 | 1 << 6          # a port others may listen to / send to
    DIRECT = 253

    def __init__(self, deliver, lib="libasound.so.2"):
        self.deliver = deliver
        try:
            a = self.lib = ct.CDLL(lib)
        except OSError:
            raise MidiError("ALSA (libasound) isn't installed") from None
        p, i = ct.c_void_p, ct.c_int
        for name, args, res in (
                ("snd_seq_open", (ct.POINTER(p), ct.c_char_p, i, i), i), ("snd_seq_close", (p,), i),
                ("snd_seq_set_client_name", (p, ct.c_char_p), i), ("snd_seq_client_id", (p,), i),
                ("snd_seq_create_simple_port", (p, ct.c_char_p, ct.c_uint, ct.c_uint), i),
                ("snd_seq_connect_from", (p, i, i, i), i), ("snd_seq_connect_to", (p, i, i, i), i),
                ("snd_seq_event_input", (p, ct.POINTER(ct.POINTER(SeqEvent))), i),
                ("snd_seq_event_output_direct", (p, ct.POINTER(SeqEvent)), i),
                ("snd_seq_poll_descriptors", (p, ct.POINTER(PollFd), ct.c_uint, ct.c_short), i),
                ("snd_seq_client_info_malloc", (ct.POINTER(p),), i), ("snd_seq_client_info_free", (p,), None),
                ("snd_seq_client_info_set_client", (p, i), None), ("snd_seq_client_info_get_client", (p,), i),
                ("snd_seq_client_info_get_name", (p,), ct.c_char_p), ("snd_seq_query_next_client", (p, p), i),
                ("snd_seq_port_info_malloc", (ct.POINTER(p),), i), ("snd_seq_port_info_free", (p,), None),
                ("snd_seq_port_info_set_client", (p, i), None), ("snd_seq_port_info_set_port", (p, i), None),
                ("snd_seq_port_info_get_port", (p,), i), ("snd_seq_port_info_get_name", (p,), ct.c_char_p),
                ("snd_seq_port_info_get_capability", (p,), ct.c_uint), ("snd_seq_query_next_port", (p, p), i)):
            fn = getattr(a, name)
            fn.argtypes, fn.restype = args, res
        self.seq = p()
        if a.snd_seq_open(ct.byref(self.seq), b"default", 3, 1) < 0:       # both ways, without waiting
            raise MidiError("this system's MIDI service (the ALSA sequencer) can't be opened")
        a.snd_seq_set_client_name(self.seq, b"Unveil")
        self.me = a.snd_seq_client_id(self.seq)
        self.port = a.snd_seq_create_simple_port(self.seq, b"Controllers", self.READ | self.WRITE, 1 << 20)
        fds = (PollFd * 4)()
        n = a.snd_seq_poll_descriptors(self.seq, fds, 4, select.POLLIN)
        self.out, self.inn = os.pipe()
        self.poll = select.poll()
        for f in [x.fd for x in fds[:n]] + [self.out]:
            self.poll.register(f, select.POLLIN)
        self.names = {}                        # (client, port) -> name

    def _ports(self):
        """{(client, port): (name, takes messages too)} of everything that sends MIDI."""
        a, found = self.lib, []
        ci, pi = ct.c_void_p(), ct.c_void_p()
        a.snd_seq_client_info_malloc(ct.byref(ci))
        a.snd_seq_port_info_malloc(ct.byref(pi))
        try:
            a.snd_seq_client_info_set_client(ci, -1)
            while a.snd_seq_query_next_client(self.seq, ci) >= 0:
                c = a.snd_seq_client_info_get_client(ci)
                name = (a.snd_seq_client_info_get_name(ci) or b"").decode("utf-8", "replace").strip()
                if c in (0, self.me) or name == "Midi Through" or name.startswith(("PipeWire", "Unveil")):
                    continue
                a.snd_seq_port_info_set_client(pi, c)
                a.snd_seq_port_info_set_port(pi, -1)
                ports = []
                while a.snd_seq_query_next_port(self.seq, pi) >= 0:
                    can = a.snd_seq_port_info_get_capability(pi)
                    if can & self.READ == self.READ:
                        ports.append((a.snd_seq_port_info_get_port(pi), can & self.WRITE == self.WRITE))
                for i, (port, both) in enumerate(ports, 1):
                    found.append(((c, port), name if i == 1 else f"{name} port {i}", both))
        finally:
            a.snd_seq_client_info_free(ci)
            a.snd_seq_port_info_free(pi)
        names = number_doubles([n for _k, n, _b in found])
        return {k: (n, both) for (k, _n, both), n in zip(found, names)}

    def refresh(self):
        now, trouble = self._ports(), {}
        for k, (name, both) in now.items():
            if k not in self.names:
                if self.lib.snd_seq_connect_from(self.seq, self.port, *k) < 0:
                    trouble[name] = "can't be opened"
                    continue
                if both:
                    self.lib.snd_seq_connect_to(self.seq, self.port, *k)
            self.names[k] = name
        for k in [k for k in self.names if k not in now]:
            del self.names[k]                  # (ALSA drops the connection itself)
        return list(self.names.values()), trouble

    def send(self, name, data):
        k = next((k for k, n in self.names.items() if n == name), None)
        if k:
            e = fill_event(SeqEvent(), data)
            e.queue = self.DIRECT
            e.source[1] = self.port
            e.dest[0], e.dest[1] = k
            self.lib.snd_seq_event_output_direct(self.seq, ct.byref(e))

    def wait(self, secs):
        """Hand on what arrives, until secs have passed without anything or wake() is called."""
        for fd, _ in self.poll.poll(secs * 1000):
            if fd == self.out:
                os.read(self.out, 4096)
        e = ct.POINTER(SeqEvent)()
        while self.lib.snd_seq_event_input(self.seq, ct.byref(e)) >= 0:
            if e:
                name, data = self.names.get(tuple(e.contents.source)), event_bytes(e.contents)
                if name and data:
                    self.deliver(name, data)

    def wake(self):
        os.write(self.inn, b"x")

    def close(self):
        self.lib.snd_seq_close(self.seq)
        os.close(self.out)
        os.close(self.inn)


def backend(deliver):
    if os.name == "nt":
        return WindowsMidi(deliver)
    if sys.platform.startswith("linux"):
        return LinuxMidi(deliver)
    raise MidiError("MIDI controllers work on Windows and Linux")


# ------------------------------------------------------------------ the thread
class Service:
    """Runs a backend. on_message(name, bytes) and on_devices(names, {name: problem}, problem)
    are called from other threads."""

    def __init__(self, on_message, on_devices, make=backend):
        self.on_message, self.on_devices, self.make = on_message, on_devices, make
        self.stopping = False
        self.queue = collections.deque()
        self.lock = threading.Lock()
        self.back = None
        self.thread = threading.Thread(target=self._work, daemon=True, name="midi")
        self.thread.start()

    def _work(self):
        import time
        names, told, back = [], None, None
        try:
            back = self.make(self.on_message)
            with self.lock:
                self.back = back
            look = 0.0
            while not self.stopping:
                if time.monotonic() >= look:
                    names, trouble = back.refresh()
                    look = time.monotonic() + LOOK_EVERY
                    if (names, trouble) != told:
                        told = (list(names), dict(trouble))
                        self.on_devices(*told, "")
                while self.queue:
                    back.send(*self.queue.popleft())
                back.wait(max(0.01, look - time.monotonic()))
        except Exception as e:
            self.on_devices([], {}, str(e) if isinstance(e, MidiError) else f"MIDI stopped working ({e})")
        finally:
            with self.lock:
                self.back = None
            if back is not None:
                try:
                    back.close()
                except Exception:
                    pass

    def _wake(self):
        with self.lock:
            if self.back is not None:
                self.back.wake()

    def send(self, name, data):
        self.queue.append((name, data))
        self._wake()

    def stop(self, wait=2.0):
        self.stopping = True
        self._wake()
        self.thread.join(wait)
