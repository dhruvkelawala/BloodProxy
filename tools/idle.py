"""Count context switches while the proxy has no work. Linux reports voluntary
switches per thread, Darwin reports all switches for the process (pti_csw)."""
import ctypes, pathlib, re, struct, sys, time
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


if __name__ == "__main__":
    with owner.proxy() as p:
        time.sleep(1)
        before, start = switches(p.proc.pid), time.monotonic()
        time.sleep(4)
        rate = (switches(p.proc.pid) - before) / (time.monotonic() - start)
        print(f"{rate:.1f} context switches per second while idle")
        sys.exit(rate > 30)
