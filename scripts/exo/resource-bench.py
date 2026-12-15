#!/usr/bin/env python3
"""ExO idle-resource bench for opencode-exo (issue: exo-orb#83).

Spawns the TUI (or `--standalone` TUI) under a pty with fully isolated
HOME/XDG dirs, settles 10s, then samples CPU% and PSS once per second for
50s. Reports median/p95 CPU (% of one logical core) and median/max PSS.

Usage:
    python3 scripts/exo/resource-bench.py <opencode-binary> [--standalone] [--label NAME]

Exit code 0 always (measurement tool); parse the printed line for gates.
Targets (exo-orb#83): idle CPU median <2% of one core, p95 <5% after settling.
"""
import os, sys, pty, time, subprocess, signal, fcntl, termios, struct, select, statistics, tempfile, shutil

CLK = os.sysconf('SC_CLK_TCK')


def proc_cpu(pid):
    try:
        s = open(f'/proc/{pid}/stat').read().split()
        return (int(s[13]) + int(s[14])) / CLK
    except Exception:
        return None


def proc_pss_mb(pid):
    try:
        for line in open(f'/proc/{pid}/smaps_rollup'):
            if line.startswith('Pss:'):
                return int(line.split()[1]) // 1024
    except Exception:
        return None


def main():
    binary = sys.argv[1]
    extra = [a for a in sys.argv[2:] if a == '--standalone']
    label = ' '.join(a for a in sys.argv[2:] if a != '--standalone') or os.path.basename(binary)
    base = tempfile.mkdtemp(prefix='opencode-exo-bench-')
    for d in ['data', 'config', 'cache', 'home', 'state', 'work']:
        os.makedirs(f'{base}/{d}', exist_ok=True)
    env = dict(os.environ)
    env.update(HOME=f'{base}/home', XDG_DATA_HOME=f'{base}/data', XDG_CONFIG_HOME=f'{base}/config',
               XDG_CACHE_HOME=f'{base}/cache', XDG_STATE_HOME=f'{base}/state',
               TERM='xterm-256color', OPENCODE_DISABLE_AUTOUPDATE='1')
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 40, 120, 0, 0))
    p = subprocess.Popen([binary] + extra, cwd=f'{base}/work', env=env,
                         stdin=slave, stdout=slave, stderr=slave,
                         start_new_session=True, close_fds=True)
    os.close(slave)

    def drain(secs):
        end = time.time() + secs
        while time.time() < end:
            r, _, _ = select.select([master], [], [], 0.25)
            if r:
                try:
                    os.read(master, 65536)
                except OSError:
                    break

    try:
        drain(10)  # settle
        cpu_s, pss_s = [], []
        prev, pt = proc_cpu(p.pid), time.time()
        for _ in range(50):
            drain(1)
            now, t = proc_cpu(p.pid), time.time()
            if now is not None and prev is not None:
                cpu_s.append((now - prev) / (t - pt) * 100)
            prev, pt = now, t
            v = proc_pss_mb(p.pid)
            if v is not None:
                pss_s.append(v)
    finally:
        drain(1)
        if p.poll() is None:
            try:
                os.write(master, b'\x03')
            except Exception:
                pass
            drain(2)
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except Exception:
                pass
            drain(2)
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except Exception:
                pass
        p.wait(timeout=10)
        os.close(master)
        shutil.rmtree(base, ignore_errors=True)
    srt = sorted(cpu_s)
    print(f'{label}: CPU% median={statistics.median(cpu_s):.2f} '
          f'p95={srt[int(len(srt) * 0.95)]:.2f} max={max(cpu_s):.2f} | '
          f'PSS MB median={statistics.median(pss_s):.0f} max={max(pss_s):.0f}')


if __name__ == '__main__':
    main()
