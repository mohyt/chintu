#!/usr/bin/env python3
"""Run the end-to-end scenarios (docs/21-end-to-end-tests.md).

    run.py                      all scenarios that need no account and no device
    run.py board notes          only these files, or scenario names
    run.py --with claude        also those that use your real Claude sign-in
    run.py --devices android    go through the checks on a real device, one question at a time
    run.py --list               what there is
"""

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import steps  # noqa: E402
from world import ROOT, Failed, World, merged  # noqa: E402

NEEDS = ("ataria", "claude")          # ataria is started by the scenario itself; claude must be asked for
OPTIONAL = {"claude"}
FILE_KEYS = {"area", "about", "computer", "scenarios"}
SCENARIO_KEYS = {"name", "title", "covers", "needs", "computer", "paired", "steps"}
COMPUTER_KEYS = {"config", "files", "tailscale", "agent"}
DEVICE_KEYS = {"name", "title", "covers", "needs", "do", "expect"}


def check(condition, where, text):
    if not condition:
        raise ValueError("%s: %s" % (where, text))


def load(folder="scenarios"):
    """Every scenario, with its file's `computer` laid under its own. Mistakes in a file are errors, never skipped."""
    found, names = [], set()
    for path in sorted((HERE / folder).glob("*.yaml")):
        try:
            value = yaml.safe_load(path.read_text())
        except yaml.YAMLError as error:
            raise ValueError("%s is not valid YAML: %s" % (path.name, " ".join(str(error).split()))) from None
        check(isinstance(value, dict) and set(value) <= FILE_KEYS and value.get("area") and value.get("scenarios"), path.name,
              "needs area and scenarios, and may have about and computer")
        for item in value["scenarios"]:
            where = "%s, %s" % (path.name, item.get("name"))
            check(re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", str(item.get("name"))), where, "name must be small-letters-with-dashes")
            check(item["name"] not in names, where, "the name is used twice")
            names.add(item["name"])
            check(item.get("title") and isinstance(item.get("covers"), list) and item["covers"], where, "needs title and covers")
            check(set(item) <= (DEVICE_KEYS if folder == "devices" else SCENARIO_KEYS), where, "has an unknown key")
            if folder == "devices":
                check(item.get("do") and item.get("expect"), where, "needs do and expect")
            else:
                check(set(item.get("needs", [])) <= set(NEEDS), where, "needs can be: " + ", ".join(NEEDS))
                check(item.get("steps"), where, "needs steps")
                computer = merged(value.get("computer") or {}, item.get("computer") or {})
                check(set(computer) <= COMPUTER_KEYS, where, "computer can have: " + ", ".join(sorted(COMPUTER_KEYS)))
                item["computer"] = computer
                for n, step in enumerate(item["steps"], 1):
                    try:
                        steps.kind_of(step)
                    except ValueError as error:
                        raise ValueError("%s, step %d: %s" % (where, n, error)) from None
            found.append({**item, "area": value["area"], "file": path.stem})
    return found


def chosen(scenarios, wanted):
    unknown = set(wanted) - {s["file"] for s in scenarios} - {s["name"] for s in scenarios}
    if unknown:
        raise ValueError("no file or scenario called " + ", ".join(sorted(unknown)))
    return [s for s in scenarios if not wanted or {s["file"], s["name"]} & set(wanted)]


def run(scenario, show_log=False):
    """(passed, seconds, what went wrong)"""
    began, world, problem = time.monotonic(), None, None
    where = "starting"
    try:
        world = World(scenario["computer"], scenario.get("needs", ()))
        world.start()
        for name in scenario.get("paired", ["phone"]):
            where = "pairing " + name
            world.pair(name)
        for n, step in enumerate(scenario["steps"], 1):
            where = "step %d (%s)" % (n, step.get("why") or "%s: %s" % (steps.kind_of(step), str(step[steps.kind_of(step)])[:90]))
            steps.run(world, step)
    except Failed as error:
        problem = "%s: %s" % (where, error)
    except Exception as error:   # one broken scenario must not hide the others
        problem = "%s: %s: %s" % (where, type(error).__name__, error)
    finally:
        if world is not None:
            if problem and show_log:
                problem += "\n--- gateway log ---\n" + world.log(size=4000)
            try:
                world.close()
            except Exception as error:
                problem = problem or "stopping: %s" % error
    return problem is None, time.monotonic() - began, problem


def run_all(scenarios, jobs, show_log):
    print("%d scenarios, %d at a time" % (len(scenarios), jobs))
    began, failed = time.monotonic(), []
    with ThreadPoolExecutor(jobs) as pool:
        for scenario, (passed, seconds, problem) in zip(scenarios, pool.map(lambda s: run(s, show_log), scenarios)):
            print("%s  %-11s %-44s %5.1f s" % ("ok  " if passed else "FAIL", scenario["file"], scenario["name"], seconds), flush=True)
            if problem:
                failed.append(scenario["name"])
                print("      %s\n      %s" % (scenario["title"], problem.replace("\n", "\n      ")), flush=True)
    print("%d passed, %d failed, in %.0f s" % (len(scenarios) - len(failed), len(failed), time.monotonic() - began))
    return 1 if failed else 0


def devices(wanted, say=print, read=input, folder=ROOT / "var/e2e"):
    """Ask about each check in turn. The answers are kept in var/, which is never committed."""
    results = []
    try:
        for item in chosen(load("devices"), wanted):
            say("\n%s · %s  (%s)" % (item["area"], item["title"], ", ".join(item["covers"])))
            if item.get("needs"):
                say("  Needs: " + "; ".join(item["needs"]))
            for n, text in enumerate(item["do"], 1):
                say("  %d. %s" % (n, text))
            for text in item["expect"]:
                say("  → " + text)
            answer = ""
            while answer not in ("y", "n", "s", "q"):
                answer = read("  Did it work? y = yes, n = no, s = skip, q = stop here: ").strip().lower()[:1]
            if answer == "q":
                break
            results.append({"name": item["name"], "result": {"y": "passed", "n": "failed", "s": "skipped"}[answer],
                            "note": read("  What happened? ").strip() if answer == "n" else ""})
    except (EOFError, KeyboardInterrupt):
        say("")
    if results:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / ("devices-%s.json" % datetime.now().strftime("%Y-%m-%d-%H%M%S"))
        path.write_text(json.dumps({"version": (ROOT / "VERSION").read_text().strip(), "results": results}, indent=2, ensure_ascii=False) + "\n")
        say("\n%s\nSaved in %s" % (", ".join("%d %s" % (sum(r["result"] == k for r in results), k) for k in ("passed", "failed", "skipped")), path))
    return 1 if any(r["result"] == "failed" for r in results) else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="*", help="files or scenarios to run (default: all)")
    parser.add_argument("--with", dest="extra", action="append", default=[], choices=sorted(OPTIONAL), help="also run what needs this account")
    parser.add_argument("--devices", action="store_true", help="the checks on real devices instead")
    parser.add_argument("--list", action="store_true", help="show the scenarios, run nothing")
    parser.add_argument("--jobs", type=int, default=4, help="how many at the same time (default 4)")
    parser.add_argument("--log", action="store_true", help="show the gateway's log when a scenario fails")
    args = parser.parse_args(argv)
    try:
        scenarios = chosen(load("devices" if args.devices else "scenarios"), args.names)
    except ValueError as error:
        parser.error(str(error))
    if args.list:
        for s in scenarios:
            extra = [] if args.devices else s.get("needs", [])
            print("%-11s %-44s %s%s" % (s["file"], s["name"], s["title"], "  [needs %s]" % ", ".join(extra) if extra else ""))
        return 0
    if args.devices:
        return devices(args.names)
    left_out = [s for s in scenarios if set(s.get("needs", [])) & (OPTIONAL - set(args.extra))]
    if left_out:
        print("Left out, they need an account (--with claude): " + ", ".join(s["name"] for s in left_out))
    scenarios = [s for s in scenarios if s not in left_out]
    if not scenarios:
        print("Nothing to run.")
        return 1
    return run_all(scenarios, max(1, min(args.jobs, 16)), args.log)


if __name__ == "__main__":
    sys.exit(main())
