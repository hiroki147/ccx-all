#!/usr/bin/env python3
"""
Cube Creator X - Live Flight Trainer v3 (Linux / Proton)

What changed in v3:
  * REAL flight: holds the world Y position (offset +0x190 / duplicate +0x1250)
    instead of fiddling with the IsFloating byte / velocity.  This is the same
    position the engine's GetWorldPos/SetWorldPos use.
  * Fast discovery: byte-pattern scan (bytes.find) + an on-disk avatar cache,
    so the usual startup is instant instead of scanning ~5 GiB every time.
  * Global hotkeys through /dev/input/event* (works while the game has focus).

Usage:
  python3 flight_trainer.py                 # attach + global hotkeys
  python3 flight_trainer.py --scan-only     # find the character and exit
  python3 flight_trainer.py --rescan        # ignore the avatar cache
  python3 flight_trainer.py --pid 1234      # target a specific PID

Global hotkeys (work in-game):
  F8            = FLY on/off
  Space (hold)  = ascend
  Shift / Ctrl  = descend
  F10           = turn flight off

Terminal fallback:
  f = FLY on/off   u = ascend latch   j = descend latch
  r = reset        q = quit

Notes:
  - Load a world BEFORE running this.
  - Needs read/write access to /proc/<pid>/mem.  On this machine that works
    without root; otherwise run with sudo.
  - Nothing is patched on disk and the game's flags are not modified, so a
    reset / quit just hands control back to normal gravity.
"""
import os, sys, json, math, time, struct, ctypes, argparse, termios, tty, threading, glob, select
from ctypes import c_void_p, c_size_t, c_ssize_t, POINTER

# ── RVA constants (CubeCreatorX.exe) ─────────────────────────────────────
IMAGE_BASE_DEFAULT = 0x140000000
RVA_AVATAR_VTABLE  = 0x0E8A8C8   # chr_AvatarCharacter
RVA_BASE_VTABLE    = 0x0E8CE48   # chr_BaseCharacter

# ── Field offsets (verified live) ────────────────────────────────────────
OFF_POS        = 0x190           # Vector3 world position (x, y, z)
OFF_POS_Y      = 0x194
OFF_POS_DUP    = 0x1250          # identical copy the renderer/camera uses
OFF_POS_DUP_Y  = 0x1254
OFF_VELOCITY   = 0x340           # Vector3 velocity (kept for reference)
OFF_VEL_Y      = 0x344

# ── Flight tuning ────────────────────────────────────────────────────────
RISE_SPEED   = 6.0               # units / second
TICK_HZ      = 1000000
SNAP_EPS     = 0.001

CACHE_PATH = "/tmp/ccx_flight_cache.json"

# ── evdev key codes ──────────────────────────────────────────────────────
EV_KEY = 1
KEY_SPACE, KEY_LEFTSHIFT, KEY_LEFTCTRL = 57, 42, 29
KEY_RIGHTSHIFT, KEY_RIGHTCTRL = 54, 97
KEY_F8, KEY_F9, KEY_F10 = 66, 67, 68

# ── process_vm_* fallback ────────────────────────────────────────────────
libc = ctypes.CDLL("libc.so.6", use_errno=True)

class IOVec(ctypes.Structure):
    _fields_ = [("iov_base", c_void_p), ("iov_len", c_size_t)]

libc.process_vm_readv.argtypes = [ctypes.c_int, POINTER(IOVec), ctypes.c_ulong,
                                  POINTER(IOVec), ctypes.c_ulong, ctypes.c_ulong]
libc.process_vm_readv.restype = c_ssize_t
libc.process_vm_writev.argtypes = [ctypes.c_int, POINTER(IOVec), ctypes.c_ulong,
                                   POINTER(IOVec), ctypes.c_ulong, ctypes.c_ulong]
