#!/usr/bin/env python3
import subprocess
import time
import csv
import statistics
import signal
import shutil
from pathlib import Path

# =========================================================
# CONFIG
# =========================================================

CONTAINER_NAME = "dvwa"

# Command to run INSIDE the container as the benchmark workload.
# Replace this with your real test workload.
WORKLOAD_CMD = r'''
sh -c '
for i in $(seq 1 500); do
  cat /etc/hosts > /dev/null
done
'
'''

TRIALS = 5
STATS_INTERVAL = 0.5          # seconds
WARMUP_SECONDS = 1.0
OUTPUT_CSV = "monitor_overhead_results.csv"

# Choose sysdig filter for your container
SYSDIG_FILTER = f"container.name={CONTAINER_NAME}"

# =========================================================
# HELPERS
# =========================================================

def check_binary(name: str) -> bool:
    return shutil.which(name) is not None


def now() -> float:
    return time.perf_counter()


def run_command(cmd, capture_output=True, text=True, check=False):
    return subprocess.run(
        cmd,
        capture_output=capture_output,
        text=text,
        check=check
    )


def start_process(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL):
    return subprocess.Popen(
        cmd,
        stdout=stdout,
        stderr=stderr,
        text=True,
        preexec_fn=None
    )


def docker_exec_workload(container_name: str, workload_cmd: str) -> float:
    """
    Runs the workload inside the container and returns runtime in seconds.
    """
    start = now()
    result = run_command(
        ["docker", "exec", container_name, "sh", "-lc", workload_cmd],
        capture_output=True,
        text=True
    )
    end = now()

    if result.returncode != 0:
        raise RuntimeError(
            f"Workload failed.\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )

    return end - start


def get_pid_rss_kb(pid: int) -> int:
    """
    Reads resident memory (RSS) from ps in KB.
    """
    result = run_command(
        ["ps", "-o", "rss=", "-p", str(pid)],
        capture_output=True,
        text=True
    )
    if result.returncode != 0 or not result.stdout.strip():
        return 0
    try:
        return int(result.stdout.strip())
    except ValueError:
        return 0


def get_pid_cpu_percent(pid: int) -> float:
    """
    Reads instantaneous CPU usage from ps.
    """
    result = run_command(
        ["ps", "-o", "%cpu=", "-p", str(pid)],
        capture_output=True,
        text=True
    )
    if result.returncode != 0 or not result.stdout.strip():
        return 0.0
    try:
        return float(result.stdout.strip())
    except ValueError:
        return 0.0


def safe_terminate(proc: subprocess.Popen):
    if proc is None:
        return
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=3)
        except Exception:
            pass


# =========================================================
# MONITOR STARTERS
# =========================================================

def start_docker_stats_monitor(container_name: str):
    """
    Starts docker stats in a loop so it keeps sampling.
    Returns (process, sampler_function).
    """
    cmd = [
        "sh", "-lc",
        f'while true; do docker stats --no-stream --format '
        f'"{{{{.CPUPerc}}}},{{{{.MemUsage}}}},{{{{.NetIO}}}},{{{{.BlockIO}}}},{{{{.PIDs}}}}" '
        f'{container_name}; sleep {STATS_INTERVAL}; done'
    ]
    proc = start_process(cmd)
    return proc


def start_sysdig_monitor(filter_expr: str):
    """
    Starts sysdig capturing events for the target container.
    Sends output to /dev/null so disk writes don't dominate.
    """
    cmd = ["sudo", "sysdig", filter_expr]
    proc = start_process(cmd)
    return proc


def sample_monitor_usage(proc: subprocess.Popen, duration_s: float, interval_s: float = 0.2):
    """
    Samples monitor CPU and RSS while workload is running.
    Returns average CPU%, max CPU%, average RSS KB, max RSS KB.
    """
    cpu_samples = []
    rss_samples = []

    deadline = time.time() + duration_s
    pid = proc.pid

    while time.time() < deadline:
        if proc.poll() is not None:
            break
        cpu_samples.append(get_pid_cpu_percent(pid))
        rss_samples.append(get_pid_rss_kb(pid))
        time.sleep(interval_s)

    avg_cpu = statistics.mean(cpu_samples) if cpu_samples else 0.0
    max_cpu = max(cpu_samples) if cpu_samples else 0.0
    avg_rss = statistics.mean(rss_samples) if rss_samples else 0.0
    max_rss = max(rss_samples) if rss_samples else 0.0

    return avg_cpu, max_cpu, avg_rss, max_rss


# =========================================================
# BENCHMARK MODES
# =========================================================

def run_baseline_trial():
    runtime = docker_exec_workload(CONTAINER_NAME, WORKLOAD_CMD)
    return {
        "mode": "baseline",
        "runtime_s": runtime,
        "monitor_avg_cpu": 0.0,
        "monitor_max_cpu": 0.0,
        "monitor_avg_rss_kb": 0.0,
        "monitor_max_rss_kb": 0.0
    }


def run_docker_stats_trial():
    proc = None
    try:
        proc = start_docker_stats_monitor(CONTAINER_NAME)
        time.sleep(WARMUP_SECONDS)

        start = now()
        result = run_command(
            ["docker", "exec", CONTAINER_NAME, "sh", "-lc", WORKLOAD_CMD],
            capture_output=True,
            text=True
        )
        end = now()

        if result.returncode != 0:
            raise RuntimeError(
                f"Workload failed under docker_stats.\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
            )

        runtime = end - start
        avg_cpu, max_cpu, avg_rss, max_rss = sample_monitor_usage(
            proc, duration_s=runtime, interval_s=0.2
        )

        return {
            "mode": "docker_stats",
            "runtime_s": runtime,
            "monitor_avg_cpu": avg_cpu,
            "monitor_max_cpu": max_cpu,
            "monitor_avg_rss_kb": avg_rss,
            "monitor_max_rss_kb": max_rss
        }
    finally:
        safe_terminate(proc)


