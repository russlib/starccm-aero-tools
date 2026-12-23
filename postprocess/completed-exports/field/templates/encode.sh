#!/bin/bash
# Separate encoding job: max(2, 8 / 3.9) * @@ENCODE_HOURS@@ = ~@@ENCODE_CORE_HOURS@@ billed core-equivalent-hours.
# Submit only after approved render.
#SBATCH --job-name=result-sweep-encode
#SBATCH --account=def-yourpi_cpu
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=1
#SBATCH --cpus-per-task=2
#SBATCH --mem=8G
#SBATCH --time=@@ENCODE_TIME_LIMIT@@
#SBATCH --output=result-sweep-encode-%j.out
set -euo pipefail
umask 077
cd "${SLURM_SUBMIT_DIR:?}"
: "${AERO_ENCODE_RENDER_DIR:?Completed render output required}"
: "${SLURM_JOB_ID:?}" "${SLURM_TMPDIR:?}"
PRIVATE_ENCODER="$(realpath -- "$SLURM_TMPDIR")/result-encoder-${SLURM_JOB_ID}"
ENCODER_FILES=(encode.sh encode_video.py manifest.json contracts/@@TARGET@@.json)
if test "$(realpath -- "${BASH_SOURCE[0]}")" != "$PRIVATE_ENCODER/encode.sh"; then
  mkdir "$PRIVATE_ENCODER"
  mkdir "$PRIVATE_ENCODER/contracts"
  sha256sum "${ENCODER_FILES[@]}" > "$PRIVATE_ENCODER/package.sha256"
  for file in "${ENCODER_FILES[@]}"; do cp -- "$file" "$PRIVATE_ENCODER/$file"; chmod 400 "$PRIVATE_ENCODER/$file"; done
  chmod 400 "$PRIVATE_ENCODER/package.sha256"
  export AERO_ENCODER_PACKAGE_SHA256
  AERO_ENCODER_PACKAGE_SHA256=$(sha256sum "$PRIVATE_ENCODER/package.sha256" | cut -d ' ' -f 1)
  export PYTHONDONTWRITEBYTECODE=1
  exec bash "$PRIVATE_ENCODER/encode.sh"
fi
: "${AERO_ENCODER_PACKAGE_SHA256:?Frozen encoder required}"
test "$(sha256sum "$PRIVATE_ENCODER/package.sha256" | cut -d ' ' -f 1)" = "$AERO_ENCODER_PACKAGE_SHA256"
(cd "$PRIVATE_ENCODER"; sha256sum -c package.sha256)
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
module load StdEnv/2023 ffmpeg
python3 "$PRIVATE_ENCODER/encode_video.py" --render-dir "$AERO_ENCODE_RENDER_DIR"
test "$(sha256sum "$PRIVATE_ENCODER/package.sha256" | cut -d ' ' -f 1)" = "$AERO_ENCODER_PACKAGE_SHA256"
(cd "$PRIVATE_ENCODER"; sha256sum -c package.sha256)