libc.process_vm_writev.restype = c_ssize_t
libc.ptrace.argtypes = [ctypes.c_ulong, ctypes.c_ulong, c_void_p, c_void_p]
libc.ptrace.restype = ctypes.c_long

PTRACE_CONT, PTRACE_DETACH = 7, 17


def _vm_read(pid, addr, size):
    buf = ctypes.create_string_buffer(size)
    local = IOVec(ctypes.cast(buf, c_void_p), size)
    remote = IOVec(c_void_p(addr), size)
    n = libc.process_vm_readv(pid, ctypes.byref(local), 1, ctypes.byref(remote), 1, 0)
    if n != size:
        raise OSError(ctypes.get_errno() or 5, "process_vm_readv failed")
    return buf.raw


def _vm_write(pid, addr, data):
    buf = ctypes.create_string_buffer(data, len(data))
    local = IOVec(ctypes.cast(buf, c_void_p), len(data))
    remote = IOVec(c_void_p(addr), len(data))
    return libc.process_vm_writev(pid, ctypes.byref(local), 1, ctypes.byref(remote), 1, 0) == len(data)


class Memory:
    """Read/write another process. /proc/<pid>/mem when permitted; ptrace fallback."""
    def __init__(self, pid, log=print):
        self.pid = pid
        self.log = log
        self.fd = None
        self.tracing = False
        try:
            self.fd = os.open(f"/proc/{pid}/mem", os.O_RDWR)
        except PermissionError:
            log("[i] /proc/%d/mem not writable, falling back to ptrace" % pid)
            if libc.ptrace(16, pid, None, None) == -1:      # PTRACE_FULL_ATTACH
                e = ctypes.get_errno()
                raise OSError(e, os.strerror(e))
            os.waitpid(pid, 0)
            libc.ptrace(PTRACE_CONT, pid, None, None)        # let the game run
            self.tracing = True

    def read(self, addr, size):
        if self.fd is not None:
            return os.pread(self.fd, size, addr)
        return _vm_read(self.pid, addr, size)

    def write(self, addr, data):
        if self.fd is not None:
            return os.pwrite(self.fd, data, addr) == len(data)
        return _vm_write(self.pid, addr, data)

    def poll(self):
        """If tracing, keep the game running when it stops on a signal."""
        if not self.tracing:
            return
        while True:
            try:
                wpid, _status = os.waitpid(self.pid, os.WNOHANG)
            except ChildProcessError:
                self.tracing = False
                return
            if wpid == 0:
                return
            libc.ptrace(PTRACE_CONT, self.pid, None, None)

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
        if self.tracing:
            libc.ptrace(PTRACE_DETACH, self.pid, None, None)
            self.tracing = False


# ── process / module discovery ───────────────────────────────────────────
def find_pid():
    best = None
    for e in os.listdir("/proc"):
        if not e.isdigit():
            continue
        pid = int(e)
        try:
            with open(f"/proc/{pid}/maps") as f:
                maps = f.read()
        except OSError:
            continue
        if "CubeCreatorX.exe" in maps:
            if best is None or pid > best:
                best = pid
    if best is not None:
        return best
    for e in os.listdir("/proc"):
        if not e.isdigit():
            continue
        try:
            comm = open(f"/proc/{e}/comm").read().strip()
        except OSError:
            continue
        if "CubeCreatorX" in comm:
            return int(e)
    return None


def parse_maps(pid):
    out = []
    with open(f"/proc/{pid}/maps") as f:
        for line in f:
            parts = line.split()
            if len(parts) < 5:
                continue
            a, b = parts[0].split("-")
            path = parts[5] if len(parts) > 5 else ""
            out.append((int(a, 16), int(b, 16), parts[1], path))
    return out


def module_base(maps):
    cands = [a for a, b, p, path in maps if "CubeCreatorX.exe" in path]
    return min(cands) if cands else IMAGE_BASE_DEFAULT


