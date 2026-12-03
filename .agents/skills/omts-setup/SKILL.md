---
name: omts-setup
description: Sets up a Nebius L40S cloud machine and installs Intrinsic Core plus the OMTS robot simulation on it, for the Voxel51 x Intrinsic workshop. Use when the user asks to get set up for the workshop, create the Nebius machine, install Intrinsic Core or OMTS, check setup status, or recover after the machine was preempted or restarted.
---

# OMTS workshop setup

Gets the user from "nothing" to "Intrinsic Core and the OMTS simulation running on a Nebius GPU machine." All the install logic lives in scripts that were tested end to end; your job is to run them, read their results, and handle the few steps only a human can do. Don't reinvent the steps: the scripts encode fixes for problems that aren't obvious.

## Rules

1. **Simulation only.** Never run anything with `--operation_mode=real`. It's for physical robots.
2. **Ask before spending money.** Creating the machine starts billing (~$0.90/hour). Confirm with the user before you run `nebius compute instance create`.
3. **Never handle secrets.** Don't read, print, or copy tokens or keys (Hugging Face tokens, `~/.nebius/credentials.yaml`, private SSH keys). When a login is needed, ask the user to run it.
4. **Stop the machine with the Nebius CLI**, never with `shutdown` or `halt` on the machine: Nebius treats that as a crash, reboots, and keeps billing.
5. **Don't skip the scripts' checks.** If a step fails, fix the cause and rerun `setup.sh`; don't run its commands by hand.

## Steps only the user can do

| When | What | Why it can't be you |
| --- | --- | --- |
| Before anything | Sign up at [console.nebius.com](https://console.nebius.com), set up billing, run `nebius profile create` | Browser login |
| Before step 03 (perception) | Request access to [facebook/sam3](https://huggingface.co/facebook/sam3) on Hugging Face. Meta approves it by hand, which can take days. | Their account |
| If the L40S quota is 0 | Request L40S quota in the Nebius console | Their account |

## Procedure

### Part A: the machine (`setup/01_nebius_vm/README.md`)

1. Check the CLI login: `nebius iam whoami`. If it fails, ask the user to run `nebius profile create` and finish it in their browser.
2. Follow `setup/01_nebius_vm/README.md` steps 2 to 7, in order. Every command there was tested. Get the user's OK before step 5, which creates the machine.
3. Done when `ssh omts-sim 'lspci | grep -i nvidia'` shows an L40S.

### Part B: Intrinsic Core and OMTS (`setup/02_intrinsic_core/README.md`)

1. Copy the scripts from this repo's root:

   ```bash
   ssh omts-sim 'mkdir -p ~/workshop_setup'
   scp setup/02_intrinsic_core/*.sh omts-sim:~/workshop_setup/
   ```

2. Run the setup:

   ```bash
   ssh omts-sim 'cd ~/workshop_setup && ./setup.sh'
   ```

3. Act on the exit code (the last line of output starts with `RESULT:`):

   | Exit code | Meaning | Do |
   | --- | --- | --- |
   | 0 | Everything is set up | Go to "Done" |
   | 10 | A group was added; it needs a new login | Run step 2 again right away. Each `ssh omts-sim '...'` is a new login, so this clears itself. Expect it after steps 1 and 3. |
   | 20 | The ~57-minute OMTS build is running | Wait about 10 minutes, then run step 2 again. Don't check more often; it doesn't speed anything up. |
   | 1 | A step failed | Read the log lines printed above `RESULT:`, match them to [Known problems](#known-problems), fix, and run step 2 again. Full logs are in `~/omts_setup/logs/` on the machine. |

4. Read-only progress check at any time: `ssh omts-sim 'cd ~/workshop_setup && ./status.sh'`.

### Done

`ssh omts-sim 'cd ~/workshop_setup && ./status.sh'` prints `Everything is set up.` and exits 0. Tell the user, and remind them to stop the machine when they're not using it (`nebius compute instance stop --id "$VM_ID"`, from `setup/01_nebius_vm/README.md`).

## Known problems

| Symptom | Cause | Fix |
| --- | --- | --- |
| `pricing model must be specified for a preemptible instance` or `only "fail" recovery policy is supported` | A preemptible flag is missing from `instance create` | Use all three: `--preemptible-on-preemption STOP --follows-spot-price --recovery-policy fail` |
| `nebius` login page ends on "refused to connect" | The browser is on a different machine than the terminal | Forward the port in the link's `redirect_uri`: `ssh -N -L <port>:127.0.0.1:<port> <host>`, then reload |
| `ssh: connect to host ... timed out` | The machine is stopped (preemptible machines can be stopped at any time) or booting | Check: `nebius compute instance get --id "$VM_ID" --format jsonpath='{.status.state}'`. If `STOPPED`, run `nebius compute instance start --id "$VM_ID"`, wait 30 seconds, then rerun `setup.sh`. |
| Step 3: `cp: cannot open '/etc/rancher/k3s/k3s.yaml' ... Permission denied` | The `adm` group isn't active in this login | Rerun `setup.sh` in a new SSH session |
| `simulation did not come up` | The deployment didn't become healthy within 5 minutes | Rerun `setup.sh`; it redeploys. If it repeats, report `kubectl get pods -n app-resources` to the user. |
| `nvidia-pose-estimator-service` restarting | Its model files come in step 03 | Expected; ignore it |
