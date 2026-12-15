"""Adds recorded OMTS episodes to a Voxel51 dataset, with their outcomes as fields.

`record_cycle.sh` calls this after each cycle. Run it by hand to add episodes
recorded while Voxel51 was unreachable; it skips episodes the dataset already
has, so running it twice adds nothing twice:

    python add_episodes.py RECORDINGS/episodes --dataset omts-sim-cycles

Each episode is a folder `<name>/` holding `<name>.mcap` and `outcome.json`
(written by `episode_outcome.py`). The MCAP becomes one multimodal sample, and
every key of `outcome.json` becomes a field of that sample, so you can filter
on `success`, `status`, `failed_step` and so on. The dataset is created if it
doesn't exist, and is only ever appended to.

Needs the FiftyOne Enterprise Python SDK with multimodal support, configured
for your deployment. It isn't on PyPI, so this script has no `uv` metadata:
run it with the Python environment that has the SDK installed.
"""

import argparse
import json
from datetime import datetime
from pathlib import Path

import fiftyone as fo

# Outcome keys stored as dates, so Voxel51 can filter them by time range.
DATE_KEYS = ("started_at", "ended_at")


def find_new_episodes(
    episodes_dir: Path, dataset: fo.Dataset, names: list[str] | None
) -> list[Path]:
    """Lists episode folders that are complete and not yet in the dataset.

    Args:
        episodes_dir: the folder holding one subfolder per episode
        dataset: the dataset to add to
        names: only consider these episodes; None for all

    Returns:
        episode folders with both `<name>.mcap` and `outcome.json`, sorted
    """
    have = set(dataset.distinct("episode")) if dataset.has_field("episode") else set()
    found = []
    for folder in sorted(episodes_dir.iterdir()):
        complete = (folder / f"{folder.name}.mcap").is_file() and (
            folder / "outcome.json"
        ).is_file()
        if complete and folder.name not in have and (not names or folder.name in names):
            found.append(folder)
    return found


def sample_fields(outcome: dict) -> dict:
    """Converts an outcome record into sample field values.

    Args:
        outcome: the contents of `outcome.json`

    Returns:
        the fields to set. `episode` is left out because the importer already
        sets it from the folder name. Empty values (None, []) are left out
        too: Voxel51 infers a new field's type from its first value, and
        can't from those. A field that isn't set reads as None.
    """
    fields = {
        key: value
        for key, value in outcome.items()
        if key != "episode" and value not in (None, [])
    }
    for key in DATE_KEYS:
        if fields.get(key):
            fields[key] = datetime.fromisoformat(fields[key])
    return fields


def add_episodes(episodes_dir: Path, dataset_name: str, names: list[str] | None) -> int:
    """Adds new episodes to the dataset and sets their outcome fields.

    Args:
        episodes_dir: the folder holding one subfolder per episode
        dataset_name: the Voxel51 dataset; created if missing
        names: only add these episodes; None for all new ones

    Returns:
        how many episodes were added
    """
    if fo.dataset_exists(dataset_name):
        dataset = fo.load_dataset(dataset_name)
    else:
        dataset = fo.Dataset(dataset_name, persistent=True)

    folders = find_new_episodes(episodes_dir, dataset, names)
    if not folders:
        return 0

    sample_ids = dataset.add_dir(
        dataset_dir=str(episodes_dir),
        dataset_type=fo.types.McapDataset,
        episodes={
            folder.name: [f"{folder.name}/{folder.name}.mcap"] for folder in folders
        },
    )
    outcomes = {
        folder.name: json.loads((folder / "outcome.json").read_text())
        for folder in folders
    }
    for sample in dataset.select(sample_ids).iter_samples(autosave=True):
        for key, value in sample_fields(outcomes[sample.episode]).items():
            sample[key] = value
    return len(sample_ids)


def main() -> None:
    """Parses the command line and adds the episodes."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "episodes_dir", type=Path, help="folder with one subfolder per episode"
    )
    parser.add_argument("--dataset", required=True, help="Voxel51 dataset name")
    parser.add_argument(
        "--episode", action="append", help="add only this episode; repeatable"
    )
    args = parser.parse_args()

    added = add_episodes(args.episodes_dir.resolve(), args.dataset, args.episode)
    print(f"added {added} episode(s) to {args.dataset}")


if __name__ == "__main__":
    main()
