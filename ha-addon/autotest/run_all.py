"""ONE command for the whole automated check of the Radar Zone Learner.

    python run_all.py                    # unit tests + replay smoke profile (+ live_check when RZL_MQTT_HOST is set)
    python run_all.py --linux            # also the unit tests in WSL
    python run_all.py --active           # also the simulated-node test (needs the sim prefix, see README.md)

Steps: (a) the add-on's unit tests, (b) the replay smoke profile (``p6smoke``, plus a field profile when the replay suite has one),
(c) live_check.py (read-only, only when RZL_MQTT_HOST is set), (d) sim_test.py (only with --active). Writes
``out/run_report_<UTC stamp>.txt`` and ``.json``, prints a short summary and exits 1 when anything failed (2: usage error).
The MQTT credentials are read from the environment only (RZL_MQTT_HOST, RZL_MQTT_PORT, RZL_MQTT_USER, RZL_MQTT_PASSWORD).
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))      # python -I drops the script folder from sys.path
import common
from common import FAIL, PASS, SKIP, Report

ADDON = common.ADDON_DIR
UNIT_CMD = ["-I", "-B", "-m", "unittest", "discover", "-s", "tests", "-t", "."]


def parse_unittest(text: str) -> dict:
    """Counts from the end of a unittest run: ran, failures, errors, skipped, ok."""
    ran = re.findall(r"^Ran (\d+) tests? in ", text, re.M)
    res = {"ran": int(ran[-1]) if ran else None, "failures": 0, "errors": 0, "skipped": 0, "ok": False}
    tail = text.strip().splitlines()[-3:] if text.strip() else []
    last = tail[-1] if tail else ""
    for key, name in (("failures", "failures"), ("errors", "errors"), ("skipped", "skipped")):
        m = re.search(name + r"=(\d+)", last)
        if m:
            res[key] = int(m.group(1))
    res["ok"] = last.startswith("OK")
    return res


def failing_tests(text: str, limit: int = 8) -> list:
    return re.findall(r"^(?:FAIL|ERROR): (.+)$", text, re.M)[:limit]


def run_unit(report: Report, name: str, cmd: list, log: Path, cwd: Path, timeout: float) -> None:
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout, encoding="utf-8",
                           errors="replace")
    except FileNotFoundError as exc:
        report.skipped(name, "cannot start: %s" % exc)
        return
    except subprocess.TimeoutExpired:
        report.failed(name, "timed out after %.0f s" % timeout)
        return
    text = (p.stdout or "") + "\n" + (p.stderr or "")
    log.write_text(text, encoding="utf-8", newline="\n")
    res = parse_unittest(text)
    if res["ran"] is None:
        report.failed(name, "no 'Ran N tests' line (exit %d); log %s" % (p.returncode, log.name))
        return
    detail = "%d run, %d failures, %d errors, %d skipped in %.0f s; log %s" % (
        res["ran"], res["failures"], res["errors"], res["skipped"], time.time() - t0, log.name)
    bad = failing_tests(text)
    if bad:
        detail += "; " + "; ".join(bad)
    report.add(name, PASS if p.returncode == 0 and res["ok"] else FAIL, detail, "%d tests" % res["ran"])


def wsl_path(p: Path) -> str:
    drive, rest = os.path.splitdrive(str(p))
    if drive:
        return "/mnt/%s%s" % (drive[0].lower(), rest.replace("\\", "/"))
    return str(p).replace("\\", "/")


def have_wsl() -> bool:
    if not shutil.which("wsl"):
        return False
    try:
        return subprocess.run(["wsl", "-e", "bash", "-lc", "command -v python3"], capture_output=True, timeout=60).returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def replay_profiles() -> list:
    """The profiles of the replay suite, read in a separate interpreter (read-only)."""
    code = ("import sys; sys.path.insert(0, %r); from replay import jobs; print(' '.join(sorted(jobs.PROFILES)))" % str(ADDON))
    try:
        p = subprocess.run([sys.executable, "-I", "-B", "-c", code], capture_output=True, text=True, timeout=120, cwd=str(ADDON))
    except (OSError, subprocess.TimeoutExpired):
        return []
    return p.stdout.split() if p.returncode == 0 else []


def run_replay(report: Report, out: Path, stamp: str, workers: int, extra: list, timeout: float) -> None:
    profiles = replay_profiles()
    if "p6smoke" not in profiles:
        report.skipped("replay smoke profile p6smoke", "the replay suite has no profile p6smoke (%s)" % (
            "profiles: " + ", ".join(profiles) if profiles else "it could not be read"))
        return
    wanted = ["p6smoke"] + [p for p in profiles if "field" in p and "smoke" in p and p not in extra] + list(extra)
    for prof in dict.fromkeys(wanted):
        if prof not in profiles:
            report.skipped("replay profile %s" % prof, "not in the replay suite")
            continue
        dest = out / ("replay_%s_%s" % (prof, stamp))
        t0 = time.time()
        try:
            p = subprocess.run([sys.executable, "-I", "-B", "replay/run_replay.py", "--profile", prof, "--out", str(dest),
                                "--workers", str(workers)], cwd=str(ADDON), capture_output=True, text=True, timeout=timeout,
                               encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            report.failed("replay profile %s" % prof, "timed out after %.0f s" % timeout)
            continue
        log = out / ("replay_%s_%s.log" % (prof, stamp))
        log.write_text((p.stdout or "") + "\n" + (p.stderr or ""), encoding="utf-8", newline="\n")
        tail = [ln for ln in (p.stdout or "").strip().splitlines() if ln.strip()][-1:] or [""]
        report.add("replay profile %s" % prof, PASS if p.returncode == 0 else FAIL,
                   "exit %d in %.0f s; results in %s; %s" % (p.returncode, time.time() - t0, dest.name, tail[0][:160]))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="run_all.py", allow_abbrev=False, description=__doc__.split("\n\n")[0])
    ap.add_argument("--linux", action="store_true", help="also run the unit tests in WSL")
    ap.add_argument("--active", action="store_true", help="also run sim_test.py (the add-on's node_prefix must be the sim prefix)")
    ap.add_argument("--i-switched-the-prefix", action="store_true", help="passed on to sim_test.py")
    ap.add_argument("--prefix", default=common.REAL_PREFIX, help="the real node prefix, for live_check (default %(default)s)")
    ap.add_argument("--sim-prefix", default=common.SIM_PREFIX)
    ap.add_argument("--window", type=float, default=60.0, help="live_check observation window in seconds")
    ap.add_argument("--expect-version", default=None)
    ap.add_argument("--skip-unit", action="store_true")
    ap.add_argument("--skip-replay", action="store_true")
    ap.add_argument("--replay-profile", action="append", default=[], help="an extra replay profile (repeatable)")
    ap.add_argument("--replay-workers", type=int, default=2)
    ap.add_argument("--out", default=None, help="output folder (default autotest/out)")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return common.EXIT_USAGE if exc.code else 0
    conf = common.conf_from_env()
    if args.active and conf is None:
        print("usage error: --active needs RZL_MQTT_HOST (and the other RZL_MQTT_* variables) in your shell", file=sys.stderr)
        return common.EXIT_USAGE
    out = Path(args.out) if args.out else common.HERE / "out"
    out.mkdir(parents=True, exist_ok=True)
    stamp = common.utc_stamp()
    report = Report("run_all", {"app_version": common.app_version(), "python": sys.version.split()[0],
                                "platform": sys.platform, "mqtt": repr(conf) if conf else "not set"})

    # (a) unit tests
    if args.skip_unit:
        report.skipped("unit tests (this PC)", "--skip-unit")
    else:
        run_unit(report, "unit tests (%s)" % ("Windows" if sys.platform == "win32" else sys.platform),
                 [sys.executable] + UNIT_CMD, out / ("unit_%s.log" % stamp), ADDON, 3600)
    if args.linux:
        if args.skip_unit:
            report.skipped("unit tests (Linux, WSL)", "--skip-unit")
        elif not have_wsl():
            report.skipped("unit tests (Linux, WSL)", "WSL with python3 is not available")
        else:
            run_unit(report, "unit tests (Linux, WSL)",
                     ["wsl", "-e", "bash", "-lc", "cd %s && python3 -I -B -m unittest discover -s tests -t ." % wsl_path(ADDON)],
                     out / ("unit_linux_%s.log" % stamp), ADDON, 3600)

    # (b) replay
    if args.skip_replay:
        report.skipped("replay smoke profile", "--skip-replay")
    else:
        run_replay(report, out, stamp, args.replay_workers, args.replay_profile, 3600)

    # (c) live check
    if conf is None:
        report.skipped("live_check", "RZL_MQTT_HOST is not set")
    else:
        import live_check
        lr = Report("live_check")
        try:
            bus = common.connect_bus_from_env()
        except SystemExit as exc:
            report.failed("live_check", str(exc).replace("usage error: ", ""))
        else:
            try:
                live_check.run_checks(bus, lr, args.prefix, args.expect_version, args.window)
            finally:
                bus.close()
            report.extend(lr, "live_check: ")

    # (d) the active test
    if not args.active:
        report.skipped("sim_test", "only with --active")
    else:
        import sim_test
        sr = Report("sim_test")
        try:
            bus = common.connect_bus_from_env(will=(common.build_topics(args.sim_prefix).node_status, "offline", True))
        except SystemExit as exc:
            report.failed("sim_test", str(exc).replace("usage error: ", ""))
        else:
            try:
                rc = sim_test.run_active(bus, sr, args.sim_prefix, 1, args.i_switched_the_prefix, False)
            finally:
                bus.close()
            report.extend(sr, "sim_test: ")
            if rc == common.EXIT_USAGE and not sr.counts()[FAIL]:
                report.failed("sim_test", "could not run")

    txt, js = report.write(out, "run_report_" + stamp)
    print(report.render())
    print("report: %s\n        %s" % (txt, js))
    return report.exit_code()


if __name__ == "__main__":
    sys.exit(main())
