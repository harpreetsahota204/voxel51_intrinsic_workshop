# Training

Fine-tunes the perception model on the curated images and exports it for the workcell. The notebook isn't written yet. What is here so far is the test set every model is scored on.

## The held-out test set

The test images are the photos the robot's own camera took in simulated cycles, one per cycle: the exact image the pose estimator looked at before the pick. Each is labeled with the part's box and mask, worked out from where the simulator really had the camera and the part, so the labels don't come from any model.

They are held out: none of them may go into a training set. Training images come from the renderer (`synthetic_data/render_part.py`), so a model scored here has never seen the robot's view of the cell. Every model, the zero-shot baseline and each fine-tuned one, is scored on the same images.

Build it from cycles recorded with [`recorder/record_cycle.sh`](../recorder/README.md), for a part checked with `check_part.py`:

```bash
uv run make_sim_test_set.py $RECORDINGS_DIR/episodes --perception $RECORDINGS_DIR/perception \
  --part-dir ../synthetic_data/parts/<name> --out test_sets/<name>
```

It needs the pose estimator's debug dumps, which `record_cycle.sh` collects; a cycle without one is skipped. It takes about 1.5 s per cycle on a CPU. What it writes to `test_sets/<name>/`:

| File | What it holds |
| --- | --- |
| `images/<episode>.png` | The test images, as the camera took them |
| `annotations.json` | The true labels: COCO instance segmentation (box and mask), in the same layout as the renderer's `coco_annotations.json`, so one loader reads both |
| `zero_shot_predictions.json` | The zero-shot model's own boxes, masks and scores on the same images, as COCO annotations with a `score`. Load them as the `zero_shot` predictions, next to a fine-tuned model's |
| `metadata.json` | Per image: the cycle's outcome (`status`, `pose_ok`, ADD-S), how much of the part shows (`visib_fract`), the alignment checks below, and the IoU of the zero-shot model's top mask with the true mask |
| `contact_sheet.png` | A crop around the part in every image, the true mask outlined in green and the zero-shot box in red. Open it and check the outlines sit on the part |

How the labels are made:

- **The image** is the dump's `detection_view_rgb.png`. A failed estimate is retried with a new dump, so the cycle's last dump is the one used.
- **The poses** of the camera (on the robot's wrist) and the part come from the simulator's `/sim/tf` in the cycle's recording, at the moment of the estimate. The camera's pose is checked against the one in the dump (`camera_check_mm`), and the part must not have moved while the camera sat still (`part_motion_mm`). `pose_checks_ok` is false if either is over 1 mm.
- **The mask** is the part's mesh drawn at its true pose with the camera's lens. Pixels where the camera's depth image saw something more than 1 cm in front of the part, such as the gripper, are left out: the mask and box cover what the camera sees, as in the renders. Where the part shows, the depth image should match the drawn part; `depth_match_mm` is the median difference.

Rerunning rebuilds the whole set from every finished episode. To grow it, record more cycles and run it again; for a new part, record its cycles and point `--part-dir` at its folder.
