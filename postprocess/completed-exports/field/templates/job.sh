#!/bin/bash
# Mutable visualization session only on a distinct verified temporary copy.
#SBATCH --job-name=result-sweep-@@SOURCE_JOB@@
#SBATCH --account=def-yourpi_cpu
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=1
#SBATCH --cpus-per-task=@@ALLOCATED_CPUS@@
#SBATCH --mem=@@MEMORY_GIB@@G
#SBATCH --time=@@TIME_LIMIT@@
#SBATCH --output=result-sweep-%j.out
set -euo pipefail
umask 077
cd "${SLURM_SUBMIT_DIR:?}"
PACKAGE_DIR="$PWD"
: "${SLURM_JOB_ID:?}" "${SLURM_TMPDIR:?}" "${AERO_EXPORT_MODE:?Explicit preview or render required}"
: "${AERO_SWEEP_ID:?Explicit source-bound target required}"
test "$AERO_SWEEP_ID" = "@@TARGET@@"
case "$AERO_EXPORT_MODE" in preview|render) ;; *) exit 2 ;; esac
test "${SLURM_JOB_NUM_NODES:?}" -eq 1
test "${SLURM_CPUS_PER_TASK:?}" -eq @@ALLOCATED_CPUS@@
test "${SLURM_MEM_PER_NODE:?}" -eq @@MEMORY_MIB@@
# Billed cap: max(CPUs, memory / ~3.9 GiB) * hours = @@CORE_HOUR_CAP@@ core-equivalent-hours.
# Refuse a command-line time override that exceeds the package's allocation cap.
test "${SLURM_JOB_END_TIME:?}" -gt "${SLURM_JOB_START_TIME:?}"
test "$((SLURM_JOB_END_TIME - SLURM_JOB_START_TIME))" -le @@ALLOCATION_SECONDS@@
RANKS=@@MPI_RANKS@@
RENDER_THREADS=16
CLIENT_RESERVE=8
test $((RANKS + RENDER_THREADS + CLIENT_RESERVE)) -le "$SLURM_CPUS_PER_TASK"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 LP_NUM_THREADS=1
export AERO_SOURCE_SHA256=@@SOURCE_SHA256@@
PRIVATE_PACKAGE="$(realpath -- "$SLURM_TMPDIR")/result-sweep-package-${SLURM_JOB_ID}"
RUNTIME_FILES=(job.sh ExportResultSweep4K.java source_guard.py run_render.py resource_usage.py encode.sh encode_video.py manifest.json "contracts/$AERO_SWEEP_ID.json")
if test "$(realpath -- "${BASH_SOURCE[0]}")" != "$PRIVATE_PACKAGE/job.sh"; then
  mkdir "$PRIVATE_PACKAGE"
  mkdir "$PRIVATE_PACKAGE/contracts"
  (cd "$PACKAGE_DIR"; sha256sum "${RUNTIME_FILES[@]}") > "$PRIVATE_PACKAGE/package.sha256"
  for file in "${RUNTIME_FILES[@]}"; do cp -- "$PACKAGE_DIR/$file" "$PRIVATE_PACKAGE/$file"; chmod 400 "$PRIVATE_PACKAGE/$file"; done
  chmod 400 "$PRIVATE_PACKAGE/package.sha256"
  (cd "$PRIVATE_PACKAGE"; sha256sum -c package.sha256)
  export AERO_RUNTIME_PACKAGE_SHA256
  AERO_RUNTIME_PACKAGE_SHA256=$(sha256sum "$PRIVATE_PACKAGE/package.sha256" | cut -d ' ' -f 1)
  export PYTHONDONTWRITEBYTECODE=1
  exec bash "$PRIVATE_PACKAGE/job.sh"
