#!/usr/bin/env python3
"""Firmware metrics: measure a build, save it, and compare it against a baseline.

Every optimisation claim should be a number that moved. This tool records the numbers that
can be taken without a radio, per build profile:

  * memory: code, SRAM, CCM, and the headroom left in each (the same arithmetic as the
    Makefile's size report, including the free space before the fixed AMBE codec slot)
  * where the bytes go: flash and RAM per source directory and per object, from the linker map
    (these add up to within ~0.1% of the section totals in flash; SRAM is ~1.8 KB short because
    the linker's own main-stack/heap reservation and alignment padding belong to no object)
  * the largest symbols in flash and in RAM
  * static stack use per function (from the -fstack-usage .su files the build writes)
  * host test results (tests/run_all.sh)

Runtime numbers (CPU load, stack high-water marks on the radio, current draw) need firmware
instrumentation and are not measured here yet.

Usage (from MDUV380_firmware/ or anywhere):

    tools/fw_metrics.py measure                      # build release, measure, compare to baseline
    tools/fw_metrics.py measure -p release -p full   # several profiles
    tools/fw_metrics.py measure --no-build           # measure the build dir as it is
    tools/fw_metrics.py measure --save-baseline      # store the result as metrics/baseline-<profile>.json
    tools/fw_metrics.py compare old.json new.json    # diff two saved results
    tools/fw_metrics.py show result.json             # print one saved result

Each profile builds into build-<profile>/ (the same directories as test_build.sh), so switching
profiles never reuses objects built with other flags. Results go to metrics/: baselines are meant
to be committed; metrics/last-<profile>.json is the latest run and is git-ignored.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

FW_DIR = Path(__file__).resolve().parent.parent          # MDUV380_firmware/
METRICS_DIR = FW_DIR / "metrics"
TARGET = "openuv380-10w"
CROSS = "arm-none-eabi-"

SRAM_TOTAL = 131072
CCM_TOTAL = 65536
CODEC_SLOT = 0x0807537C       # fixed AMBE codec slot: code must end before it (see Makefile)

FLASH_SECTIONS = {".isr_vector", ".text", ".rodata", ".ARM.extab", ".ARM", ".preinit_array",
                  ".init_array", ".fini_array"}
SRAM_SECTIONS = {".data", ".bss", "._user_heap_stack"}
CCM_SECTIONS = {".ccmram"}
CODEC_SECTION = ".codec_bin_section_1"

TOP_N = 25


# ---------------------------------------------------------------------------------------------
# helpers

def run(cmd, **kw):
    return subprocess.run(cmd, cwd=FW_DIR, text=True, capture_output=True, **kw)


def git_info():
    def g(*a):
        r = run(["git", *a])
        return r.stdout.strip() if r.returncode == 0 else ""
    return {"commit": g("rev-parse", "--short", "HEAD") or "unknown",
            "branch": g("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": bool(g("status", "--porcelain", "--untracked-files=no"))}


def build(profile, build_dir, jobs):
    print(f">> building PROFILE={profile} into {build_dir.name}/ ...", file=sys.stderr)
    r = run(["make", f"-j{jobs}", f"BUILD={build_dir.name}", f"PROFILE={profile}", "REPRODUCIBLE=1"])
    log = FW_DIR / f"{build_dir.name}.log"
    log.write_text(r.stdout + r.stderr)
    if r.returncode != 0:
        sys.exit(f"build failed for PROFILE={profile}, see {log}\n" + "\n".join(r.stderr.splitlines()[-10:]))


def profile_flags(profile):
    r = run(["make", "-s", "flags", f"PROFILE={profile}"])
    return r.stdout.strip() if r.returncode == 0 else "?"


# ---------------------------------------------------------------------------------------------
# measurements

def section_sizes(elf):
    """name -> (size, vma) from `size -A`."""
    r = run([CROSS + "size", "-A", str(elf)])
    if r.returncode != 0:
        sys.exit(r.stderr)
    out = {}
    for line in r.stdout.splitlines():
        m = re.match(r"^(\.\S+)\s+(\d+)\s+(\d+)", line)
        if m:
            out[m.group(1)] = (int(m.group(2)), int(m.group(3)))
    return out


def memory_summary(elf, binf):
    s = section_sizes(elf)
    size = lambda names: sum(s.get(n, (0, 0))[0] for n in names)
    code = size(FLASH_SECTIONS)
    sram = size(SRAM_SECTIONS)
    ccm = size(CCM_SECTIONS)
    codec_addr = s.get(CODEC_SECTION, (0, CODEC_SLOT))[1]
    return {
        "code_bytes": code,                                  # isr vector + text + rodata (+ small tables)
        "text_bytes": s.get(".text", (0, 0))[0],
        "rodata_bytes": s.get(".rodata", (0, 0))[0],
        "code_headroom_bytes": CODEC_SLOT - codec_addr,      # free flash before the codec slot
        "data_init_bytes": size({".data", ".ccmram"}),       # initialisers copied from flash at boot
        "sram_used_bytes": sram,
        "sram_free_bytes": SRAM_TOTAL - sram,
        "bss_bytes": s.get(".bss", (0, 0))[0],
        "data_bytes": s.get(".data", (0, 0))[0],
        "ccm_used_bytes": ccm,
        "ccm_free_bytes": CCM_TOTAL - ccm,
        "codec_reserved_bytes": s.get(CODEC_SECTION, (0, 0))[0],
        "image_bytes": binf.stat().st_size,
    }


def region_of(out_section):
    if out_section in FLASH_SECTIONS:
        return "flash"
    if out_section in SRAM_SECTIONS:
        return "sram"
    if out_section in CCM_SECTIONS:
        return "ccm"
    if out_section == CODEC_SECTION:
        return "codec"
    return None


def object_label(path, build_dir):
    """Turn a map-file object path into a stable source-relative label."""
    if ".a(" in path:                                     # libc / libgcc archive member
        lib = re.search(r"([^/]+\.a)\(", path).group(1)
        return f"<toolchain>/{lib}"
    p = path.strip()
    prefix = build_dir.name + "/"
    if p.startswith(prefix):
        p = p[len(prefix):]
    return p[:-2] + ".c" if p.endswith(".o") else p


def module_of(label):
    if label.startswith("<toolchain>"):
        return "<toolchain libs>"
    parts = label.split("/")
    # Group deep vendor trees at a useful depth, application code by its source subdirectory.
    if parts[0] == "Drivers":
        return "/".join(parts[:2])
    if parts[0] == "Middlewares":
        return "/".join(parts[:3])
    if parts[0] == "application" and len(parts) > 3:
        return "/".join(parts[:3])
    return "/".join(parts[:-1]) or label


def map_breakdown(mapf, build_dir):
    """Sum input-section sizes per object and region from the GNU ld map."""
    per_obj = defaultdict(lambda: defaultdict(int))
    entries = defaultdict(list)                            # output section -> [(addr, size, obj, region)]
    text =mapf.read_text(errors="replace")
    start = text.find("Linker script and memory map")
    lines = text[start:].splitlines()
    out_sec = None
    pending = None                                         # input section name on its own line
    full = re.compile(r"^ (\S+)\s+0x([0-9a-fA-F]+)\s+0x([0-9a-fA-F]+)\s+(\S.*)$")
    cont = re.compile(r"^\s+0x([0-9a-fA-F]+)\s+0x([0-9a-fA-F]+)\s+(\S.*)$")
    for line in lines:
        m = re.match(r"^(\.\S+)", line)
        if m:
            out_sec = m.group(1)
            pending = None
            continue
        region = region_of(out_sec)
        if region is None:
            continue
        m = full.match(line)
        if m and not m.group(1).startswith("*"):
            size, obj = int(m.group(3), 16), m.group(4)
        elif pending and (m := cont.match(line)):
            size, obj = int(m.group(2), 16), m.group(3)
        else:
            pending = line.strip() if re.match(r"^ [.\w]\S*$", line) else None
            continue
        pending = None
        addr = int((m.group(2) if m.re is full else m.group(1)), 16)
        if size:
            entries[out_sec].append((addr, size, object_label(obj, build_dir), region))
    # Merged string sections (.rodata.str1.*) are listed at ONE address with their pre-merge
    # sizes. Give each address group its real span (up to the next address) shared in proportion.
    for ents in entries.values():
        ents.sort(key=lambda e: e[0])
        addrs = sorted({e[0] for e in ents})
        nxt = dict(zip(addrs, addrs[1:] + [None]))
        groups = defaultdict(list)
        for e in ents:
            groups[e[0]].append(e)
        for addr, grp in groups.items():
            listed = sum(e[1] for e in grp)
            span = listed if nxt[addr] is None else min(listed, nxt[addr] - addr)
            for _, size, obj, region in grp:
                per_obj[obj][region] += round(size * span / listed)
    per_module = defaultdict(lambda: defaultdict(int))
    for obj, regions in per_obj.items():
        for reg, n in regions.items():
            per_module[module_of(obj)][reg] += n
    plain = lambda d: {k: dict(v) for k, v in sorted(d.items())}
    return plain(per_module), plain(per_obj)


def top_symbols(elf):
    r = run([CROSS + "nm", "--print-size", "--size-sort", "--reverse-sort", "-C", str(elf)])
    flash, ram = [], []
    for line in r.stdout.splitlines():
        parts = line.split(maxsplit=3)
        if len(parts) != 4:
            continue
        addr, size, kind, name = int(parts[0], 16), int(parts[1], 16), parts[2], parts[3]
        if 0x08000000 <= addr < 0x08100000 and kind.lower() in "trw" and len(flash) < TOP_N:
            flash.append({"name": name, "bytes": size})
        elif (0x20000000 <= addr < 0x20020000 or 0x10000000 <= addr < 0x10010000) \
                and kind.lower() in "bdc" and len(ram) < TOP_N:
            ram.append({"name": name, "bytes": size, "ccm": addr < 0x20000000})
    return {"flash": flash, "ram": ram}


def stack_usage(build_dir):
    """Per-function static frames from -fstack-usage .su files (empty if the build has none)."""
    funcs = []
    for su in build_dir.rglob("*.su"):
        for line in su.read_text(errors="replace").splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and parts[1].isdigit():
                loc = parts[0].split(":")
                funcs.append({"function": loc[-1], "file": su.relative_to(build_dir).with_suffix(".c").as_posix(),
                              "bytes": int(parts[1]), "kind": parts[2]})
    funcs.sort(key=lambda f: -f["bytes"])
    c_objects = sum(1 for o in build_dir.rglob("*.o") if o.with_suffix(".d").exists() and "dmr_codec/codec_bin" not in str(o))
    return {"functions_measured": len(funcs),
            "objects_with_data": sum(1 for _ in build_dir.rglob("*.su")),
            "objects_total": c_objects,
            "dynamic_or_bounded": sum(1 for f in funcs if f["kind"] != "static"),
            "largest": funcs[:TOP_N]}


def host_tests():
    print(">> running host tests ...", file=sys.stderr)
    r = run(["sh", "tests/run_all.sh"])
    passed = [l.split()[1].rstrip(":") for l in r.stdout.splitlines() if l.startswith("PASS ")]
    failed = [l.split()[1] for l in r.stdout.splitlines() if l.startswith("FAIL ")]
    return {"passed": len(passed), "failed": len(failed), "failing": failed}


def measure(profile, build_dir, do_build, do_tests, jobs):
    if do_build:
        build(profile, build_dir, jobs)
    elf, binf, mapf = (build_dir / f"{TARGET}{ext}" for ext in (".elf", ".bin", ".map"))
    for f in (elf, binf, mapf):
        if not f.exists():
            sys.exit(f"missing {f}: build first or drop --no-build")
    modules, objects = map_breakdown(mapf, build_dir)
    return {
        "schema": 1,
        "profile": profile,
        "flags": profile_flags(profile),
        "git": git_info(),
        "measured_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "memory": memory_summary(elf, binf),
        "modules": modules,
        "objects": objects,
        "symbols": top_symbols(elf),
        "stack": stack_usage(build_dir),
        "tests": host_tests() if do_tests else None,
    }


# ---------------------------------------------------------------------------------------------
# reporting

MEM_ROWS = [("code_bytes", "code (flash)"), ("code_headroom_bytes", "  free before codec slot"),
            ("data_init_bytes", "initialised data"), ("sram_used_bytes", "SRAM used"),
            ("sram_free_bytes", "  SRAM free"), ("ccm_used_bytes", "CCM used"),
            ("ccm_free_bytes", "  CCM free"), ("image_bytes", ".bin image")]


def kb(n):
    return f"{n / 1024:8.1f} KB"


def signed(n):
    return f"{n:+,d}" if n else "0"


def show(res):
    m = res["memory"]
    g = res["git"]
    print(f"PROFILE {res['profile']}  flags: {res['flags']}")
    print(f"commit {g['commit']}{' (dirty)' if g['dirty'] else ''} on {g['branch']}, {res['measured_at']}\n")
    for key, label in MEM_ROWS:
        print(f"  {label:26s} {m[key]:>9,d} B {kb(m[key])}")
    print("\n  modules by flash use (flash / SRAM / CCM bytes):")
    mods = sorted(res["modules"].items(), key=lambda kv: -kv[1].get("flash", 0))
    for name, r in mods[:15]:
        print(f"    {name:48s} {r.get('flash', 0):>8,d} {r.get('sram', 0):>7,d} {r.get('ccm', 0):>7,d}")
    print("\n  modules by RAM use (SRAM + CCM):")
    mods = sorted(res["modules"].items(), key=lambda kv: -(kv[1].get("sram", 0) + kv[1].get("ccm", 0)))
    for name, r in mods[:10]:
        print(f"    {name:48s} {r.get('sram', 0) + r.get('ccm', 0):>8,d}")
    print("\n  largest RAM symbols:")
    for s in res["symbols"]["ram"][:10]:
        print(f"    {s['name']:48s} {s['bytes']:>8,d}{'  (CCM)' if s['ccm'] else ''}")
    st = res["stack"]
    if st["functions_measured"]:
        print(f"\n  largest stack frames ({st['functions_measured']} functions, "
              f"{st['dynamic_or_bounded']} dynamic or bounded):")
        for f in st["largest"][:10]:
            print(f"    {f['function']:32s} {f['bytes']:>6,d}  {f['kind']:8s} {f['file']}")
        if st.get("objects_with_data", 0) < st.get("objects_total", 0):
            print(f"    PARTIAL: only {st['objects_with_data']} of {st['objects_total']} objects have stack data;"
                  f" rm -rf {res['profile'] and 'build-' + res['profile']}/ and measure again for all of them")
    else:
        print("\n  stack: no .su files in this build (rebuild with the current Makefile)")
    t = res["tests"]
    if t is not None:
        print(f"\n  host tests: {t['passed']} passed, {t['failed']} failed"
              + (f": {', '.join(t['failing'])}" if t["failing"] else ""))


def compare(old, new, threshold=0):
    print(f"compare  {old['git']['commit']} ({old['profile']})  ->  {new['git']['commit']} ({new['profile']})"
          f"{'  [new tree dirty]' if new['git']['dirty'] else ''}\n")
    print(f"  {'':26s} {'before':>10s} {'after':>10s} {'change':>10s}")
    for key, label in MEM_ROWS:
        a, b = old["memory"].get(key, 0), new["memory"].get(key, 0)
        print(f"  {label:26s} {a:>10,d} {b:>10,d} {signed(b - a):>10s}")

    def moved(kind):
        rows = []
        for name in set(old[kind]) | set(new[kind]):
            o, n = old[kind].get(name, {}), new[kind].get(name, {})
            d = {r: n.get(r, 0) - o.get(r, 0) for r in ("flash", "sram", "ccm")}
            if any(abs(v) > threshold for v in d.values()):
                rows.append((name, d))
        rows.sort(key=lambda r: -sum(abs(v) for v in r[1].values()))
        return rows

    for kind in ("modules", "objects"):
        rows = moved(kind)
        print(f"\n  {kind} that changed (flash / SRAM / CCM bytes):" if rows else f"\n  no {kind} changed")
        for name, d in rows[:20]:
            print(f"    {name:56s} {signed(d['flash']):>8s} {signed(d['sram']):>7s} {signed(d['ccm']):>7s}")

    ot, nt = old.get("tests"), new.get("tests")
    if ot and nt:
        print(f"\n  host tests: {ot['passed']}/{ot['passed'] + ot['failed']} -> "
              f"{nt['passed']}/{nt['passed'] + nt['failed']} passed"
              + (f"; now failing: {', '.join(nt['failing'])}" if nt["failing"] else ""))


# ---------------------------------------------------------------------------------------------

def load(path):
    return json.loads(Path(path).read_text())


def save(res, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(res, indent=1, sort_keys=True) + "\n")
    print(f">> wrote {path.relative_to(FW_DIR) if path.is_relative_to(FW_DIR) else path}", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure", help="build (optionally), measure and compare to the baseline")
    m.add_argument("-p", "--profile", action="append", help="build profile (repeatable; default release)")
    m.add_argument("--no-build", action="store_true", help="measure build-<profile>/ as it is")
    m.add_argument("--no-tests", action="store_true", help="skip the host tests")
    m.add_argument("--save-baseline", action="store_true", help="store as metrics/baseline-<profile>.json")
    m.add_argument("--baseline", help="compare against this file instead of metrics/baseline-<profile>.json")
    m.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 4)
    m.add_argument("-q", "--quiet", action="store_true", help="only the comparison, not the full report")
    c = sub.add_parser("compare", help="diff two saved results")
    c.add_argument("old")
    c.add_argument("new")
    c.add_argument("--threshold", type=int, default=0, help="hide module/object changes up to this many bytes")
    s = sub.add_parser("show", help="print a saved result")
    s.add_argument("file")
    a = ap.parse_args()

    if a.cmd == "compare":
        compare(load(a.old), load(a.new), a.threshold)
        return 0
    if a.cmd == "show":
        show(load(a.file))
        return 0

    status = 0
    for profile in a.profile or ["release"]:
        res = measure(profile, FW_DIR / f"build-{profile}", not a.no_build, not a.no_tests, a.jobs)
        save(res, METRICS_DIR / f"last-{profile}.json")
        if not a.quiet:
            show(res)
        base = Path(a.baseline) if a.baseline else METRICS_DIR / f"baseline-{profile}.json"
        if a.save_baseline:
            save(res, METRICS_DIR / f"baseline-{profile}.json")
        elif base.exists():
            print()
            compare(load(base), res)
        else:
            print(f"\n(no baseline for {profile}: run with --save-baseline to create one)")
        if res["tests"] and res["tests"]["failed"]:
            status = 1
        print()
    return status


if __name__ == "__main__":
    sys.exit(main())
