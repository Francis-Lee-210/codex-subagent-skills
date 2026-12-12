"""Create the ten synthetic inputs in a new temporary directory and verify their hashes."""
import csv
import hashlib
import json
from pathlib import Path
from tempfile import mkdtemp

root = Path(mkdtemp(prefix="token-comparison-"))
inspect = root / "inspect"
repair = root / "repair"
inspect.mkdir()
repair.mkdir()
(inspect / "policy.json").write_text('{"region":"north","min_priority":2}\n', encoding="utf-8", newline="\n")
(inspect / "jobs.csv").write_text(
    "id,region,priority,ready\nJ3,north,2,yes\nJ1,north,3,yes\n"
    "J2,south,4,yes\nJ4,north,3,no\nJ5,north,1,yes\n", encoding="utf-8", newline="\n")
(repair / "queue_ops.py").write_text(
    "def unique_ready(rows):\n    return sorted({name for name, ready in rows if ready})\n",
    encoding="utf-8", newline="\n")
(repair / "test_queue_ops.py").write_text(
    """import unittest
from queue_ops import unique_ready

class QueueTests(unittest.TestCase):
    def test_first_ready_order(self):
        rows = [('z', False), ('b', True), ('z', True), ('a', True), ('b', True)]
        self.assertEqual(unique_ready(rows), ['b', 'z', 'a'])

    def test_none_ready(self):
        self.assertEqual(unique_ready([('a', False)]), [])
""", encoding="utf-8", newline="\n")
batch = root / "batch"
batch.mkdir()
for part in range(6):
    with (batch / f"jobs-{part}.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["id", "region", "ready", "units"])
        for n in range(part * 240, (part + 1) * 240):
            code = hashlib.sha256(str(n).encode()).digest()
            writer.writerow([f"J{(n * 37) % 1200:04}", ("north", "south", "west")[code[0] % 3],
                             ("no", "yes")[code[1] % 2], 1 + code[2] % 99])
report = json.loads(Path(__file__).with_name("results.json").read_text(encoding="utf-8"))
for name, task in report["tasks"].items():
    files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (root / name).iterdir()}
    if files != task["files_sha256"] or hashlib.sha256(task["prompt"].encode()).hexdigest() != task["prompt_sha256"]:
        raise SystemExit(f"Input mismatch in {name} under {root}")
print(root)