fi
: "${AERO_RUNTIME_PACKAGE_SHA256:?Frozen runtime package required}"
test "$(sha256sum "$PRIVATE_PACKAGE/package.sha256" | cut -d ' ' -f 1)" = "$AERO_RUNTIME_PACKAGE_SHA256"
(cd "$PRIVATE_PACKAGE"; sha256sum -c package.sha256)
PACKAGE_DIR="$PRIVATE_PACKAGE"
export AERO_MACRO_SOURCE="$PRIVATE_PACKAGE/ExportResultSweep4K.java"
export AERO_PRIVATE_SESSION="$SLURM_TMPDIR/result-sweep-session-${SLURM_JOB_ID}"
mkdir -m 700 "$AERO_PRIVATE_SESSION"
export AERO_STAGED_INPUT="$AERO_PRIVATE_SESSION/input.sim"
export AERO_MACRO_SHA256
AERO_MACRO_SHA256=$(sha256sum "$AERO_MACRO_SOURCE" | cut -d ' ' -f 1)
export AERO_RENDER_OUTPUT="$SLURM_SUBMIT_DIR/${AERO_EXPORT_MODE}-${SLURM_JOB_ID}"
export AERO_TARGET_CONTRACT="$PRIVATE_PACKAGE/contracts/$AERO_SWEEP_ID.json"
export AERO_TARGET_CONTRACT_SHA256
AERO_TARGET_CONTRACT_SHA256=$(sha256sum "$AERO_TARGET_CONTRACT" | cut -d ' ' -f 1)
# Refuse reuse, including previously failed output directories.
mkdir "$AERO_RENDER_OUTPUT"
python3 "$PACKAGE_DIR/source_guard.py" output "$AERO_RENDER_OUTPUT"
cp -- "$PRIVATE_PACKAGE/package.sha256" "$AERO_RENDER_OUTPUT/package.sha256"
python3 - <<'PY'
import json, os
from pathlib import Path
keys = ('SLURM_JOB_ID', 'SLURM_JOB_NUM_NODES', 'SLURM_CPUS_PER_TASK', 'SLURM_MEM_PER_NODE')
data = {k: os.environ[k] for k in keys}
data.update(mpi_ranks=@@MPI_RANKS@@, render_threads=16, client_helper_cpu_reserve=8, gpu=False)
(Path(os.environ['AERO_RENDER_OUTPUT'])/'allocation.json').write_text(json.dumps(data, sort_keys=True)+'\n')
PY
if test "$AERO_EXPORT_MODE" = render && test "${AERO_AUTO_ACCEPT:-0}" != 1; then
  : "${AERO_APPROVED_CONFIG:?Path to reviewed preview render-config.json required}" "${AERO_APPROVED_CONFIG_SHA256:?Exact reviewed config SHA required}"
  cp -- "$AERO_APPROVED_CONFIG" "$PRIVATE_PACKAGE/approved-render-config.json"
  AERO_APPROVED_CONFIG="$PRIVATE_PACKAGE/approved-render-config.json"
  chmod 400 "$AERO_APPROVED_CONFIG"
  test "$(sha256sum "$AERO_APPROVED_CONFIG" | cut -d ' ' -f 1)" = "$AERO_APPROVED_CONFIG_SHA256"
  export AERO_APPROVED_CONFIG AERO_APPROVED_CONFIG_SHA256
