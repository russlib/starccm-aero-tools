import star.common.*;
import java.nio.file.*;
import java.util.UUID;

/**
 * First paid test on one computer: advance a COPY by exactly 5 iterations, save under a new name, stop.
 *
 *   starccm+ [licence options] -np N -batch SmallSolve.java copy.sim
 *
 * It worked only if the program exits with 0 and this run's log contains SMALL_SOLVE_OK. That means the solver
 * advanced and saved, not that the answer is right. Time it from outside too: starting STAR-CCM+ and loading
 * the file can take longer than the 5 iterations. For steady cases that already have a volume mesh.
 */
public class SmallSolve extends StarMacro {
  private static final int ITERATIONS = 5;

  @Override public void execute() {
    Simulation sim = getActiveSimulation();
    try {
      Path result = Paths.get(sim.getSessionDir()).resolve("small-solve.sim");
      if (Files.exists(result)) throw new IllegalStateException("small-solve.sim already exists. Move it first.");
      SimulationIterator iterator = sim.getSimulationIterator();
      stopAutoSave(iterator.getAutoSave(), result.resolveSibling("no-checkpoint-" + UUID.randomUUID()));
      int start = iterator.getCurrentIteration();
      sim.println("SMALL_SOLVE_START: iteration " + start);
      long began = System.nanoTime();
      iterator.step(ITERATIONS);
      double seconds = (System.nanoTime() - began) / 1e9;
      int end = iterator.getCurrentIteration();
      sim.println("SMALL_SOLVE_END: iteration " + end + ", " + String.format("%.1f", seconds) + " s");
      if (end != start + ITERATIONS)
        throw new IllegalStateException("Expected iteration " + (start + ITERATIONS) + ". A stopping criterion may already be met.");
      sim.saveState(result.toString());
      if (!Files.isRegularFile(result) || Files.size(result) == 0) throw new IllegalStateException("small-solve.sim was not saved.");
      sim.println("SMALL_SOLVE_OK: saved " + result);
    } catch (Exception error) {
      sim.println("SMALL_SOLVE_FAILED: " + error);
      throw new RuntimeException(error);
    }
  }

  /** Otherwise STAR-CCM+ can save over the file it opened. */
  private static void stopAutoSave(AutoSave save, Path neverCreated) {
    save.setAutoSaveBatch(false);
    save.setAutoSaveMesh(false);
    save.setCheckpoint(false);
    // A leftover trigger file in the old place could still ask for a checkpoint.
    save.setCheckpointFilepath(neverCreated.toString());
    // Set by set: AutoSave.setEnabled() itself fails when a file has more than one autosave set.
    for (AutoSaveFileSet set : save.getAutoSaveFileSetManager().getObjects()) {
      set.setEnabled(false);
      set.getStarUpdate().setEnabled(false);
      if (set.getEnabled() || set.getStarUpdate().getEnabled()) throw new IllegalStateException("Autosave is still on.");
    }
    if (save.getAutoSaveBatch() || save.getAutoSaveMesh() || save.getCheckpoint())
      throw new IllegalStateException("Autosave is still on.");
  }
}
