"""Test der Prioritaetsschlange -- ohne GPU, ohne Modell, ohne Server.

    python3 server/test_priority.py

Die Klasse wird aus asr_server.py herausgeschnitten und einzeln ausgefuehrt,
damit der Test nicht faster_whisper importieren muss.
"""
import ast
import contextlib
import threading
import time
from pathlib import Path

src = Path(__file__).with_name("asr_server.py").read_text(encoding="utf-8")
node = next(n for n in ast.parse(src).body
            if isinstance(n, ast.ClassDef) and n.name == "PriorityLock")
_g = {"threading": threading, "time": time,
      "contextmanager": contextlib.contextmanager, "INTERACTIVE": 0}
exec(compile(ast.Module([node], []), "<PriorityLock>", "exec"), _g)
PriorityLock = _g["PriorityLock"]


def run(lock, plan, hold=0.05):
    """[plan] ist eine Liste (Name, Prioritaet, Start nach x s). Liefert die
    Reihenfolge, in der die Threads tatsaechlich drankamen."""
    order, threads = [], []

    def work(name, prio, delay):
        time.sleep(delay)
        with lock.slot(prio):
            order.append(name)
            time.sleep(hold)

    for name, prio, delay in plan:
        t = threading.Thread(target=work, args=(name, prio, delay))
        t.start()
        threads.append(t)
        if not order and delay == 0.0:
            time.sleep(0.02)      # dem ersten Zeit geben, den Platz zu belegen
    for t in threads:
        t.join()
    return order


def test_dringendes_ueberholt():
    order = run(PriorityLock(), [
        ("laeuft", 1, 0.0), ("batch-a", 1, 0.0), ("batch-b", 1, 0.005),
        ("tastatur", 0, 0.010), ("batch-c", 1, 0.015),
    ])
    # tastatur kommt als vierter an und ist trotzdem als erster dran.
    assert order == ["laeuft", "tastatur", "batch-a", "batch-b", "batch-c"], order


def test_gleiche_prioritaet_bleibt_fifo():
    order = run(PriorityLock(), [("erst", 0, 0.0)]
                + [(f"n{i}", 0, i * 0.005) for i in range(4)])
    assert order == ["erst", "n0", "n1", "n2", "n3"], order


def test_wartezeit_holt_auf():
    lock = PriorityLock(aging_s=0.1)
    order, threads = [], []

    def work(name, prio, delay):
        time.sleep(delay)
        with lock.slot(prio):
            order.append(name)
            time.sleep(0.05)

    for name, prio, delay in [("laeuft", 0, 0.0), ("batch-alt", 1, 0.02)]:
        t = threading.Thread(target=work, args=(name, prio, delay))
        t.start()
        threads.append(t)
    time.sleep(0.25)              # batch-alt altert um mehr als eine Stufe
    t = threading.Thread(target=work, args=("tastatur-neu", 0, 0.0))
    t.start()
    threads.append(t)
    for t in threads:
        t.join()
    # Ohne Alterung stuende der Stapeljob hier hinten -- und bei stetigem
    # Nachschub fuer immer.
    assert order == ["laeuft", "batch-alt", "tastatur-neu"], order


def test_kein_platz_geht_unter_last_verloren():
    lock, done = PriorityLock(), []

    def hammer(i):
        with lock.slot(i % 2):
            done.append(i)

    ts = [threading.Thread(target=hammer, args=(i,)) for i in range(200)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(done) == 200, len(done)
    assert lock.depth() == 0, lock.depth()


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            t0 = time.perf_counter()
            fn()
            print(f"ok  {name}  ({time.perf_counter() - t0:.2f}s)")