fi
python3 "$PACKAGE_DIR/source_guard.py" space "$SLURM_TMPDIR" "$AERO_RENDER_OUTPUT"
python3 "$PACKAGE_DIR/source_guard.py" source > "$AERO_RENDER_OUTPUT/source.before.json"
# Recheck the original on success and failure. Failure never produces job-complete.
finish() {
  code=$?
  trap - EXIT
  if ! python3 "$PACKAGE_DIR/source_guard.py" source > "$AERO_RENDER_OUTPUT/source.after.json"; then code=1; fi
  if ! cmp -s "$AERO_RENDER_OUTPUT/source.before.json" "$AERO_RENDER_OUTPUT/source.after.json"; then code=1; fi
  if ! python3 "$PACKAGE_DIR/source_guard.py" copy "$AERO_STAGED_INPUT" > "$AERO_RENDER_OUTPUT/staged-copy.after.json"; then code=1; fi
  if ! cmp -s "$AERO_RENDER_OUTPUT/staged-copy.json" "$AERO_RENDER_OUTPUT/staged-copy.after.json"; then code=1; fi
  if test "$(sha256sum "$AERO_MACRO_SOURCE" | cut -d ' ' -f 1)" != "$AERO_MACRO_SHA256"; then code=1; fi
  if test "$(sha256sum "$PRIVATE_PACKAGE/package.sha256" | cut -d ' ' -f 1)" != "$AERO_RUNTIME_PACKAGE_SHA256"; then code=1; fi
  if ! (cd "$PRIVATE_PACKAGE"; sha256sum -c package.sha256); then code=1; fi
  if test "$code" -eq 0 && test -f "$AERO_RENDER_OUTPUT/${AERO_EXPORT_MODE}-complete"; then
    python3 - <<'PY'
import json, os
from pathlib import Path
p = Path(os.environ['AERO_RENDER_OUTPUT'])
data = json.loads((p/'source.after.json').read_text())
data.update(mode=os.environ['AERO_EXPORT_MODE'], sweep_id=os.environ['AERO_SWEEP_ID'], target_contract_sha256=os.environ['AERO_TARGET_CONTRACT_SHA256'], render_config_sha256=(p/'render-config.sha256').read_text().strip(),
            runtime_package_sha256=os.environ['AERO_RUNTIME_PACKAGE_SHA256'],
            executed_macro_sha256=os.environ['AERO_MACRO_SHA256'], allocated_cpus=int(os.environ['SLURM_CPUS_PER_TASK']),
            allocated_memory_MiB=int(os.environ['SLURM_MEM_PER_NODE']))
(p/'job-complete').write_text(json.dumps(data, sort_keys=True)+'\n')
PY
  fi
  exit "$code"
}
trap finish EXIT
SOURCE=@@SOURCE_PATH@@
test ! -e "$AERO_STAGED_INPUT"
cp --reflink=never -- "$SOURCE" "$AERO_STAGED_INPUT"
chmod 600 "$AERO_STAGED_INPUT"
python3 "$PACKAGE_DIR/source_guard.py" copy "$AERO_STAGED_INPUT" > "$AERO_RENDER_OUTPUT/staged-copy.json"
module load StdEnv/2023 starccm/20.04.007-R8
if ! source "$HOME/.config/starccm/pod-env.sh" >/dev/null 2>&1; then
  printf '%s\n' 'Existing STAR license environment could not be loaded' >&2
  exit 1
fi
export STARNOFLEXLMRC=1 STARCCM_TMP="$SLURM_TMPDIR"
printf '%s:%s\n' "$(hostname)" "$RANKS" > "$SLURM_TMPDIR/result-sweep-machinefile"
# STAR's default core binding (bandwidth) can stack ranks on a few cores
# of a partial-node Slurm cpuset (job 1816638 put 160 ranks on 16 cores, all
# inside its cpuset). Keep it on a whole node; on a partial node turn binding
# off so the kernel places the ranks across the job's cpuset.
cpus_allowed="$(env -u OMP_NUM_THREADS -u OMP_THREAD_LIMIT nproc)"
cpus_online="$(getconf _NPROCESSORS_ONLN)"
star_cpubind=bandwidth
if test "$cpus_allowed" -lt "$cpus_online"; then star_cpubind=off; fi
printf 'STAR_CPUBIND=%s cpus_allowed=%s cpus_online=%s\n' "$star_cpubind" "$cpus_allowed" "$cpus_online"
# Only this verified private copy is passed to STAR. The private working directory
# also contains any unexpected default output; autosave is disabled in the macro.
cd "$AERO_PRIVATE_SESSION"
python3 "$PACKAGE_DIR/run_render.py" starccm+ -power -noretry -licpath "$CDLMD_LICENSE_FILE" \
 -np "$RANKS" -mpi openmpi40 -cpubind "$star_cpubind" -machinefile "$SLURM_TMPDIR/result-sweep-machinefile" \
 -graphics mesa -rgraphics mesa -rr server -rrthreads "$RENDER_THREADS" \
 -jvmargs "-Xmx8G -Djava.io.tmpdir=$SLURM_TMPDIR" -nbuserdir "$SLURM_TMPDIR/result-sweep-client" \
 -batch "$AERO_MACRO_SOURCE" "$AERO_STAGED_INPUT" > "$AERO_RENDER_OUTPUT/star.log" 2>&1
test -f "$AERO_RENDER_OUTPUT/${AERO_EXPORT_MODE}-complete"
