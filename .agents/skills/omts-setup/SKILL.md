---
name: omts-setup
description: Sets up a Nebius L40S cloud machine and installs Intrinsic Core plus the OMTS robot simulation on it, for the Voxel51 x Intrinsic workshop. Use when the user asks to get set up for the workshop, create the Nebius machine, install Intrinsic Core or OMTS, check setup status, watch the simulation in RViz, set up the robot's perception (SAM 3 models, Hugging Face login), or recover after the machine was preempted or restarted.
---

# OMTS workshop setup

Gets the user from "nothing" to "Intrinsic Core and the OMTS simulation running on a Nebius GPU machine." All the install logic lives in scripts that were tested end to end; your job is to run them, read their results, and handle the few steps only a human can do. Don't reinvent the steps. The scripts encode fixes for problems that aren't obvious.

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
| Before step 04 (perception) | Request access to [facebook/sam3](https://huggingface.co/facebook/sam3) on Hugging Face. Meta approves it by hand, which can take days. | Their account |
| Step 04, when `perception.sh` exits 30 | On the machine: `~/.local/bin/hf auth login`, pasting their Hugging Face token | Their token |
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

4. Read-only progress check at any time: `ssh omts-sim 'cd ~/workshop_setup && ./status.sh'`. It exits 0 when everything is set up and working, 1 when a step isn't done (run `setup.sh`), 20 while the build runs, and 40 when every step is done but a health check failed. On 40, run the fix printed on each `NOT ok` line, then run `status.sh` again. Don't rerun `setup.sh` for a 40: it would only report the steps as done.

**Whenever something looks wrong** (RViz shows no robot, a cycle fails, a recording is empty, or the machine was restarted), run `status.sh` first, before reading logs or guessing. After a restart a pod can be Running but stuck, and only the health checks catch it.

### Part C: the viewer (`setup/03_viewer/README.md`)

1. Copy and start it:

   ```bash
   ssh omts-sim 'mkdir -p ~/workshop_setup/viewer'
   scp setup/03_viewer/{Containerfile,start.sh,viewer.sh} omts-sim:~/workshop_setup/viewer/
   ssh omts-sim 'cd ~/workshop_setup/viewer && ./viewer.sh'
   ```

   The first run builds a container image (~2 minutes). After a restart of the machine, rerun `viewer.sh`.
2. Give the user these two steps; the port forward has to run on *their* laptop:
   - `ssh -N -L 6080:localhost:6080 omts-sim` (leave it running)
   - Open `http://localhost:6080/vnc.html?autoconnect=1&resize=scale`
3. Never make port 6080 public: the viewer has no password.

### Part D: perception (`setup/04_perception/README.md`)

1. Copy and run the script. Allow up to 15 minutes for the command:

   ```bash
   ssh omts-sim 'mkdir -p ~/workshop_setup/perception'
   scp setup/04_perception/perception.sh omts-sim:~/workshop_setup/perception/
   ssh omts-sim 'cd ~/workshop_setup/perception && ./perception.sh'
   ```

2. Act on the exit code. 0 means done. 30 means the user must log in (see the table above); then run it again. 1 means a step failed; read the printed log lines and match them to [Known problems](#known-problems).
3. Verify with one cycle (about 2 minutes; it must print `Execution successful`):

   ```bash
   ssh omts-sim 'cd ~/intrinsic-omts && bazel run //src:omts_app -- --address=localhost:17080 --config=configs/omts/app_config.yaml --num_cycles=1'
   ```

### Done

`ssh omts-sim 'cd ~/workshop_setup && ./status.sh'` prints `Everything is set up.` and exits 0, the user sees the robot in their browser (Part C), and one cycle prints `Execution successful` (Part D). Tell the user, and remind them to stop the machine when they're not using it (`nebius compute instance stop --id "$VM_ID"`, from `setup/01_nebius_vm/README.md`).

## Known problems

| Symptom | Cause | Fix |
| --- | --- | --- |
| `pricing model must be specified for a preemptible instance` or `only "fail" recovery policy is supported` | A preemptible flag is missing from `instance create` | Use all three: `--preemptible-on-preemption STOP --follows-spot-price --recovery-policy fail` |
| `nebius` login page ends on "refused to connect" | The browser is on a different machine than the terminal | Forward the port in the link's `redirect_uri`: `ssh -N -L <port>:127.0.0.1:<port> <host>`, then reload |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` | The machine has a dynamic public IP that was released while it was stopped; another machine now has that address | Never accept the new key or edit `known_hosts`. Start the machine, make its IP static and update `~/.ssh/config`, as in the Troubleshooting table of `setup/01_nebius_vm/README.md`. |
| `ssh: connect to host ... timed out` | The machine is stopped (preemptible machines can be stopped at any time) or booting | Check: `nebius compute instance get --id "$VM_ID" --format jsonpath='{.status.state}'`. If `STOPPED`, run `nebius compute instance start --id "$VM_ID"`, wait 30 seconds, then rerun `setup.sh`. |
| Step 3: `cp: cannot open '/etc/rancher/k3s/k3s.yaml' ... Permission denied` | The `adm` group isn't active in this login | Rerun `setup.sh` in a new SSH session |
| `simulation did not come up` | The deployment didn't become healthy within 5 minutes | Rerun `setup.sh`; it redeploys. If it repeats, report `kubectl get pods -n app-resources` to the user. |
| `nvidia-pose-estimator-service` restarting | Its model files come in step 04 | Expected before step 04; run `perception.sh` |
| RViz shows no robot, or recordings have no `/tf`; `status.sh` says `ros_bridge: NOT ok` | The ROS bridge came up stuck after a restart: Running, but publishing nothing | The fix `status.sh` prints (delete the bridge pod; Kubernetes recreates it). Details: [After a stop or restart](../../../setup/02_intrinsic_core/README.md#after-a-stop-or-restart). |
| `Pose estimation resulted in 0 detections` | The block is out of the camera's view, or the registration is stale | Run `perception.sh`; then `inctl world reset --address=localhost:17080` on the machine and retry the cycle. Never change the prompt by re-registering by hand: the old registration silently stays (the script handles it). |
