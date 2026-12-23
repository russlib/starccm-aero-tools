// Flow solver inspection row (InspectSetup.flowSolver), shown in the review as information only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { parseInspectionLog, validateFlowSolver } from '../lib/parser.mjs';
import { defaultNodes } from '../lib/run-policy.mjs';

const log = flowRows => ['AERO_INSPECT_BEGIN', 'AERO_INSPECT\tSaved state\tIteration\t0', 'AERO_INSPECT\tSaved state\tCells\t93500000',
  ...flowRows.map(([label, value]) => `AERO_INSPECT\tFlow solver\t${label}\t${value}`), 'AERO_INSPECT_END', ''].join('\n');
const flowSection = parsed => parsed.sections.find(section => section.name === 'Flow solver');

test('the Flow solver row parses to coupled, segregated or undetermined, with its evidence kept in the report', () => {
  const coupled = parseInspectionLog(log([['Solver', 'coupled'], ['Reason', 'coupled flow model in 1 region continuum(s)'], ['Evidence', 'Physics 1: CoupledFlowModel']]));
  assert.deepEqual(coupled.flow_solver, { solver: 'coupled', reason: 'coupled flow model in 1 region continuum(s)' });
  assert.deepEqual(flowSection(coupled).rows.map(row => row.value), ['coupled', 'coupled flow model in 1 region continuum(s)', 'Physics 1: CoupledFlowModel']);
  assert.deepEqual(parseInspectionLog(log([['Solver', 'segregated'], ['Reason', 'segregated flow model in 2 region continuum(s)']])).flow_solver,
    { solver: 'segregated', reason: 'segregated flow model in 2 region continuum(s)' });
  for (const reason of ['both coupled and segregated flow models', "no flow model in the regions' physics", 'flow solver detection failed (NeoException)'])
    assert.deepEqual(parseInspectionLog(log([['Solver', 'undetermined'], ['Reason', reason]])).flow_solver, { solver: 'undetermined', reason });
});

test('an absent, malformed or inconsistent Flow solver row reads as no flow solver record and shows undetermined', () => {
  // Older inspections have no Flow solver section.
  assert.equal(Object.hasOwn(parseInspectionLog(log([])), 'flow_solver'), false);
  for (const rows of [
    [['Solver', 'coupled'], ['Reason', 'segregated flow model in 1 region continuum(s)']],   // solver disagrees with its reason
    [['Solver', 'coupled'], ['Reason', 'both coupled and segregated flow models']],
    [['Solver', 'undetermined'], ['Reason', 'coupled flow model in 1 region continuum(s)']],
    [['Solver', 'coupled'], ['Reason', 'coupled flow model in 0 region continuum(s)']],
    [['Solver', 'coupled'], ['Reason', 'coupled flow model somewhere']],
    [['Solver', 'coupled']],
    [['Reason', 'coupled flow model in 1 region continuum(s)']],
    [['Solver', 'coupled'], ['Solver', 'coupled'], ['Reason', 'coupled flow model in 1 region continuum(s)']],   // repeated row
    [['Solver', 'Coupled'], ['Reason', 'coupled flow model in 1 region continuum(s)']],
    [['Solver', 'undetermined'], ['Reason', 'flow solver detection failed ()']],
  ]) {
    const parsed = parseInspectionLog(log(rows));
    assert.equal(Object.hasOwn(parsed, 'flow_solver'), false, JSON.stringify(rows));
    for (const row of flowSection(parsed).rows.filter(item => item.label === 'Solver')) assert.equal(row.value, 'undetermined');
  }
  for (const value of [null, undefined, 'coupled', [], { solver: 'coupled' }, { solver: 'coupled', reason: 7 }])
    assert.equal(validateFlowSolver(value), null);
});

test('the flow solver is information only: it never changes the automatic node count', () => {
  const FULL = { kind: 'full', reason: 'all full-domain conditions hold' };
  const base = [{ summary: { cells: 93_500_000 } }, { simulated_domain: FULL, saved_state: { cells: 199_889_898 }, summary: { cells: 199_889_898 } }];
  for (const inspection of base)
    for (const solver of ['coupled', 'segregated', 'undetermined'])
      for (const mode of ['mesh-only', 'mesh-solve', 'solve'])
        for (const cores of [96, 192])
          for (const solveDefault of [1, 2])
            assert.deepEqual(defaultNodes({ ...inspection, flow_solver: { solver, reason: 'r' } }, cores, mode, solveDefault),
              defaultNodes(inspection, cores, mode, solveDefault), `${solver} ${mode} ${cores} ${solveDefault}`);
});
