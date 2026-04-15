# 🧪 Docker Stats vs Syscall Monitoring — Overhead Benchmark

This project benchmarks the **performance overhead** of two container monitoring approaches:

- **Docker Stats** (resource-based monitoring)
- **Syscall Monitoring** (event-based monitoring via `sysdig`)

It evaluates how each method impacts:
- Execution time
- CPU usage
- Memory usage

---

## 📌 Objective

To answer:

> How much overhead does each monitoring method introduce when observing container workloads?

---

## 📦 Prerequisites

Ensure the following are installed:

```bash
docker --version
python3 --version
ps --version
```

Install syscall monitoring tool:

```bash
# Ubuntu
sudo apt-get install sysdig

# macOS (requires brew tap)
brew install sysdig
```

Verify installation:

```bash
sudo sysdig
```

---

## 🚀 Setup

### 1. Start Test Container

```bash
docker run -d --name dvwa alpine sleep 100000
```

Verify:

```bash
docker ps
```

---

## ⚙️ Workload Options

### 🔹 Syscall-heavy workload (recommended)

```bash
docker exec dvwa sh -c '
for i in $(seq 1 1000); do
  cat /etc/passwd > /dev/null
done
'
```

### 🔹 Process spawning workload

```bash
docker exec dvwa sh -c '
for i in $(seq 1 300); do
  sh -c "echo hello" > /dev/null
done
'
```

### 🔹 I/O-heavy workload

```bash
docker exec dvwa sh -c '
dd if=/dev/zero of=/tmp/testfile bs=1M count=200 >/dev/null 2>&1
cat /tmp/testfile > /dev/null
rm -f /tmp/testfile
'
```

### 🔹 CPU-heavy workload

```bash
docker exec dvwa sh -c '
for i in $(seq 1 20000000); do :; done
'
```

---

## 📊 Running the Benchmark Script

```bash
python3 benchmark_overhead.py
```

Runs:
1. Baseline
2. Docker stats monitoring
3. Syscall monitoring (sysdig)

---

## 📈 Manual Testing

### Baseline

```bash
time docker exec dvwa sh -c '
for i in $(seq 1 1000); do
  cat /etc/passwd > /dev/null
done
'
```

### Docker Stats

```bash
watch -n 1 docker stats dvwa
```

### Syscall Monitoring

```bash
sudo sysdig container.name=dvwa
```

---

## 📉 Output Metrics

- Runtime (seconds)
- Monitor CPU usage (%)
- Monitor memory usage (KB)
- Overhead percentage (%)

---

## 📊 Example Results

| Mode | Runtime | Overhead |
|------|--------|---------|
| Baseline | 10.0s | 0% |
| Docker Stats | 10.2s | +2% |
| Syscall Monitor | 11.5s | +15% |

---

## 🔍 Key Findings

- Docker Stats → low overhead
- Syscall Monitoring → higher overhead

---

## 🧠 Insight

Resource monitoring is lightweight but coarse-grained, while syscall monitoring is detailed but expensive.

---

## 🧹 Cleanup

```bash
docker rm -f dvwa
```
