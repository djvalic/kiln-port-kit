"""kiln-checks command line."""

import argparse
import json
import sys
import tomllib

from . import stages
from .transport import Http, Ssh

__all__ = ["main"]


def load_profile(path):
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except OSError as e:
        raise SystemExit(f"kiln-checks: {path}: {e.strerror}")
    except tomllib.TOMLDecodeError as e:
        raise SystemExit(f"kiln-checks: {path}: not valid TOML: {e}")


def format_text(results, host, profile_id):
    lines = [f"kiln-checks: {host or '(no host)'}"
             + (f", profile {profile_id}" if profile_id else ", no profile")]
    width = max((len(r.name) for r in results), default=10)
    stage = None
    for r in results:
        if r.stage != stage:
            stage = r.stage
            lines.append(f"[{stage}]")
        lines.append(f"  {r.status}  {r.name:<{width}}  {r.reason}")
    lines.append(summary_line(results))
    return "\n".join(lines) + "\n"


def counts(results):
    c = {stages.PASS: 0, stages.FAIL: 0, stages.SKIP: 0}
    for r in results:
        c[r.status] += 1
    return c


def summary_line(results):
    c = counts(results)
    return f"{c['PASS']} passed, {c['FAIL']} failed, {c['SKIP']} skipped"


def main(argv=None, ssh=None, http=None, out=None):
    out = out or sys.stdout
    ap = argparse.ArgumentParser(
        prog="kiln-checks",
        description="Read-only bring-up checks for a Kiln OS port, run from a computer "
                    "against the printer over SSH and Moonraker's HTTP API.")
    ap.add_argument("--host", help="printer address (SSH and Moonraker)")
    ap.add_argument("--profile", metavar="DEVICE.toml", help="device profile with the expectations")
    ap.add_argument("--stage", default="all", choices=["all"] + stages.STAGES,
                    help="one stage or all (default)")
    ap.add_argument("--survey", metavar="FILE", help="kiln-survey output for the survey stage")
    ap.add_argument("--json", action="store_true", help="JSON output")
    ap.add_argument("--port", type=int, default=7125, help="Moonraker port (default 7125)")
    ap.add_argument("--ssh-user", default="root")
    ap.add_argument("--ssh-port", type=int, default=22)
    ap.add_argument("--ssh-option", action="append", default=[], metavar="OPT",
                    help="extra ssh -o option (repeatable)")
    ap.add_argument("-i", "--identity", help="ssh private key")
    ap.add_argument("--no-ssh", action="store_true", help="HTTP checks only")
    ap.add_argument("--timeout", type=int, default=15, help="seconds per request")
    ap.add_argument("--offline", action="store_true",
                    help="don't fetch the plugin list from the internet")
    a = ap.parse_args(argv)

    want = stages.STAGES if a.stage == "all" else [a.stage]
    if not a.host and any(s != "survey" for s in want):
        ap.error("--host is needed for every stage but survey")
    profile = load_profile(a.profile) if a.profile else None
    if a.host:
        if ssh is None and not a.no_ssh:
            ssh = Ssh(a.host, a.ssh_user, a.ssh_port, a.timeout, a.ssh_option, a.identity)
        if http is None:
            http = Http(a.host, a.port, a.timeout)
    ctx = stages.Context(ssh=None if a.no_ssh else ssh, http=http, profile=profile,
                         survey_path=a.survey, offline=a.offline)
    if a.no_ssh:
        ctx.ssh_error = "--no-ssh"
    results = stages.run(ctx, want)
    pid = (profile or {}).get("device", {}).get("id") if profile else None
    if a.json:
        json.dump({"host": a.host, "profile": pid, "stages": want,
                   "results": [r.as_dict() for r in results],
                   "summary": {k.lower(): v for k, v in counts(results).items()}},
                  out, indent=2)
        out.write("\n")
    else:
        out.write(format_text(results, a.host, pid))
    return 1 if any(r.status == stages.FAIL for r in results) else 0
