/** Shared getter-only state capture. Appended to each prepared macro, never edited per case. */
final class SavedStateContract {
  static final String STAR_BUILD = "20.04.007-R8";
  static String label(String text) {
    if (text == null || text.isEmpty() || text.length() > 256 || !text.equals(text.strip()))
      throw new IllegalArgumentException("Invalid saved-state label");
    for (int i = 0; i < text.length(); i++) {
      char c = text.charAt(i);
      if (Character.isISOControl(c)) throw new IllegalArgumentException("Control character in saved-state label");
      if (Character.isHighSurrogate(c)) {
        if (++i >= text.length() || !Character.isLowSurrogate(text.charAt(i))) throw new IllegalArgumentException("Invalid label Unicode");
      } else if (Character.isLowSurrogate(c)) throw new IllegalArgumentException("Invalid label Unicode");
    }
    return text;
  }
  static String quote(String text) {
    return "\"" + text.replace("\\", "\\\\").replace("\"", "\\\"") + "\"";
  }
  static String row(String... fields) {
    java.util.List<String> values = new java.util.ArrayList<>();
    for (String field : fields) values.add(quote(label(field)));
    return "[" + String.join(",", values) + "]";
  }
  static String digest(java.util.List<String> rows) throws Exception {
    java.util.List<String> ordered = new java.util.ArrayList<>(rows);
    java.util.Collections.sort(ordered);
    java.security.MessageDigest hash = java.security.MessageDigest.getInstance("SHA-256");
    hash.update("AERO_SAVED_COMPATIBILITY_V1\n".getBytes(java.nio.charset.StandardCharsets.UTF_8));
    for (String row : ordered) hash.update((row + "\n").getBytes(java.nio.charset.StandardCharsets.UTF_8));
    return java.util.HexFormat.of().formatHex(hash.digest());
  }
  static final class State {
    int iteration;
    boolean initialized;
    boolean physicsReady = true;
    long cells;
    String representationClass = "", representationName = "", compatibility;
    java.util.List<String> rows = new java.util.ArrayList<>();
    String json() {
      return "{\"schema\":1,\"saved_iteration\":" + iteration + ",\"initialized\":" + initialized
        + ",\"cells\":" + cells + ",\"physics_ready\":" + physicsReady + ",\"representation_class\":" + quote(representationClass)
        + ",\"representation_name\":" + quote(representationName) + ",\"compatibility_sha256\":" + quote(compatibility)
        + ",\"compatibility_entries\":" + rows.size() + "}";
    }
  }
  static State capture(star.common.Simulation sim) throws Exception {
    State state = new State();
    state.iteration = sim.getSimulationIterator().getCurrentIteration();
    state.initialized = sim.getSolution().isInitialized();
    if (state.iteration < 0) throw new IllegalStateException("Unknown saved iteration");
    for (star.common.Representation representation : sim.getRepresentationManager().getObjects()) {
      if (representation instanceof star.common.FvRepresentation && representation.getPresentationName().equals("Volume Mesh")) {
        if (!state.representationName.isEmpty()) throw new IllegalStateException("Ambiguous Volume Mesh representation");
        state.representationClass = label(representation.getClass().getName());
        state.representationName = label(representation.getPresentationName());
        state.cells = ((star.common.FvRepresentation)representation).getCellCount();
        if (state.cells < 0 || state.cells > 9007199254740991L) throw new IllegalStateException("Invalid saved mesh count");
      }
    }
    java.util.Set<String> continuumNames = new java.util.HashSet<>();
    java.util.Map<String,Boolean> physicsComplete = new java.util.HashMap<>();
    for (star.common.Continuum continuum : sim.getContinuumManager().getObjects()) {
      String name = label(continuum.getPresentationName());
      if (!continuumNames.add(name)) throw new IllegalStateException("Ambiguous continuum name");
      state.rows.add(row("continuum", name, continuum.getClass().getName()));
      if (continuum instanceof star.common.PhysicsContinuum) {
        state.rows.add(row("active", name, String.valueOf(((star.common.PhysicsContinuum)continuum).getIsActive())));
        physicsComplete.put(name, ((star.common.PhysicsContinuum)continuum).getIsActive());
      }
      int models = 0;
      for (Object model : continuum.getModelManager().getObjects()) { state.rows.add(row("model", name, model.getClass().getName())); models++; }
      if (models == 0) { state.rows.add(row("models-absent", name)); if (physicsComplete.containsKey(name)) physicsComplete.put(name, false); }
    }
    if (continuumNames.isEmpty()) state.rows.add(row("continua-absent"));
    if (physicsComplete.isEmpty()) state.physicsReady = false;
    int solvers = 0;
    for (Object solver : sim.getSolverManager().getObjects()) { state.rows.add(row("solver", solver.getClass().getName())); solvers++; }
    if (solvers == 0) { state.rows.add(row("solvers-absent")); state.physicsReady = false; }
    java.util.Set<String> regions = new java.util.HashSet<>();
    for (star.common.Region region : sim.getRegionManager().getRegions()) {
      String name = label(region.getPresentationName());
      star.common.PhysicsContinuum physics = region.getPhysicsContinuum();
      if (!regions.add(name)) throw new IllegalStateException("Ambiguous region name");
      if (physics == null) {
        state.rows.add(row("region-unassigned", name, region.getRegionType().getClass().getName()));
        state.physicsReady = false;
      } else {
        if (!continuumNames.contains(physics.getPresentationName())) throw new IllegalStateException("Unknown region physics mapping");
        state.rows.add(row("region", name, region.getRegionType().getClass().getName(), physics.getPresentationName(), physics.getClass().getName()));
        if (!Boolean.TRUE.equals(physicsComplete.get(physics.getPresentationName()))) state.physicsReady = false;
      }
    }
    if (regions.isEmpty()) { state.rows.add(row("regions-absent")); state.physicsReady = false; }
    if (state.rows.size() > 2000) throw new IllegalStateException("Unsupported compatibility inventory size");
    state.compatibility = digest(state.rows);
    return state;
  }
  static void requireReviewed(State actual, java.util.Properties properties) {
    if (!"1".equals(properties.getProperty("state.schema")) || !STAR_BUILD.equals(properties.getProperty("star.build"))
        || actual.iteration != Integer.parseInt(properties.getProperty("state.iteration"))
        || actual.cells != Long.parseLong(properties.getProperty("state.cells"))
        || !actual.representationClass.equals(properties.getProperty("state.representation.class"))
        || !actual.representationName.equals(properties.getProperty("state.representation.name"))
        || !java.util.Arrays.asList("true","false").contains(properties.getProperty("state.physics.ready"))
        || actual.physicsReady != Boolean.parseBoolean(properties.getProperty("state.physics.ready"))
        || !actual.compatibility.equals(properties.getProperty("state.compatibility.sha256")))
      throw new IllegalStateException("Loaded private source does not match reviewed saved state/build contract");
    // isInitialized is diagnostic: a valid positive-iteration restart can report false.
  }
}
