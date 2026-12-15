# 03 · Watch the robot in your browser

**After [02 · Install Intrinsic Core](../02_intrinsic_core/README.md).** One script starts RViz, the 3D viewer for the simulated workcell, on your Nebius machine. You open it in your laptop's browser.

| | |
| --- | --- |
| Time | About 2 minutes the first time (building the viewer), seconds after that |
| Cost | Nothing extra: it runs on the machine you already have |
| You need | `./status.sh` from step 02 prints `Everything is set up.` |

**Done when:** your browser shows the UR5e arm next to the CNC machine, like this:

![RViz showing the OMTS workcell: a UR5e arm, the CNC enclosure, and the raw stock block on the table](rviz.png)

## What you're looking at

RViz shows what the robot software *believes* the world looks like (Intrinsic calls this the belief world): the arm, its gripper, the CNC machine, and the block it will pick. When the robot moves, RViz moves with it.

| Panel | Shows |
| --- | --- |
| 3D view | The workcell. Left-drag to orbit, middle-drag (or Shift + left-drag) to pan, scroll to zoom. |
| Image (top left) | What the camera detected. It says "No Image" until perception runs in step 04. |
| Displays (left) | What's drawn. Leave it as is. |

## Run it

1. Copy the viewer to the machine. From this repo's folder on your laptop:

   ```bash
   ssh omts-sim 'mkdir -p ~/workshop_setup/viewer'
   scp setup/03_viewer/{Containerfile,start.sh,viewer.sh} omts-sim:~/workshop_setup/viewer/
   ```

2. Start it:

   ```bash
   ssh omts-sim 'cd ~/workshop_setup/viewer && ./viewer.sh'
   ```

3. Forward the viewer's port to your laptop. Leave this running:

   ```bash
   ssh -N -L 6080:localhost:6080 omts-sim
   ```

4. Open <http://localhost:6080/vnc.html?autoconnect=1&resize=scale> in your browser.

To stop it: `ssh omts-sim '~/workshop_setup/viewer/viewer.sh stop'`. After the machine restarts, run step 2 again.

## How it works

| Piece | Why |
| --- | --- |
| A container, run with podman | Intrinsic's RViz instructions use ROS 2 Lyrical, which is only packaged for Ubuntu 26.04. Your machine runs 24.04, so RViz runs in a 26.04 container. Podman, not Docker: Docker rewrites the firewall rules that Intrinsic Core's cluster relies on. |
| A virtual screen and noVNC | The machine has no monitor. RViz draws on a virtual screen, and noVNC shows that screen in a browser tab. |
| `localhost` only, plus an SSH port forward | The viewer has no password, so it isn't reachable from the internet. Only your SSH connection can reach it. |
| OMTS's RViz layout | The displays come from the layout Intrinsic made for its OMTS workshop. |

## Troubleshooting

| Problem | Fix |
| --- | --- |
| Browser says it can't connect | The port forward ([Run it](#run-it), step 3) isn't running, or `viewer.sh` wasn't run since the machine restarted. |
| `bind: Address already in use` on your laptop | Something else uses port 6080. Use `-L 6081:localhost:6080` and open `localhost:6081` instead. |
| RViz shows no robot, or **Frame [root] does not exist** | Intrinsic's ROS bridge is stuck, which happens after a restart. Run `ssh omts-sim '~/workshop_setup/status.sh'`: it prints the fix. See [After a stop or restart](../02_intrinsic_core/README.md#after-a-stop-or-restart). |
| Blank screen in the browser | RViz is starting or restarting. Wait 10 seconds. If it stays blank, run `viewer.sh` again. |

**Next:** [04 · Perception](../04_perception/README.md).
