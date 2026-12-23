/* Whether the saved STAR Full_Car_CoP report agrees with the site's ground-plane CoP. Display only: no value changes. */
(() => {
  'use strict';
  // 1 mm. Saved report values carry more digits than that, 1 mm is far below any
  // design-relevant CoP shift, and far above numerical noise between two STAR
  // evaluations of the same moment balance.
  const TOLERANCE_M = 0.001;
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  // True only when both x values are finite and at most TOLERANCE_M apart, with no
  // rounding allowance: a pair a hair over 1 mm in binary shows both, the safe side.
  function agrees(savedX, groundX) {
    return finite(savedX) && finite(groundX) && Math.abs(savedX - groundX) <= TOLERANCE_M;
  }
  // The saved report row is redundant only when the qualified ground-plane CoP is shown and matches it.
  function savedReportAgrees(snapshot) {
    const balance = snapshot?.derived?.balance;
    return balance?.status === 'available' && agrees(snapshot?.saved_report_cop?.value_m, balance.ground_equivalent_x_m);
  }
  globalThis.AeroCoPAgreement = Object.freeze({TOLERANCE_M, agrees, savedReportAgrees});
})();