def run_syscall_trial():
    proc = None
    try:
        proc = start_sysdig_monitor(SYSDIG_FILTER)
        time.sleep(WARMUP_SECONDS)

        start = now()
        result = run_command(
            ["docker", "exec", CONTAINER_NAME, "sh", "-lc", WORKLOAD_CMD],
            capture_output=True,
            text=True
        )
        end = now()

        if result.returncode != 0:
            raise RuntimeError(
                f"Workload failed under syscall_monitor.\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
            )

        runtime = end - start
        avg_cpu, max_cpu, avg_rss, max_rss = sample_monitor_usage(
            proc, duration_s=runtime, interval_s=0.2
        )

        return {
            "mode": "syscall_monitor",
            "runtime_s": runtime,
            "monitor_avg_cpu": avg_cpu,
            "monitor_max_cpu": max_cpu,
            "monitor_avg_rss_kb": avg_rss,
            "monitor_max_rss_kb": max_rss
        }
    finally:
        safe_terminate(proc)


# =========================================================
# REPORTING
# =========================================================

def summarize(results):
    by_mode = {}
    for row in results:
        by_mode.setdefault(row["mode"], []).append(row)

    summary = {}
    for mode, rows in by_mode.items():
        runtimes = [r["runtime_s"] for r in rows]
        avg_cpus = [r["monitor_avg_cpu"] for r in rows]
        max_cpus = [r["monitor_max_cpu"] for r in rows]
        avg_rsss = [r["monitor_avg_rss_kb"] for r in rows]
        max_rsss = [r["monitor_max_rss_kb"] for r in rows]

        summary[mode] = {
            "avg_runtime_s": statistics.mean(runtimes),
            "stdev_runtime_s": statistics.stdev(runtimes) if len(runtimes) > 1 else 0.0,
            "avg_monitor_cpu": statistics.mean(avg_cpus),
            "avg_monitor_max_cpu": statistics.mean(max_cpus),
            "avg_monitor_rss_kb": statistics.mean(avg_rsss),
            "avg_monitor_max_rss_kb": statistics.mean(max_rsss),
            "trials": len(rows),
        }

    baseline = summary.get("baseline", {}).get("avg_runtime_s", None)
    if baseline:
        for mode in summary:
            if mode == "baseline":
                summary[mode]["runtime_overhead_pct"] = 0.0
            else:
                summary[mode]["runtime_overhead_pct"] = (
                    (summary[mode]["avg_runtime_s"] - baseline) / baseline
                ) * 100.0

    return summary


def print_summary(summary):
    print("\n=== SUMMARY ===")
    for mode, stats in summary.items():
        print(f"\nMode: {mode}")
        print(f"  Trials:                  {stats['trials']}")
        print(f"  Avg runtime (s):         {stats['avg_runtime_s']:.4f}")
        print(f"  Runtime stdev (s):       {stats['stdev_runtime_s']:.4f}")
        print(f"  Avg monitor CPU (%):     {stats['avg_monitor_cpu']:.2f}")
        print(f"  Avg monitor max CPU (%): {stats['avg_monitor_max_cpu']:.2f}")
        print(f"  Avg monitor RSS (KB):    {stats['avg_monitor_rss_kb']:.2f}")
        print(f"  Avg max RSS (KB):        {stats['avg_monitor_max_rss_kb']:.2f}")
        print(f"  Runtime overhead (%):    {stats.get('runtime_overhead_pct', 0.0):.2f}")


def write_csv(results, output_csv):
    fieldnames = [
        "mode",
        "runtime_s",
        "monitor_avg_cpu",
        "monitor_max_cpu",
        "monitor_avg_rss_kb",
        "monitor_max_rss_kb",
    ]
    with open(output_csv, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in results:
            writer.writerow(row)


# =========================================================
# MAIN
# =========================================================

def main():
    if not check_binary("docker"):
        raise SystemExit("docker not found in PATH")

    if not check_binary("ps"):
        raise SystemExit("ps not found in PATH")

    if not check_binary("sysdig"):
        print("Warning: sysdig not found. syscall_monitor mode will fail unless installed.")

    print(f"Container: {CONTAINER_NAME}")
    print(f"Trials per mode: {TRIALS}")
    print(f"Workload:\n{WORKLOAD_CMD}\n")

    results = []

    # baseline
    for i in range(TRIALS):
        print(f"[baseline] trial {i+1}/{TRIALS}")
        results.append(run_baseline_trial())

    # docker stats
    for i in range(TRIALS):
        print(f"[docker_stats] trial {i+1}/{TRIALS}")
        results.append(run_docker_stats_trial())

    # syscall monitor
    for i in range(TRIALS):
        print(f"[syscall_monitor] trial {i+1}/{TRIALS}")
        results.append(run_syscall_trial())

    write_csv(results, OUTPUT_CSV)
    summary = summarize(results)
    print_summary(summary)

    print(f"\nRaw results written to: {Path(OUTPUT_CSV).resolve()}")


if __name__ == "__main__":
    main()