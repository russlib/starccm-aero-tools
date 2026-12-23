#!/bin/bash
# Analysis of saved solution only, on a distinct disposable temporary SIM copy.
#SBATCH --job-name=engineering-@JOB_ID@
#SBATCH --account=def-yourpi_cpu
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=1
#SBATCH --cpus-per-task=192
#SBATCH --mem=725G
#SBATCH --time=02:00:00
#SBATCH --output=engineering-%j.out
set -euo pipefail
umask 077
cd "${SLURM_SUBMIT_DIR:?}"
SUBMITTED_PACKAGE="$PWD"
: "${SLURM_JOB_ID:?}" "${SLURM_TMPDIR:?}"
test "${SLURM_JOB_NUM_NODES:?}" -eq 1
test "${SLURM_CPUS_PER_TASK:?}" -eq 192
test "${SLURM_MEM_PER_NODE:?}" -ge 742400
RANKS=168
RENDER_THREADS=16
CLIENT_RESERVE=8
test $((RANKS + RENDER_THREADS + CLIENT_RESERVE)) -le "$SLURM_CPUS_PER_TASK"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 LP_NUM_THREADS=1
export AERO_STAR_DEADLINE_S=1800
# 7200-second allocation leaves 90 minutes for staging and AFTER guards.
test $((7200 - AERO_STAR_DEADLINE_S)) -ge 1800

PACKAGE="$(realpath -- "$SLURM_TMPDIR")/engineering-package-${SLURM_JOB_ID}"
FILES=(ExtractEngineeringResults.java job.sh resource_usage.py run_render.py source_guard.py target_config.py target.json)
if test "$(realpath -- "${BASH_SOURCE[0]}")" != "$PACKAGE/job.sh"; then
  mkdir "$PACKAGE"
  (cd "$SUBMITTED_PACKAGE"; sha256sum "${FILES[@]}") > "$PACKAGE/package.sha256"
  for file in "${FILES[@]}"; do cp -- "$SUBMITTED_PACKAGE/$file" "$PACKAGE/$file"; chmod 400 "$PACKAGE/$file"; done
  chmod 400 "$PACKAGE/package.sha256"
  (cd "$PACKAGE"; sha256sum -c package.sha256)
  export AERO_RUNTIME_PACKAGE_SHA256
  AERO_RUNTIME_PACKAGE_SHA256=$(sha256sum "$PACKAGE/package.sha256" | cut -d ' ' -f 1)
  export PYTHONDONTWRITEBYTECODE=1
  exec bash "$PACKAGE/job.sh"
fi
: "${AERO_RUNTIME_PACKAGE_SHA256:?}"
test "$(sha256sum "$PACKAGE/package.sha256" | cut -d ' ' -f 1)" = "$AERO_RUNTIME_PACKAGE_SHA256"
(cd "$PACKAGE"; sha256sum -c package.sha256)
export AERO_TARGET_JSON="$PACKAGE/target.json"
unset AERO_SOURCE_SHA256 AERO_EXPECTED_ITERATION AERO_EXPECTED_CELLS
unset AERO_NAME_CL AERO_NAME_SCENE AERO_NAME_REGION AERO_NAME_GROUND
unset AERO_NAME_SYMMETRY AERO_NAME_FRONT AERO_NAME_REAR AERO_NAME_VOLUME
# Only validated, shell-quoted values emitted by our fixed helper.
python3 "$PACKAGE/target_config.py" "$AERO_TARGET_JSON" > "$PACKAGE/runtime.env"
source "$PACKAGE/runtime.env"
export AERO_MACRO_SOURCE="$PACKAGE/ExtractEngineeringResults.java"
export AERO_PRIVATE_SESSION="$SLURM_TMPDIR/engineering-session-${SLURM_JOB_ID}"
mkdir -m 700 "$AERO_PRIVATE_SESSION"
export AERO_STAGED_INPUT="$AERO_PRIVATE_SESSION/input.sim"
export AERO_MACRO_SHA256
AERO_MACRO_SHA256=$(sha256sum "$AERO_MACRO_SOURCE" | cut -d ' ' -f 1)
export AERO_RENDER_OUTPUT="$SLURM_SUBMIT_DIR/extraction-${SLURM_JOB_ID}"
mkdir "$AERO_RENDER_OUTPUT"
cp -- "$PACKAGE/package.sha256" "$AERO_RENDER_OUTPUT/package.sha256"
cp -- "$PACKAGE/target.json" "$AERO_RENDER_OUTPUT/target.json"
mkdir "$AERO_RENDER_OUTPUT/monitoring"
# Cheap preflight before any source hash/copy.
set +u
module load StdEnv/2023 starccm/20.04.007-R8
set -u
command -v starccm+ >/dev/null
if ! source "$HOME/.config/starccm/pod-env.sh" >/dev/null 2>&1; then
  printf '%s\n' 'Existing STAR license environment could not be loaded' >&2
  exit 1