def scan_values(mem, maps, values, log=print):
    """Fast scan of writable memory for 8-byte values -> {value: [addresses]}."""
    pats = {v: struct.pack("<Q", v) for v in set(values)}
    hits = {v: [] for v in pats}
    regions = [(a, b) for a, b, p, path in maps
               if "r" in p and "w" in p and (b - a) <= (8 << 30)]
    total = sum(b - a for a, b in regions)
    done = 0
    last = 0
    for a, b in regions:
        size = b - a
        off = 0
        while off < size:
            n = min(1 << 20, size - off)
            start = a + off
            try:
                chunk = mem.read(start, n)
                if len(chunk) != n:
                    raise OSError(5, "short read")
            except OSError:
                chunk = b""
                page = 0
                while page < n:
                    m = min(4096, n - page)
                    try:
                        piece = mem.read(start + page, m)
                        chunk += piece if len(piece) == m else b"\0" * m
                    except OSError:
                        chunk += b"\0" * m
                    page += 4096
            for v, pat in pats.items():
                i = chunk.find(pat)
                while i >= 0:
                    if (start + i) % 8 == 0:
                        hits[v].append(start + i)
                    i = chunk.find(pat, i + 1)
            # overlap 7 bytes so a pointer split across chunks is still found
            step = n - 7 if off + n < size else n
            off += step
            done += step
        if total and done - last >= (256 << 20):
            last = done
            log(f"    scanned {done/1048576:.0f} / {total/1048576:.0f} MiB …")
    for v in hits:
        hits[v] = sorted(set(hits[v]))
    return hits


# ── avatar discovery / cache ─────────────────────────────────────────────
def _plausible_pos(p, q):
    for x in p:
        if not math.isfinite(x) or abs(x) > 1.0e6:
            return False
    if abs(p[0]) < 1e-3 and abs(p[1]) < 1e-3 and abs(p[2]) < 1e-3:
        return False
    if any(abs(p[i] - q[i]) > 0.5 for i in range(3)):
        return False
    return True


def avatar_is_active(mem, addr):
    try:
        p = struct.unpack("<3f", mem.read(addr + OFF_POS, 12))
        q = struct.unpack("<3f", mem.read(addr + OFF_POS_DUP, 12))
    except (OSError, struct.error):
        return False
    return _plausible_pos(p, q)


def _load_cache():
    try:
        with open(CACHE_PATH) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save_cache(data):
    try:
        with open(CACHE_PATH, "w") as f:
            json.dump(data, f)
    except OSError:
        pass


def discover_avatar(mem, base, rescan=False, log=print):
    vt = base + RVA_AVATAR_VTABLE
    if not rescan:
        c = _load_cache()
        if c and c.get("pid") == mem.pid and c.get("base") == base:
            addr = c.get("addr")
            try:
                cur = struct.unpack("<Q", mem.read(addr, 8))[0]
            except (OSError, TypeError, struct.error):
                cur = None
            if cur == vt and avatar_is_active(mem, addr):
                log(f"[+] cached character @ 0x{addr:x}")
                return addr

    log("[i] scanning memory for the character…")
    t0 = time.monotonic()
    maps = parse_maps(mem.pid)
    found = scan_values(mem, maps, (vt,), log)
    cands = found.get(vt, [])
    log(f"[i] scan done in {time.monotonic()-t0:.1f}s, {len(cands)} object(s)")
    active = [a for a in cands if avatar_is_active(mem, a)]
    if active:
        addr = active[0]
        log(f"[+] active character @ 0x{addr:x}")
        _save_cache({"pid": mem.pid, "base": base, "addr": addr})
        return addr
    if cands:
        log(f"[i] found {len(cands)} zeroed/template character object(s) but none active")
        log("    (load a world first, then run again)")
    else:
        log("[-] chr_AvatarCharacter not found")
    return None


