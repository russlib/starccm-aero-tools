# How big, how long, how many nodes

Measured on Fir's 192-core nodes with STAR-CCM+ 20.04.007, on one team's cases. Treat
these as starting points and time your own case.

| Case | Nodes x cores | Seconds per iteration |
| --- | --- | --- |
| Full car, about 200 M cells, segregated, full run | 1 x 192 | about 10 |
| Full car, about 200 M cells, restart test | 2 x 96 | 5.57 |
| Full car, about 200 M cells, restart test | 2 x 192 | 3.85 |
| Half car, 94 M cells, segregated, restart test | 1 x 192 | 3.52 |
| Half car, 94 M cells, segregated, restart test | 2 x 192 | 1.78 |
| Half car, 93.5 M cells, coupled, restart test | 1 x 192 | 6.4 to 8.5 |
| Half car, 93.5 M cells, coupled, restart test | 2 x 192 | 3.3 to 4.3 |

- **Two nodes cost about the same as one for a half car.** They were nearly twice as fast for
  1 to 3 % more core time, so the team's launcher uses two nodes for solves that ask for
  all 192 cores. `buildPackage` itself uses one unless you set `resources.nodes`, and `make-job.mjs` always uses one. Mesh-only jobs and smaller requests use one.
- **One node slows down somewhere between 174 and 200 M cells.** Cost per cell was flat up to
  174 M and about 1.4x higher at 200 M, from the team's job timings. The likely cause is memory bandwidth; that was not proven.
- **Short restart tests can mislead.** One showed a 25 % gain that was 6 to 8 % in a full
  run, and one node pair gave a result that never repeated. Repeat on different nodes, and
  confirm on a full run before promising a saving.
- **Ask for enough time.** A 7.5 h job stopped at iteration 2,350 of 2,500, and Fir users
  cannot extend a running job.
- **Checkpoints are large:** about 58 GB each for the 200 M cell case.

## How many iterations

From 34 logs of one half-car model (steady k-omega SST, 50 to 130 km/h):

- **Drag settles early.** Stopping at about 60 to 70 % of a 2,000-iteration run, plus an offset learned from
  other runs, was within about 2 %.
- **Downforce does not.** It still wandered by 2.5 % (median) and up to 12 % at 3,000 iterations, mostly from the
  undertray. At 1,000 iterations it was 19 % too high.
- **Speed sweeps: run the two end speeds and interpolate the coefficients.** The speeds in between came out within
  0.7 % for drag and 4 % for downforce, and it saved 68 % of the compute. Scaling one speed by V squared was fine for drag but
  6 to 11 % off for downforce.
- **What did not work:** curve fitting within a run, automatic "has it settled" rules, residual limits, and coarse
  meshes for aero balance.
- Restarting from a checkpoint reproduced every printed value, so you can run part way, look, and
  extend only if needed.

