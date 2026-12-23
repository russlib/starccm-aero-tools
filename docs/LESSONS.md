# Failures to avoid

What went wrong for the team and what fixed it. These come from one car, one cluster and STAR-CCM+ 20.04.007,
so treat them as things to check, not rules.

## Starting and submitting

| What happened | What to do |
| --- | --- |
| With `-np` on WSL2, STAR-CCM+ hung at full CPU. | Start it with `-fabric tcp`. |
| A 160-core job on a shared node ran about three times slower: STAR-CCM+ packed all ranks onto 16 cores. | On part of a node, use `-cpubind off`. Keep the default on whole nodes. |
| A connection dropped during submission and nobody knew whether the job existed. | Look for it in the scheduler. Never submit again to find out. |
| Submissions failed while the login node was overloaded, although quota was fine. | Wait for the load to drop, then submit fresh. |
| Jobs kept failing within minutes on the same few nodes. | Compare `NodeList` in `sacct` and exclude those nodes. |
| The SSH session looked connected while the cluster refused new sessions. | Run one real command with a time limit before trusting it. |

## Meshing and solving

| What happened | What to do |
| --- | --- |
| A saved solution was rejected because `isInitialized` was false. | That flag does not mean the solution is missing. Check the iteration, cells and a known report value. |
| A normal exit was taken as a finished run. | Check that it reached the target iteration and saved the final file. |
| A job ran out of time just before its last iteration. | Ask for spare time. Many clusters do not let you extend a running job. |
| Downforce at 1,000 iterations was far from its value at 3,000. | Do not quote early downforce. Drag settles much sooner. |
| A speed gain from a short restart test shrank in a full run. | Repeat it on other nodes, then confirm on a full run. |

## Reading results

| What happened | What to do |
| --- | --- |
| Reports named "Full Car" held forces for half a car. | Check the symmetry plane, direction, reference area and units before quoting a number. |
| Radiator reports read zero because they selected leftover zero-area walls. | Check that the reported area is not zero. |
| An export opened with `-readonly` made no frames, because scenes could not change. | Render from a throwaway copy with autosave off. |
| A slice plane started outside the half domain. | Measure the fluid region's bounds instead of assuming them. |
| Images changed style between files because displayers used "Automatic". | Set the contour style explicitly, and look at a few preview frames before the full render. |