# ── trainer ──────────────────────────────────────────────────────────────
class Trainer:
    def __init__(self, mem, addr, base, log=print):
        self.mem, self.log = mem, log
        self.addr = addr
        self.base = base
        self.fly = False
        self.altitude = None
        self.last_t = time.monotonic()
        self.running = True
        # input state
        self.ev_up = self.ev_down = False
        self.kb_up = self.kb_down = False
        self._toggle_req = False
        self._reset_req = False
        self._summon_req = False
        # NPC discovery
        self.base_vtable = base + RVA_BASE_VTABLE
        self.npc_candidates = []

    # -- helpers ---------------------------------------------------------
    def read_pos(self):
        return struct.unpack("<3f", self.mem.read(self.addr + OFF_POS, 12))

    def write_y(self, y):
        raw = struct.pack("<f", y)
        self.mem.write(self.addr + OFF_POS_Y, raw)
        self.mem.write(self.addr + OFF_POS_DUP_Y, raw)

    def read_pos_full(self, addr):
        try:
            return struct.unpack("<3f", self.mem.read(addr + OFF_POS, 12))
        except (OSError, struct.error):
            return None

    def write_pos(self, addr, pos):
        raw = struct.pack("<3f", *pos)
        self.mem.write(addr + OFF_POS, raw)
        self.mem.write(addr + OFF_POS_DUP, raw)

    @property
    def up(self):
        return self.ev_up or self.kb_up

    @property
    def down(self):
        return self.ev_down or self.kb_down

    # -- state -----------------------------------------------------------
    def toggle_fly(self):
        if not self.fly:
            try:
                _, y, _ = self.read_pos()
            except OSError:
                self.log("[-] lost character; not enabling flight")
                return
            self.altitude = y
        self.fly = not self.fly
        if not self.fly:
            self.altitude = None
        self.log(f"[+] FLY: {'ON' if self.fly else 'OFF'}")

    def reset(self):
        self.fly = False
        self.altitude = None
        self.kb_up = self.kb_down = False
        self.log("[+] reset (normal gravity restored)")

    def summon_npc(self):
        """Find NPC entities (chr_BaseCharacter) and warp first valid one to player."""
        if not self.npc_candidates:
            self._discover_npcs()
        if not self.npc_candidates:
            self.log("[-] No NPC entities found. Wait for encounter spawn or check world.")
            return
        try:
            player_pos = self.read_pos()
        except OSError:
            self.log("[-] Cannot read player position")
            return
        for npc_addr in self.npc_candidates:
            if npc_addr == self.addr:
                continue
            pos = self.read_pos_full(npc_addr)
            if pos and self._plausible_pos(pos):
                self.write_pos(npc_addr, player_pos)
                self.log(f"[+] Summoned NPC @ 0x{npc_addr:x} to player position {tuple(round(x,1) for x in player_pos)}")
                return
        self.log("[-] No valid NPC found (all zeroed or player)")

    def _discover_npcs(self):
        """Scan for chr_BaseCharacter objects with valid positions."""
        self.log("[i] Scanning for NPC entities…")
        maps = parse_maps(self.mem.pid)
        found = scan_values(self.mem, maps, (self.base_vtable,), self.log)
        cands = found.get(self.base_vtable, [])
        self.npc_candidates = []
        for addr in cands:
            if addr == self.addr:
                continue
            pos = self.read_pos_full(addr)
            if pos and self._plausible_pos(pos):
                self.npc_candidates.append(addr)
        self.log(f"[i] Found {len(self.npc_candidates)} NPC candidate(s)")

    @staticmethod
    def _plausible_pos(p):
        for x in p:
            if not math.isfinite(x) or abs(x) > 1.0e6:
                return False
        if abs(p[0]) < 1e-3 and abs(p[1]) < 1e-3 and abs(p[2]) < 1e-3:
            return False
        return True

    # -- per-tick --------------------------------------------------------
    def tick(self):
        self.mem.poll()
        if self._reset_req:
            self._reset_req = False
            self.reset()
        if self._toggle_req:
            self._toggle_req = False
            self.toggle_fly()
        if self._summon_req:
            self._summon_req = False
            self.summon_npc()
        if not self.fly:
            self.last_t = time.monotonic()
            return

        now = time.monotonic()
        dt = now - self.last_t
        self.last_t = now
        if dt < 0 or dt > 0.25:
            dt = 1.0 / TICK_HZ

        try:
            _, y, _ = self.read_pos()
        except OSError:
            return
        if self.altitude is None:
            self.altitude = y

        up, down = self.up, self.down
        if up:
            self.altitude += RISE_SPEED * dt
        if down:
            self.altitude -= RISE_SPEED * dt
        if not up and not down and y > self.altitude:
            self.altitude = y

        try:
            if up or down or y < self.altitude - SNAP_EPS:
                self.write_y(self.altitude)
        except OSError:
            pass

    # -- helpers ---------------------------------------------------------
    def read_pos(self):
        return struct.unpack("<3f", self.mem.read(self.addr + OFF_POS, 12))

    def write_y(self, y):
        raw = struct.pack("<f", y)
        self.mem.write(self.addr + OFF_POS_Y, raw)
        self.mem.write(self.addr + OFF_POS_DUP_Y, raw)

    @property
    def up(self):
        return self.ev_up or self.kb_up

    @property
    def down(self):
        return self.ev_down or self.kb_down

    # -- state -----------------------------------------------------------
    def toggle_fly(self):
        if not self.fly:
            try:
                _, y, _ = self.read_pos()
            except OSError:
                self.log("[-] lost character; not enabling flight")
                return
            self.altitude = y
        self.fly = not self.fly
        if not self.fly:
            self.altitude = None
        self.log(f"[+] FLY: {'ON' if self.fly else 'OFF'}")

    def reset(self):
        self.fly = False
        self.altitude = None
        self.kb_up = self.kb_down = False
        self.log("[+] reset (normal gravity restored)")

    # -- per-tick --------------------------------------------------------
    def tick(self):
        self.mem.poll()
        if self._reset_req:
            self._reset_req = False
            self.reset()
        if self._toggle_req:
            self._toggle_req = False
            self.toggle_fly()
        if not self.fly:
            self.last_t = time.monotonic()
            return

        now = time.monotonic()
        dt = now - self.last_t
        self.last_t = now
        if dt < 0 or dt > 0.25:
            dt = 1.0 / TICK_HZ

        try:
            _, y, _ = self.read_pos()
        except OSError:
            return
        if self.altitude is None:
            self.altitude = y

        up, down = self.up, self.down
        if up:
            self.altitude += RISE_SPEED * dt
        if down:
            self.altitude -= RISE_SPEED * dt
        # Allow jumping / being pushed upward to count as the new hover height.
        if not up and not down and y > self.altitude:
            self.altitude = y

        try:
            if up or down or y < self.altitude - SNAP_EPS:
                self.write_y(self.altitude)
        except OSError:
            pass


