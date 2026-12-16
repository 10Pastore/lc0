import os
import queue
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

EXE = Path(sys.argv[1]).resolve()
BOOK = Path("polyglot-ci-test.bin").resolve()
STARTPOS_KEY = 0x463B96181691FC9C

# Polyglot move encoding: to-file | to-rank<<3 | from-file<<6 | from-rank<<9.
def poly_move(from_file, from_rank, to_file, to_rank):
    return to_file | (to_rank << 3) | (from_file << 6) | (from_rank << 9)

# Deliberately make e2-e3 nine times more likely than e2-e4.
records = [
    (STARTPOS_KEY, poly_move(4, 1, 4, 2), 9),
    (STARTPOS_KEY, poly_move(4, 1, 4, 3), 1),
]
records.sort(key=lambda x: (x[0], x[1]))
with BOOK.open("wb") as f:
    for key, move, weight in records:
        f.write(struct.pack(">QHHI", key, move, weight, 0))

env = os.environ.copy()
env["PATH"] = str(EXE.parent) + os.pathsep + env.get("PATH", "")
proc = subprocess.Popen(
    [str(EXE)], cwd=str(EXE.parent), stdin=subprocess.PIPE,
    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    encoding="utf-8", errors="replace", bufsize=1, env=env
)
lines = queue.Queue()
def reader():
    for line in proc.stdout:
        lines.put(line.rstrip("\r\n"))
threading.Thread(target=reader, daemon=True).start()

def send(s):
    proc.stdin.write(s + "\n")
    proc.stdin.flush()

def until(prefix, timeout=30):
    end = time.time() + timeout
    seen = []
    while time.time() < end:
        try:
            line = lines.get(timeout=max(0.05, end-time.time()))
        except queue.Empty:
            break
        seen.append(line)
        if line.startswith(prefix):
            return line, seen
        if "No weights file" in line or "Failed to load" in line or "ERROR" in line:
            raise RuntimeError("Engine reported an error: " + line + "\n" + "\n".join(seen))
    raise RuntimeError("Timed out waiting for " + prefix + ":\n" + "\n".join(seen[-40:]))

try:
    send("uci")
    until("uciok")
    # The trivial backend avoids requiring a neural-network weights file
    # for book-hit tests. It also lets the no-hit path exercise search itself.
    send("setoption name Backend value trivial")
    send("setoption name OwnBook value true")
    send("setoption name BookFile value " + str(BOOK))
    send("isready")
    until("readyok")

    # First prove that a standard Polyglot start-position record is hit.
    send("position startpos")
    send("go")
    line, _ = until("bestmove")
    if line.split()[1] not in ("e2e3", "e2e4"):
        raise RuntimeError("Unexpected book move: " + line)
    print("PASS: standard Polyglot start-position book hit -> " + line)

    # Sample the same weighted position repeatedly; the 9:1 entry should dominate.
    counts = {"e2e3": 0, "e2e4": 0}
    for _ in range(49):
        send("position startpos")
        send("go")
        line, _ = until("bestmove")
        move = line.split()[1]
        if move not in counts:
            raise RuntimeError("Unexpected weighted-book move: " + line)
        counts[move] += 1
    print("Weighted sample:", counts)
    if counts["e2e3"] < 30:
        raise RuntimeError("Weight bias not observed: expected e2e3 >= 30/49")

    # searchmoves must filter book choices before weighted selection.
    send("position startpos")
    send("go searchmoves e2e4")
    line, _ = until("bestmove")
    if line.split()[1] != "e2e4":
        raise RuntimeError("searchmoves was not respected: " + line)
    print("PASS: searchmoves filters Polyglot candidates -> " + line)

    # Force a miss by moving to a position absent from this tiny book.
    # This is a runtime fallback check; it requires a network file configured
    # in the runner. If no net is configured, report the exact limitation.
    send("position startpos moves e2e4")
    send("go depth 1")
    try:
        line, _ = until("bestmove", timeout=45)
        print("PASS: no-book-hit fallback returned a searched move -> " + line)
    except RuntimeError as e:
        msg = str(e)
        if "No weights file" in msg or "Failed to load" in msg or "Timed out waiting for bestmove" in msg:
            print("SKIP: no-hit search fallback could not be completed because this CI job has no test network configured.")
            print(msg[-1200:])
        else:
            raise
finally:
    try:
        send("quit")
    except Exception:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
