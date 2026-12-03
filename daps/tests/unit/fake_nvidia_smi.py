"""Stand-in for `nvidia-smi --query-gpu=timestamp,power.draw,memory.used ... -lms N` (synthetic values)."""
import sys
import time

period = int(sys.argv[sys.argv.index("-lms") + 1]) / 1000 if "-lms" in sys.argv else 0.01
watts = float(sys.argv[sys.argv.index("--watts") + 1]) if "--watts" in sys.argv else 100.0
mem = sys.argv[sys.argv.index("--mem") + 1] if "--mem" in sys.argv else "2048"
while True:
    print(f"2026/11/30 00:00:00.000, {watts:.2f}, {mem}", flush=True)
    time.sleep(period)
