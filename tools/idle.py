"""Count context switches while the proxy has no work. Linux reports voluntary
switches per thread, Darwin reports all switches for the process (pti_csw)."""
import ctypes, os, pathlib, re, resource, struct, subprocess, sys, time
import owner


def switches(pid):
    if sys.platform == "darwin":
        buf = ctypes.create_string_buffer(96)  # PROC_PIDTASKINFO, struct proc_taskinfo
        if ctypes.CDLL(None).proc_pidinfo(pid, 4, 0, buf, len(buf)) != len(buf):
            raise OSError("cannot read task counters")
        return struct.unpack_from("I", buf.raw, 80)[0]
    total = 0
    for task in pathlib.Path(f"/proc/{pid}/task").iterdir():
        try:
            total += int(re.search(r"^voluntary_ctxt_switches:\s+(\d+)", (task / "status").read_text(), re.M)[1])
        except FileNotFoundError:
            pass  # the thread exited
    return total


def rate(p):
    time.sleep(1)
    before, start = switches(p.proc.pid), time.monotonic()
    time.sleep(4)
    return (switches(p.proc.pid) - before) / (time.monotonic() - start)


def on_a_full_disk(p):
    """Starts it so that it can make files and put nothing in them. Answers where its log comes out."""
    out, log = os.pipe()
    # Python ignores the signal that comes with the refusal, and so does what it starts.
    p.proc = subprocess.Popen([owner.BIN, "--local-model", "--config", p.config], cwd=p.dir, env=p.env(), stdout=log, stderr=log, restore_signals=False,
                              preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (0, resource.RLIM_INFINITY)))
    os.close(log)
    return out


if __name__ == "__main__":
    with owner.proxy(more="routing: {cooldown: {save-cooldown-status: true}}\n") as p:
        idle = rate(p)
        print(f"{idle:.1f} context switches per second while idle")
        p.stop()
        (p.dir / "auth/blood-cooldowns.state").unlink()
        out = on_a_full_disk(p)
        full = rate(p)
        refused = b"the cooldowns couldn't be saved" in os.read(out, 65536)
        print(f"{full:.1f} while the disk refuses what it wants to save" if refused else "the disk refused nothing, so that says nothing")
        sys.exit(idle > 30 or full > 30 or not refused)
