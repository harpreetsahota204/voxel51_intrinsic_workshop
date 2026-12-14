# OMTS grasp candidates (copied)

`candidates.py` is copied unchanged from Intrinsic's [OMTS](https://github.com/intrinsic-ai/intrinsic-omts), file `src/grasping/candidates.py` at commit [`8013d28`](https://github.com/intrinsic-ai/intrinsic-omts/blob/8013d287a07fbd4e3972965b94435f5a85f9f845/src/grasping/candidates.py). It is licensed under the Apache License 2.0 (`LICENSE` in this folder).

It is the first stage of OMTS's mesh grasp planner: it finds top-down grips a parallel-jaw gripper can close on. `check_part.py` uses it so a part is judged by the same rules the robot uses. It is copied because the OMTS release that `setup/02_intrinsic_core` installs predates it.
