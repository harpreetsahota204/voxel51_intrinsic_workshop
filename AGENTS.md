# Agent guide: Voxel51 x Intrinsic workshop materials

This repo gets a workshop attendee from nothing to a simulated robot workcell they can collect data from. It uses [Intrinsic Core](https://github.com/intrinsic-ai/intrinsic-core) and the [Open Machine Tending Solution (OMTS)](https://github.com/intrinsic-ai/intrinsic-omts), running on a Nebius GPU machine.

## Layout

| Folder | What it does | Runs on |
| --- | --- | --- |
| `setup/01_nebius_vm/` | Create a Nebius machine with an L40S GPU | The user's laptop |
| `setup/02_intrinsic_core/` | Install Intrinsic Core, build OMTS, start it in simulation (`setup.sh`, `status.sh`) | The Nebius machine |
| `setup/03_viewer/` | RViz in the user's browser, to watch the simulated robot (`viewer.sh`) | The Nebius machine; the browser on the laptop |
| `setup/04_perception/` | Install the perception models and register the block, so the robot can run its full cycle (`perception.sh`) | The Nebius machine |

Do them in order. Each folder's `README.md` is written for humans and has every command.

## Setting up

Use the **`omts-setup`** skill: [`.agents/skills/omts-setup/SKILL.md`](.agents/skills/omts-setup/SKILL.md). It has the procedure, the steps only the user can do, how to act on the scripts' exit codes, and the known problems with fixes.

## Rules

1. **Simulation only.** Never use `--operation_mode=real`.
2. **Ask before creating anything billable** on Nebius.
3. **Never read, print, or copy secrets**: `.env`, tokens, credentials, private keys. `.env.example` lists the keys and is safe to read. Ask the user to log in themselves, and never commit `.env`.
4. **Stop the machine with the Nebius CLI**, never with `shutdown` on the machine (billing continues).
5. **Use the scripts.** They encode fixes found during testing. If a step fails, fix the cause and rerun `setup.sh`.
6. **Never accept a changed SSH host key** for `omts-sim`, and never remove it from `known_hosts`. It means the address belongs to a different machine (see the skill's known problems).
7. **Never expose the viewer's port 6080** beyond `localhost`. It has no password; the user reaches it through an SSH port forward.