# ── input ────────────────────────────────────────────────────────────────
class EvdevWatcher(threading.Thread):
    """Reads keyboard events from /dev/input/event* without grabbing devices,
    so the game still receives the same keys."""
    def __init__(self, tr, log=print):
        super().__init__(daemon=True)
        self.tr = tr
        self.log = log
        self.fds = []
        self.stop = False

    def _open(self):
        for path in sorted(glob.glob("/dev/input/event*")):
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                self.fds.append(fd)
            except OSError:
                pass
        if not self.fds:
            self.log("[i] no readable /dev/input/event* - using terminal keys only")
        return bool(self.fds)

    @staticmethod
    def _handle(tr, code, value):
        if code == KEY_SPACE:
            tr.ev_up = value != 0
        elif code in (KEY_LEFTSHIFT, KEY_RIGHTSHIFT, KEY_LEFTCTRL, KEY_RIGHTCTRL):
            tr.ev_down = value != 0
        elif code == KEY_F8 and value == 1:
            tr._toggle_req = True
        elif code == KEY_F9 and value == 1:
            tr._summon_req = True
        elif code == KEY_F10 and value == 1:
            tr._reset_req = True

    def run(self):
        if not self._open():
            return
        fmt = "<qqHHi"
        size = struct.calcsize(fmt)
        while not self.stop and self.tr.running:
            try:
                ready, _, _ = select.select(self.fds, [], [], 0.2)
            except OSError:
                break
            for fd in ready:
                try:
                    data = os.read(fd, size * 64)
                except OSError:
                    continue
                for i in range(0, len(data) - size + 1, size):
                    try:
                        _sec, _usec, typ, code, value = struct.unpack_from(fmt, data, i)
                    except struct.error:
                        break
                    if typ == EV_KEY:
                        self._handle(self.tr, code, value)

    def close(self):
        self.stop = True
        for fd in self.fds:
            try:
                os.close(fd)
            except OSError:
                pass
        self.fds.clear()


