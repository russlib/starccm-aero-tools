#!/bin/bash
#SBATCH --job-name=@@JOB_NAME@@
#SBATCH --comment='@@COMMENT@@'
#SBATCH --account=@@ACCOUNT@@
#SBATCH --nodes=1
#SBATCH --no-requeue
#SBATCH --ntasks-per-node=1
#SBATCH --cpus-per-task=@@CORES@@
#SBATCH --mem=@@RAM@@G
#SBATCH --time=@@WALLTIME@@
#SBATCH --output=slurm-%j.out
set -eo pipefail
umask 077
cd "${SLURM_SUBMIT_DIR:?}"
PACKAGE_DIR="$PWD"
test "${SLURM_JOB_NUM_NODES:?}" -eq 1
test "${SLURM_CPUS_PER_TASK:?}" -eq @@CORES@@
test "${SLURM_MEM_PER_NODE:?}" -ge $((@@RAM@@ * 1024))
test -d "${SLURM_TMPDIR:?}"
test -r "$HOME/.config/starccm/pod-env.sh"
python3 guard.py package
python3 guard.py space "$SLURM_TMPDIR" "$PACKAGE_DIR"
export FIR_RESULTS="$PACKAGE_DIR/results/${SLURM_JOB_ID:?}"
mkdir -p "$PACKAGE_DIR/results"
mkdir "$FIR_RESULTS"
python3 guard.py input > "$FIR_RESULTS/input.before.json"
signalled=0
run_pid=
finish() {
  code=$?
  trap - EXIT
  trap 'signalled=1' TERM
  if test "$signalled" -ne 0 && test "$code" -eq 0; then code=143; fi
  if ! python3 "$PACKAGE_DIR/guard.py" input > "$FIR_RESULTS/input.after.json"; then code=1; fi
  if ! cmp -s "$FIR_RESULTS/input.before.json" "$FIR_RESULTS/input.after.json"; then code=1; fi
  if ! python3 "$PACKAGE_DIR/guard.py" package; then code=1; fi
  if test -n "${FIR_STAGED_INPUT:-}"; then
    if ! python3 "$PACKAGE_DIR/guard.py" snapshots; then code=1; fi
  fi
  if test "$signalled" -ne 0 && test "$code" -eq 0; then code=143; fi
  if test "$code" -eq 0 && test "$signalled" -eq 0; then
    if ! python3 "$PACKAGE_DIR/guard.py" complete; then code=1; fi
  fi
  if test "$signalled" -ne 0 && test "$code" -eq 0; then code=143; fi
  # A normal STAR exit stays validating until the preserved-input/final guards pass.
  python3 "$PACKAGE_DIR/guard.py" status "$code" || true
  exit "$code"
}
on_term() {
  signalled=1
  trap '' TERM
  if test -n "${run_pid:-}"; then
    kill -TERM "$run_pid" 2>/dev/null || true
    wait "$run_pid" 2>/dev/null || true
  fi
  exit 143
}
trap finish EXIT
trap on_term TERM
# Create the redacted solver log exclusively, then share that inode before STAR.
python3 -c 'import os; open(os.path.join(os.environ["FIR_RESULTS"], "star.log"), "x").close()'
# "yes" lets a second account (READER in monitoring_access.py) read this run's live status and solver log. It needs that
# account to exist, POSIX ACL tools, and a run folder named /scratch/USER/aero/desktop-UUID.
share_monitoring=no
if test "$share_monitoring" = yes; then
  python3 "$PACKAGE_DIR/monitoring_access.py" --results "$FIR_RESULTS"
fi
module load StdEnv/2023 starccm/20.04.007-R8 || exit $?
if ! source "$HOME/.config/starccm/pod-env.sh" >/dev/null 2>&1; then
  printf '%s\n' 'Existing private STAR licensing environment could not be loaded.' >&2
  exit 1
fi
test -n "${LM_PROJECT:-}"
test -n "${CDLMD_LICENSE_FILE:-}"
set -u
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export STARNOFLEXLMRC=1 STARCCM_TMP="$SLURM_TMPDIR"
work_dir="$(mktemp -d "$SLURM_TMPDIR/@@JOB_NAME@@-${SLURM_JOB_ID}-XXXXXXXX")"
chmod 700 "$work_dir"
cp --reflink=never -- "$PACKAGE_DIR/input.sim" "$work_dir/input.sim"
chmod 600 "$work_dir/input.sim"
cp -- "$PACKAGE_DIR/FirRun.java" "$PACKAGE_DIR/run.properties" "$PACKAGE_DIR/mesh-operations.txt" "$work_dir/"
chmod 400 "$work_dir/FirRun.java" "$work_dir/run.properties" "$work_dir/mesh-operations.txt"
export FIR_STAGED_INPUT="$work_dir/input.sim" FIR_RUN_PROPERTIES="$work_dir/run.properties" FIR_MESH_PLAN="$work_dir/mesh-operations.txt" FIR_PACKAGE_INPUT="$PACKAGE_DIR/input.sim"
python3 guard.py copy > "$FIR_RESULTS/staged-input.json"
python3 guard.py snapshots
slurm_hl2hl.py --format STAR-CCM+ > "$work_dir/machinefile"
test "$(wc -l < "$work_dir/machinefile")" -eq 1
awk -F: -v expected="$SLURM_CPUS_PER_TASK" 'NF != 2 || $2 != expected {exit 1}' "$work_dir/machinefile"
# STAR's default core binding (bandwidth) can stack ranks on a few cores
# of a partial-node Slurm cpuset (job 1816638 put 160 ranks on 16 cores, all
# inside its cpuset). Keep it on a whole node; on a partial node turn binding
# off so the kernel places the ranks across the job's cpuset.
cpus_allowed="$(env -u OMP_NUM_THREADS -u OMP_THREAD_LIMIT nproc)"
cpus_online="$(getconf _NPROCESSORS_ONLN)"
star_cpubind=bandwidth
if test "$cpus_allowed" -lt "$cpus_online"; then star_cpubind=off; fi
printf 'STAR_CPUBIND=%s cpus_allowed=%s cpus_online=%s\n' "$star_cpubind" "$cpus_allowed" "$cpus_online"
cd "$work_dir"
python3 "$PACKAGE_DIR/run_job.py" starccm+ -power -noretry -licpath "$CDLMD_LICENSE_FILE" \
 -np "$SLURM_CPUS_PER_TASK" -mpi openmpi40 -cpubind "$star_cpubind" -machinefile "$work_dir/machinefile" \
 -jvmargs "-Xmx4G -Djava.io.tmpdir=$work_dir" -nbuserdir "$work_dir/client" \
 -batch "$work_dir/FirRun.java" "$work_dir/input.sim" &
run_pid=$!
wait "$run_pid"
