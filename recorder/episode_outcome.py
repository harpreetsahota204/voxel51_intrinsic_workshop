# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Writes `outcome.json` for one recorded OMTS cycle.

`record_cycle.sh` calls this after each cycle, once the recorder has closed
the episode's MCAP file:

    uv run episode_outcome.py EPISODE_DIR --index 1 --start 2026-12-15T18:40:00Z \
        --end 2026-12-15T18:41:31Z --exit-code 0 --perception-dir DIR

It reads the cycle's log (`cycle.log` in the episode folder) for what OMTS
reported, finds the pose estimator's debug dumps that fall inside the cycle,
and writes everything as one flat JSON object. `add_episodes.py` copies every
key onto the episode's Voxel51 sample, so a new key here becomes a new
filterable field there with no other change.
"""

import argparse
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

# Bump when a key changes meaning or is removed; adding a key needs no bump.
SCHEMA_VERSION = 1

# OMTS prints this line when every node of the behaviour tree ran without error.
SUCCESS_LINE = "Execution successful"

# `timeout` exits 124 when it stopped the cycle (or passed on a Ctrl-C), 137
# when it had to kill it.
TIMEOUT_EXIT_CODES = {124, 137}

# The pose estimator names each dump folder by the UTC time of its request.
DUMP_NAME_FORMAT = "%Y%m%d-%H%M%S"

# The error recorded when the cycle didn't end on its own.
STOPPED_BY_US = {
    "timeout": "stopped by record_cycle.sh after --timeout",
    "interrupted": "stopped with Ctrl-C",
}

# A dump folder can land a few seconds after the cycle that asked for it ends
# (the last retry of a failed pick), so the window reaches this far past the end.
DUMP_GRACE = timedelta(seconds=10)

# The executive's error report lists contexts, deepest last, as
# "StatusCode: <component>:<code>" followed later by "User Report:" and the message.
STATUS_CODE = re.compile(r"^StatusCode:\s+(\S+?):\d+\s*$")
USER_REPORT = "User Report:"


def parse_time(text: str) -> datetime:
    """Parses an ISO 8601 UTC time such as `2026-12-15T18:40:00Z`.

    Args:
        text: the time, as `date -u +%Y-%m-%dT%H:%M:%SZ` prints it

    Returns:
        a timezone-aware datetime in UTC
    """
    return datetime.fromisoformat(text).astimezone(UTC)


def parse_log(log: str) -> tuple[bool, str | None, str | None]:
    """Reads what OMTS reported at the end of a cycle.

    Args:
        log: the full output of `bazel run //src:omts_app`

    Returns:
        (success, failed_step, error). `success` is whether OMTS printed
        "Execution successful". On failure, `failed_step` is the component of
        the deepest error the executive reported (such as
        `ai.intrinsic.estimate_pose_multi_view`) and `error` is its message;
        without such a report, `error` is the log's last non-empty line.
    """
    lines = [line.strip() for line in log.splitlines()]
    if SUCCESS_LINE in lines:
        return True, None, None

    failed_step = error = None
    step = None
    for i, line in enumerate(lines):
        if match := STATUS_CODE.match(line):
            step = match.group(1)
        elif line == USER_REPORT and i + 1 < len(lines):
            # Keep overwriting: the deepest (last) context is the root cause.
            failed_step, error = step, lines[i + 1]

    if error is None:
        error = next((line for line in reversed(lines) if line), None)
    return False, failed_step, error


def find_dumps(perception_dir: Path, start: datetime, end: datetime) -> list[Path]:
    """Finds the pose estimator dump folders made during a cycle.

    Args:
        perception_dir: where `sync_perception_dumps.sh` copies the dumps
        start: when the cycle started, UTC
        end: when it ended, UTC

    Returns:
        the folders whose name (the request's UTC time) falls in the cycle,
        oldest first; empty if the folder doesn't exist
    """
    if not perception_dir.is_dir():
        return []
    found = []
    for folder in sorted(perception_dir.iterdir()):
        try:
            made = datetime.strptime(folder.name, DUMP_NAME_FORMAT).replace(tzinfo=UTC)
        except ValueError:
            continue  # a partial copy (hidden name) or an unrelated file
        if start <= made <= end + DUMP_GRACE:
            found.append(folder)
    return found


def read_prompt(dumps: list[Path]) -> str | None:
    """Returns the text prompt the pose estimator used, from its first dump.

    Args:
        dumps: dump folders from `find_dumps`

    Returns:
        the prompt, or None if no dump has a readable `summary.json`
    """
    for dump in dumps:
        try:
            return json.loads((dump / "summary.json").read_text())["prompt"]
        except (OSError, ValueError, KeyError):
            continue
    return None


def read_part(omts_dir: Path | None) -> str | None:
    """Returns the name of the part in OMTS's `workshop_part` slot.

    `synthetic_data/make_omts_part.py` writes the part's name into the slot's
    manifest as `display_name: "Workshop part: <name>"`.

    Args:
        omts_dir: the OMTS checkout the cycle ran from

    Returns:
        the part's name, or None if the slot or its name isn't there
    """
    if omts_dir is None:
        return None
    manifest = omts_dir / "models/workshop_part/workshop_part_manifest.textproto"
    if not manifest.is_file():
        return None
    match = re.search(r'display_name:\s*"Workshop part: ([^"]+)"', manifest.read_text())
    return match.group(1) if match else None


def build_outcome(args: argparse.Namespace) -> dict:
    """Builds the outcome record for one episode.

    Args:
        args: the parsed command line (see `main`)

    Returns:
        a flat dict of JSON values. Add new outcome fields here.
    """
    episode_dir = args.episode_dir.resolve()
    log_path = episode_dir / "cycle.log"
    start, end = parse_time(args.start), parse_time(args.end)
    log = log_path.read_text(errors="replace") if log_path.is_file() else ""
    reported_ok, failed_step, error = parse_log(log)
    dumps = find_dumps(args.perception_dir, start, end)

    success = reported_ok and args.exit_code == 0
    if args.interrupted:
        status = "interrupted"
    elif args.exit_code in TIMEOUT_EXIT_CODES:
        status = "timeout"
    else:
        status = "success" if success else "failed"
    if status in STOPPED_BY_US:
        # The log then ends in our own KeyboardInterrupt, not an OMTS error.
        failed_step, error = None, STOPPED_BY_US[status]

    return {
        "schema_version": SCHEMA_VERSION,
        "episode": episode_dir.name,
        "cycle_index": args.index,
        "started_at": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ended_at": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "duration_s": (end - start).total_seconds(),
        "status": status,
        "success": success,
        "omts_exit_code": args.exit_code,
        "failed_step": None if success else failed_step,
        "error": None if success else error,
        "part": args.part or read_part(args.omts),
        "prompt": read_prompt(dumps),
        "perception_dumps": [str(dump.resolve()) for dump in dumps],
        "mcap": str(episode_dir / f"{episode_dir.name}.mcap"),
        "cycle_log": str(log_path),
    }


def main() -> None:
    """Writes `outcome.json` into the episode folder and prints the cycle's status."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("episode_dir", type=Path, help="the episode's folder")
    parser.add_argument(
        "--index", type=int, required=True, help="cycle number in this run, from 1"
    )
    parser.add_argument("--start", required=True, help="cycle start, UTC ISO 8601")
    parser.add_argument("--end", required=True, help="cycle end, UTC ISO 8601")
    parser.add_argument(
        "--exit-code", type=int, required=True, help="the cycle command's exit code"
    )
    parser.add_argument(
        "--interrupted", action="store_true", help="the run was stopped with Ctrl-C"
    )
    parser.add_argument(
        "--perception-dir",
        type=Path,
        required=True,
        help="where the pose estimator dumps are copied",
    )
    parser.add_argument(
        "--part", help="part name; default: read from OMTS's workshop_part slot"
    )
    parser.add_argument(
        "--omts", type=Path, help="the OMTS checkout, to read the part name from"
    )
    args = parser.parse_args()

    outcome = build_outcome(args)
    (args.episode_dir / "outcome.json").write_text(json.dumps(outcome, indent=2) + "\n")
    print(outcome["status"])


if __name__ == "__main__":
    main()