def kb_loop(tr):
    fd = sys.stdin.fileno()
    try:
        old = termios.tcgetattr(fd)
    except termios.error:
        return
    try:
        tty.setcbreak(fd)
        while tr.running:
            c = sys.stdin.read(1)
            if not c:
                break
            if c in ("f", "F"):
                tr._toggle_req = True
            elif c in ("u", "U"):
                tr.kb_up = not tr.kb_up
                tr.log(f"[+] ascend latch: {'ON' if tr.kb_up else 'OFF'}")
            elif c in ("j", "J"):
                tr.kb_down = not tr.kb_down
                tr.log(f"[+] descend latch: {'ON' if tr.kb_down else 'OFF'}")
            elif c in ("s", "S"):
                tr._summon_req = True
            elif c in ("r", "R"):
                tr._reset_req = True
            elif c in ("q", "Q"):
                tr.running = False
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


# ── main ─────────────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan-only", action="store_true", help="find the character and exit")
    ap.add_argument("--rescan", action="store_true", help="ignore the avatar cache")
    ap.add_argument("--pid", type=int, default=None)
    ap.add_argument("--no-evdev", action="store_true", help="disable global hotkeys")
    args = ap.parse_args()

    pid = args.pid or find_pid()
    if not pid:
        print("Game not running. Start Cube Creator X and load a world first.")
        return 1
    print(f"[+] target PID {pid}")

    try:
        mem = Memory(pid)
    except OSError as e:
        print(f"[-] cannot access memory: {e}")
        print("    Try running with sudo.")
        return 1

    tr = None
    watcher = None
    try:
        base = module_base(parse_maps(pid))
        print(f"[i] module base = 0x{base:x}")
        addr = discover_avatar(mem, base, rescan=args.rescan)
        if addr is None:
            print("[-] No active character found.")
            print("[i] Load a world (not the title screen) and run again.")
            return 2
        if args.scan_only:
            return 0

        tr = Trainer(mem, addr, base)
        if not args.no_evdev:
            watcher = EvdevWatcher(tr)
            watcher.start()
        threading.Thread(target=kb_loop, args=(tr,), daemon=True).start()

        print("[+] running.")
        print("    F8 = fly on/off   Space = up   Shift/Ctrl = down   F9 = summon NPC   F10 = off")
        print("    terminal: f=toggle  u/j=up/down latch  s=summon NPC  r=reset  q=quit")
        period = 1.0 / TICK_HZ
        next_t = time.monotonic()
        while tr.running:
            tr.tick()
            next_t += period
            sleep = next_t - time.monotonic()
            if sleep > 0:
                time.sleep(sleep)
            else:
                next_t = time.monotonic()
    except KeyboardInterrupt:
        pass
    finally:
        if tr is not None:
            try:
                tr.reset()
            except Exception:
                pass
        if watcher is not None:
            watcher.close()
        mem.close()
    print("\n[+] done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
