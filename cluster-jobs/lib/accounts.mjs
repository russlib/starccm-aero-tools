import { InputError } from './validation.mjs';

export function validateFirUsername(value) {
  if (typeof value !== 'string' || !/^[a-z][a-z0-9_-]{1,31}$/.test(value)) throw new InputError('Choose a valid cluster username.');
  return value;
}
// The Slurm accounts jobs may be charged to. tools/adapt_site.py fills in yours.
export function validateSlurmAccount(value) {
  if (!['def-yourpi_cpu', 'def-yourpi_gpu'].includes(value)) throw new InputError('Choose a supported Slurm allocation.');
  return value;
}