fi
export STARNOFLEXLMRC=1 STARCCM_TMP="$SLURM_TMPDIR"
python3 - <<'PY'
import os,sys
from pathlib import Path
sys.path.insert(0,os.path.dirname(os.environ['AERO_MACRO_SOURCE']))
from resource_usage import ResourceUsage
assert ResourceUsage(Path(os.environ['AERO_RENDER_OUTPUT'])).sample().get('available') is True,'Required cgroup telemetry unavailable'
PY
python3 "$PACKAGE/source_guard.py" space "$SLURM_TMPDIR" "$AERO_RENDER_OUTPUT"
python3 "$PACKAGE/source_guard.py" source > "$AERO_RENDER_OUTPUT/source.before.json"
export AERO_SOURCE_SHA256
AERO_SOURCE_SHA256=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["source_sha256"])' "$AERO_RENDER_OUTPUT/source.before.json")
finish() {
  code=$?
  trap - EXIT
  if ! python3 "$PACKAGE/source_guard.py" source > "$AERO_RENDER_OUTPUT/source.after.json"; then code=1; fi
  if ! cmp -s "$AERO_RENDER_OUTPUT/source.before.json" "$AERO_RENDER_OUTPUT/source.after.json"; then code=1; fi
  if ! python3 "$PACKAGE/source_guard.py" copy "$AERO_STAGED_INPUT" > "$AERO_RENDER_OUTPUT/staged-copy.after.json"; then code=1; fi
  if ! cmp -s "$AERO_RENDER_OUTPUT/staged-copy.json" "$AERO_RENDER_OUTPUT/staged-copy.after.json"; then code=1; fi
  if test "$(sha256sum "$PACKAGE/package.sha256" | cut -d ' ' -f 1)" != "$AERO_RUNTIME_PACKAGE_SHA256"; then code=1; fi
  if ! (cd "$PACKAGE"; sha256sum -c package.sha256); then code=1; fi
  if test "$code" -eq 0 && test -f "$AERO_RENDER_OUTPUT/extraction-complete"; then
    if ! python3 - <<'PY'
import hashlib,json,os
from pathlib import Path
p=Path(os.environ['AERO_RENDER_OUTPUT'])
c=json.loads((p/'engineering-candidate.json').read_text())
assert c['definition_sha256']==hashlib.sha256((p/'native-evidence.json').read_bytes()).hexdigest()
c['extraction'].update(original_unchanged=True,private_copy_unchanged=True)
(p/'engineering-guarded.json').write_text(json.dumps(c,sort_keys=True)+'\n')
(p/'job-complete').write_text(json.dumps(dict(source_sha256=os.environ['AERO_SOURCE_SHA256'],macro_sha256=os.environ['AERO_MACRO_SHA256'],package_sha256=os.environ['AERO_RUNTIME_PACKAGE_SHA256'],read_only_postprocessing=True))+'\n')
PY
    then code=1; fi
  fi
  exit "$code"
}
trap finish EXIT
SOURCE="$AERO_SOURCE_PATH"
test ! -e "$AERO_STAGED_INPUT"
cp --reflink=never -- "$SOURCE" "$AERO_STAGED_INPUT"
chmod 600 "$AERO_STAGED_INPUT"
python3 "$PACKAGE/source_guard.py" copy "$AERO_STAGED_INPUT" > "$AERO_RENDER_OUTPUT/staged-copy.json"
printf '%s:%s\n' "$(hostname)" "$RANKS" > "$SLURM_TMPDIR/engineering-machinefile"
# STAR's default core binding (bandwidth) can stack ranks on a few cores
# of a partial-node Slurm cpuset (job 1816638 put 160 ranks on 16 cores, all
# inside its cpuset). Keep it on a whole node; on a partial node turn binding
# off so the kernel places the ranks across the job's cpuset.
cpus_allowed="$(env -u OMP_NUM_THREADS -u OMP_THREAD_LIMIT nproc)"
cpus_online="$(getconf _NPROCESSORS_ONLN)"
star_cpubind=bandwidth
if test "$cpus_allowed" -lt "$cpus_online"; then star_cpubind=off; fi
printf 'STAR_CPUBIND=%s cpus_allowed=%s cpus_online=%s\n' "$star_cpubind" "$cpus_allowed" "$cpus_online"
cd "$AERO_PRIVATE_SESSION"
python3 "$PACKAGE/run_render.py" starccm+ -power -noretry -licpath "$CDLMD_LICENSE_FILE" \
 -np "$RANKS" -mpi openmpi40 -cpubind "$star_cpubind" -machinefile "$SLURM_TMPDIR/engineering-machinefile" \
 -graphics mesa -rgraphics mesa -rr server -rrthreads "$RENDER_THREADS" \
 -jvmargs "-Xmx8G -Djava.io.tmpdir=$SLURM_TMPDIR" -nbuserdir "$SLURM_TMPDIR/engineering-client" \
 -batch "$AERO_MACRO_SOURCE" "$AERO_STAGED_INPUT" > "$AERO_RENDER_OUTPUT/star.log" 2>&1
test -f "$AERO_RENDER_OUTPUT/extraction-complete"
