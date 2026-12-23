import json, time, tracemalloc
from calc import sum_of_squares

N = 200_000

start = time.perf_counter()
for _ in range(5):
    sum_of_squares(N)
elapsed = (time.perf_counter() - start) / 5 * 1000

tracemalloc.start()
sum_of_squares(N)
peak = tracemalloc.get_traced_memory()[1] / 1024
print(json.dumps({"time_ms": elapsed, "peak_kb": peak}))
