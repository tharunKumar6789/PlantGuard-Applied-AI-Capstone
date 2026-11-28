"""M8 phase C: persistent sequence numbers for API records (src/capstone/api/sequence.py).

Offline; every file is under pytest's temporary directory. What is proven: numbers start above every fixture and
evaluation range, are never handed out twice - across restarts, threads and separate processes - and a missing,
damaged or exhausted counter is handled without ever resetting it."""

import json
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from capstone.api import sequence as sq

ROOT = Path(__file__).resolve().parents[2]


def test_numbers_start_above_the_evaluation_and_fixture_ranges_and_increase_by_one(tmp_path):
    allocator = sq.SequenceAllocator(tmp_path)
    assert allocator.last() is None and not allocator.path.exists()  # reading creates nothing
    assert [allocator.next() for _ in range(3)] == [98001, 98002, 98003]
    assert allocator.last() == 98003 and allocator.path == tmp_path / "api" / "sequence.sqlite3"
    assert sq.FIRST > 97000 + 200  # the M8 evaluation uses 97001 to 97200 at most (200 cases)


def test_a_number_is_never_reused_after_a_restart(tmp_path):
    first = sq.SequenceAllocator(tmp_path)
    used = [first.next() for _ in range(5)]
    again = sq.SequenceAllocator(tmp_path)  # a new process would build a new allocator on the same folder
    assert again.next() == used[-1] + 1 and again.last() == used[-1] + 1


def test_concurrent_threads_never_get_the_same_number(tmp_path):
    allocators = [sq.SequenceAllocator(tmp_path) for _ in range(4)]  # several objects, as several workers would have
    got: list[int] = []
    lock = threading.Lock()
    barrier = threading.Barrier(16)

    def work(index):
        barrier.wait()
        for _ in range(10):
            number = allocators[index % 4].next()
            with lock:
                got.append(number)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(got) == 160 and len(set(got)) == 160 and sorted(got) == list(range(98001, 98161))


def test_concurrent_processes_never_get_the_same_number(tmp_path):
    worker = ("import json, sys, time\nfrom pathlib import Path\nfrom capstone.api.sequence import SequenceAllocator\n"
              "folder = Path(sys.argv[1])\nwhile not (folder / 'go').exists(): time.sleep(0.005)\n"
              "a = SequenceAllocator(folder)\nprint(json.dumps([a.next() for _ in range(15)]))\n")
    processes = [subprocess.Popen([sys.executable, "-c", worker, str(tmp_path)], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, cwd=ROOT) for _ in range(5)]
    (tmp_path / "go").write_text("go", encoding="utf-8")
    numbers = []
    for process in processes:
        out, err = process.communicate(timeout=120)
        assert process.returncode == 0, err[-2000:]
        numbers += json.loads(out.strip().splitlines()[-1])
    assert len(numbers) == 75 and len(set(numbers)) == 75 and sorted(numbers) == list(range(98001, 98076))


def test_a_missing_counter_starts_after_the_records_already_in_the_state_folder(tmp_path):
    allocator = sq.SequenceAllocator(tmp_path, existing_numbers=lambda: [98010, 98004, 97001, 50, 100_000])
    assert allocator.next() == 98011  # numbers outside the API range are ignored
    assert sq.SequenceAllocator(tmp_path, existing_numbers=lambda: [99_000]).next() == 98012  # asked only once


@pytest.mark.parametrize("damage", ["garbage", "other_table", "no_row", "out_of_range", "text_value"])
def test_a_damaged_counter_is_refused_and_never_reset(tmp_path, damage):
    allocator = sq.SequenceAllocator(tmp_path)
    allocator.next()
    path = allocator.path
    if damage == "garbage":
        path.write_bytes(b"this is not a database at all" * 20)
    else:
        conn = sqlite3.connect(path)
        if damage == "other_table":
            conn.execute("CREATE TABLE something_else (x INTEGER)")
        elif damage == "no_row":
            conn.execute("DELETE FROM api_sequence")
        elif damage == "out_of_range":
            conn.execute("DROP TABLE api_sequence")
            conn.execute("CREATE TABLE api_sequence (id INTEGER PRIMARY KEY, last INTEGER)")
            conn.execute("INSERT INTO api_sequence VALUES (1, 5)")
        else:
            conn.execute("DROP TABLE api_sequence")
            conn.execute("CREATE TABLE api_sequence (id INTEGER PRIMARY KEY, last)")
            conn.execute("INSERT INTO api_sequence VALUES (1, 'many')")
        conn.commit()
        conn.close()
    before = path.read_bytes()
    with pytest.raises(sq.SequenceUnavailable):
        allocator.next()
    with pytest.raises(sq.SequenceUnavailable):
        sq.SequenceAllocator(tmp_path).next()
    assert path.read_bytes() == before  # never repaired, never reset
    assert allocator.last() is None or damage == "other_table"


def test_an_empty_existing_file_is_refused_and_the_range_has_an_end(tmp_path):
    allocator = sq.SequenceAllocator(tmp_path)
    allocator.path.parent.mkdir(parents=True)
    sqlite3.connect(allocator.path).close()  # a file exists, but it holds no counter
    with pytest.raises(sq.SequenceUnavailable, match="holds no counter"):
        allocator.next()
    other = sq.SequenceAllocator(tmp_path / "b")
    other.next()
    conn = sqlite3.connect(other.path)
    conn.execute("UPDATE api_sequence SET last = ?", (sq.LAST,))
    conn.commit()
    conn.close()
    with pytest.raises(sq.SequenceUnavailable, match="have been used"):
        other.next()
    with pytest.raises(sqlite3.IntegrityError):  # the table itself refuses a value outside the range
        conn = sqlite3.connect(other.path)
        try:
            conn.execute("UPDATE api_sequence SET last = ?", (sq.LAST + 1,))
        finally:
            conn.close()
