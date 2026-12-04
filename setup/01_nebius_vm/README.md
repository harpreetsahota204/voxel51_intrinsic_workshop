# 01 · Get a GPU machine on Nebius

**Do this before the workshop.** You'll create a cloud machine with an NVIDIA L40S GPU. Later steps install Intrinsic Core on it and run a simulated robot workcell.

| | |
| --- | --- |
| Time | About 20 minutes, plus any wait for account approvals (see below) |
| Cost | About $0.90/hour while the machine runs (a *preemptible* machine, about half the regular $1.80/hour), billed per second, plus about $21/month for the 300 GB disk until you delete it, plus the static public IP (we couldn't find its price published; check the price list). Expect roughly $5 in total if you delete the machine right after the workshop. Check [nebius.com/prices](https://nebius.com/prices) for current rates. Stop the machine when you're not using it (see [Stop, start, delete](#stop-start-delete)). |
| You need | A laptop with a terminal and `ssh` (macOS, Linux, or Windows with WSL or PowerShell) |

**Done when:** `ssh omts-sim` logs you in, and the GPU check in [step 7](#7-log-in-and-check-the-machine) shows an L40S.

## Why a cloud machine?

Intrinsic Core runs only on x86-64 Linux, and its camera simulation and perception models need an NVIDIA GPU. Most laptops have neither, so we rent one:

| Setting | Value | Why |
| --- | --- | --- |
| Platform | `gpu-l40s-d` | L40S GPU, which can render the simulated cameras and run the perception models |
| Preset | `1gpu-16vcpu-96gb` | 16 CPUs make the ~50-minute build in the next step faster; 96 GB RAM is above Intrinsic's 64 GB recommendation |
| Boot disk | 300 GB, `ubuntu24.04-driverless` | Container images, model weights, and build cache need the space. The NVIDIA driver is installed in the next step by Intrinsic's own setup script. |
| Username | `intrinsic_core_user` | Matches the paths in Intrinsic's own workshop docs |
| Public IP | Static | Keeps the same address when the machine is stopped, so `ssh omts-sim` always reaches your machine. A regular (dynamic) IP is released after the machine has been stopped for an hour, and can be given to someone else's machine. Nebius deletes the IP along with the machine. |
| Pricing | Preemptible | About half price. Nebius may stop the machine when it needs the capacity. Your disk and everything on it are kept; you start it again. See [If your machine gets preempted](#if-your-machine-gets-preempted). |

## Before you start: accounts

Request these today. The Hugging Face access can take days to approve.

| Account | Used for | Lead time |
| --- | --- | --- |
| [Nebius](https://console.nebius.com) with billing set up | The GPU machine (this step) | Minutes |
| [Hugging Face](https://huggingface.co) **and access to [facebook/sam3](https://huggingface.co/facebook/sam3)** | The robot's perception model (step 04). Meta approves access requests by hand. | Can take days, so request it now |

## 1. Install the Nebius CLI and log in

On your laptop:

```bash
curl -sSL https://artifacts.nebius.cloud/cli/install.sh | bash   # answer Y to update PATH
exec -l $SHELL                                                   # reload the shell
nebius profile create     # opens a browser; pick your tenant and project
nebius iam whoami         # confirms the login worked
```

> **Browser on a different machine than your terminal?** The login page ends on "refused to connect." Forward the port shown in the link's `redirect_uri` (`ssh -N -L <port>:127.0.0.1:<port> <host>`), then reload the page.

## 2. Set your variables

Paste this into the same terminal. Every later command reads these variables.

```bash
export NEBIUS_TENANT_ID=$(nebius config get tenant-id)
export NEBIUS_PROJECT_ID=$(nebius config get parent-id)
export NEBIUS_REGION=eu-north1        # your project's region; see the note below
export VM_NAME=omts-sim
export SSH_KEY=~/.ssh/omts_nebius
```

> **Not in `eu-north1`?** Your region is in the project name in the [Nebius console](https://console.nebius.com) (for example `default-project-eu-north1`). Set `NEBIUS_REGION` to match it.

> **Opened a new terminal?** Paste this block again.

## 3. Check that you can get an L40S

New accounts may start with no GPU quota. Check yours:

```bash
nebius quotas quota-allowance get-by-name \
  --parent-id "$NEBIUS_TENANT_ID" \
  --name compute.instance.gpu.l40s \
  --region "$NEBIUS_REGION" \
  --format jsonpath='{.spec.limit}'
```

- **1 or more:** you're set.
- **0, or an error:** request L40S quota for your region in the Nebius console, and wait for approval before continuing.

Then confirm that your project offers the preset:

```bash
nebius compute platform get-by-name \
  --parent-id "$NEBIUS_PROJECT_ID" \
  --name gpu-l40s-d \
  --format jsonpath='{.spec.presets[*].name}'
```

The output should include `1gpu-16vcpu-96gb`.

## 4. Make an SSH key for this machine

A separate key keeps this workshop machine apart from your other servers:

```bash
ssh-keygen -t ed25519 -N "" -C "omts-nebius" -f "$SSH_KEY"
```

This creates two files: `~/.ssh/omts_nebius` is the private key and stays on your laptop. `~/.ssh/omts_nebius.pub` is the public key, which goes onto the machine in the next step.

## 5. Create the machine

**Billing starts when this command finishes.**

First, write the first-boot settings. This creates the `intrinsic_core_user` account and installs your public key:

```bash
cat > cloud-init.yaml <<EOF
#cloud-config
users:
  - name: intrinsic_core_user
    sudo: ALL=(ALL) NOPASSWD:ALL
    shell: /bin/bash
    ssh_authorized_keys:
      - $(cat "$SSH_KEY.pub")
EOF
```

Then find your project's network and create the machine with its boot disk:

```bash
export SUBNET_ID=$(nebius vpc subnet list --parent-id "$NEBIUS_PROJECT_ID" \
  --format jsonpath='{.items[0].metadata.id}')

nebius compute instance create \
  --parent-id "$NEBIUS_PROJECT_ID" \
  --name "$VM_NAME" \
  --resources-platform gpu-l40s-d \
  --resources-preset 1gpu-16vcpu-96gb \
  --preemptible-on-preemption STOP \
  --follows-spot-price \
  --recovery-policy fail \
  --boot-disk-managed-disk-name "$VM_NAME-boot" \
  --boot-disk-managed-disk-type network_ssd \
  --boot-disk-managed-disk-size-gibibytes 300 \
  --boot-disk-managed-disk-source-image-family-image-family ubuntu24.04-driverless \
  --boot-disk-attach-mode READ_WRITE \
  --cloud-init-user-data "$(cat cloud-init.yaml)" \
  --network-interfaces "[{\"name\": \"eth0\", \"ip_address\": {}, \"public_ip_address\": {\"static\": true}, \"subnet_id\": \"$SUBNET_ID\"}]"
```

It takes a minute or two. When it returns, the machine is running.

The three preemptible flags must be used together. Nebius rejects a preemptible machine that leaves any of them out:

| Flag | Meaning |
| --- | --- |
| `--preemptible-on-preemption STOP` | When Nebius needs the capacity, it stops the machine. It never deletes it. |
| `--follows-spot-price` | Pay the preemptible rate. For L40S this is a flat rate, about half the regular price. |
| `--recovery-policy fail` | After a preemption, the machine stays stopped until you start it. |

> **Want a machine that's never interrupted?** Replace those three lines with `--on-demand \`. It costs about twice as much (about $1.80/hour).

> **Prefer the web console?** In the [Nebius console](https://console.nebius.com), go to Compute → Virtual machines → Create, and choose the settings from the [table above](#why-a-cloud-machine): platform, preset, preemptible pricing, a 300 GB network SSD boot disk from `ubuntu24.04-driverless`, and a static public IP. Set the username to `intrinsic_core_user` and paste in the contents of `~/.ssh/omts_nebius.pub`. Then continue with step 6.

## 6. Give the machine a short name

Look up its ID (used to stop and start it) and its public IP address:

```bash
export VM_ID=$(nebius compute instance get-by-name \
  --parent-id "$NEBIUS_PROJECT_ID" --name "$VM_NAME" \
  --format jsonpath='{.metadata.id}')
export VM_IP=$(nebius compute instance get-by-name \
  --parent-id "$NEBIUS_PROJECT_ID" --name "$VM_NAME" \
  --format jsonpath='{.status.network_interfaces[0].public_ip_address.address}')
export VM_IP=${VM_IP%/*}     # drop the "/32" suffix
echo "$VM_IP"
```

Add an SSH shortcut so that `ssh omts-sim` works:

```bash
cat >> ~/.ssh/config <<EOF

Host omts-sim
    HostName $VM_IP
    User intrinsic_core_user
    IdentityFile $SSH_KEY
    ServerAliveInterval 30
EOF
```

Later steps use this name to open the robot viewer in your browser.

## 7. Log in and check the machine

```bash
ssh omts-sim
```

The first time, type `yes` to trust the machine. If the login is refused, wait 30 seconds and try again; the machine may still be booting.

On the machine, run:

```bash
lsb_release -ds; uname -m; nproc; free -g | sed -n 2p; df -h / | tail -1
lspci | grep -i nvidia
```

You should see:

```text
Ubuntu 24.04.5 LTS
x86_64
16
Mem:              94  ...
/dev/vda1       290G  ...
8d:00.0 3D controller: NVIDIA Corporation AD102GL [L40S] (rev a1)
```

`nvidia-smi` won't work yet. That's expected, because the next step installs the GPU driver.

You're done. Type `exit` to log out.

## Stop, start, delete

Run these on your laptop, with the variables from [step 2](#2-set-your-variables) and `VM_ID` from [step 6](#6-give-the-machine-a-short-name) set.

| To | Run | What it costs |
| --- | --- | --- |
| Pause between sessions | `nebius compute instance stop --id "$VM_ID"` | GPU, CPU, and RAM billing stops. The disk is still billed (about $0.03/hour). |
| Resume | `nebius compute instance start --id "$VM_ID"` | Billing resumes |
| Remove everything after the workshop | `nebius compute instance delete --id "$VM_ID"` | Nothing. The boot disk is deleted with the machine. **This erases the machine and everything on it.** |

> **Always stop the machine from your laptop**, using the command above or the console. Running `shutdown` or `halt` *on the machine* doesn't stop billing: Nebius treats it as a crash, reboots the machine, and keeps charging.

Stopping and starting each take about 25 seconds. The machine keeps its private IP, which Intrinsic Core's cluster needs, and its static public IP, so your `omts-sim` shortcut keeps working.

To check that nothing is left after deleting: `nebius compute disk list --parent-id "$NEBIUS_PROJECT_ID"` should not list `omts-sim-boot`.

## If your machine gets preempted

Nebius can stop a preemptible machine at any time, without warning. You'll notice because `ssh omts-sim` times out, or your session drops.

1. Check its state:

   ```bash
   nebius compute instance get --id "$VM_ID" --format jsonpath='{.status.state}'
   ```

2. If it prints `STOPPED`, start it again:

   ```bash
   nebius compute instance start --id "$VM_ID"
   ```

3. Wait about 30 seconds, then `ssh omts-sim`.

Your files, installed software, and build cache are all still on the disk. A build that was cut off picks up where it left off when you rerun it. Later steps explain how to bring the robot simulation back up after a restart.

If Nebius has no L40S capacity free, `start` may fail. Wait a few minutes and retry, or recreate the machine with `--on-demand` ([step 5](#5-create-the-machine)).

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `nebius` asks you to log in again | Your session expired. Run any `nebius` command and finish the login in the browser. |
| Quota check prints `0` | Request L40S quota in the Nebius console for your region, then wait for approval. |
| `ssh: connect to host ... timed out` | The machine is stopped (maybe [preempted](#if-your-machine-gets-preempted)) or still booting. Start it, wait 30 seconds, and retry. |
| `pricing model must be specified for a preemptible instance` or `only "fail" recovery policy is supported` | A preemptible flag is missing. Use all three from [step 5](#5-create-the-machine). |
| `Permission denied (publickey)` | The key on the machine doesn't match `~/.ssh/omts_nebius`. Check that `cloud-init.yaml` contained your `.pub` key (step 5). |
| `WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!` | Your machine was created with a dynamic IP, which was released while it was stopped, and that address now belongs to a different machine. **Don't connect, and don't remove the warning.** Start your machine, make its IP static (`nebius compute instance update --id "$VM_ID" --network-interfaces "[{\"name\": \"eth0\", \"ip_address\": {}, \"public_ip_address\": {\"static\": true}, \"subnet_id\": \"$SUBNET_ID\"}]"`; it works while the machine runs), then look up the new IP ([step 6](#6-give-the-machine-a-short-name)) and update `HostName` in `~/.ssh/config`. |

**Next:** [02 · Install Intrinsic Core](../02_intrinsic_core/README.md).
