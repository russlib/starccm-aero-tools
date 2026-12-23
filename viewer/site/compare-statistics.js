/* Delivered-history estimates only: interpolation cannot recover discarded transients. */
(() => {
  'use strict';
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const missing = reason => ({value: null, reason});
  // Absolute tolerances use the quantity's units (drag: N). Callers may supply
  // quantity-specific delta tolerances. Relative tolerances are dimensionless.
  const tolerances = Object.freeze({
    delta: Object.freeze({absolute: 1e-12, relative: 1e-9}),
    drag: Object.freeze({absolute: 1e-9, relative: 1e-9})
  });
  const nearZero = (value, scale, tolerance) => Math.abs(value) <= Math.max(tolerance.absolute, tolerance.relative * Math.abs(scale));

  function valid(points) {
    return Array.isArray(points) && points.length > 0 && points.every((point, index) =>
      Array.isArray(point) && point.length === 2 && finite(point[0]) && finite(point[1]) &&
      (!index || point[0] > points[index - 1][0]));
  }
  function bounds(first, last) {
    return [Math.max(first, last - Math.max(20, .1 * (last - first))), last];
  }
  function interpolate(points, iteration) {
    let low = 0, high = points.length - 1;
    while (low < high) {
      const middle = Math.floor((low + high) / 2);
      if (points[middle][0] < iteration) low = middle + 1;
      else high = middle;
    }
    if (points[low][0] === iteration) return points[low][1];
    const [x0, y0] = points[low - 1], [x1, y1] = points[low];
    const fraction = (iteration - x0) / (x1 - x0);
    return y0 * (1 - fraction) + y1 * fraction;
  }
  function clip(points, first, last) {
    return [[first, interpolate(points, first)],
      ...points.filter(([iteration]) => iteration > first && iteration < last),
      ...(first === last ? [] : [[last, interpolate(points, last)]])];
  }
  function summarize(points, first, last) {
    const window = clip(points, first, last), duration = last - first;
    let value = window[0][1];
    if (duration > 0) {
      value = 0;
      for (let i = 1; i < window.length; i++) {
        const [x0, y0] = window[i - 1], [x1, y1] = window[i];
        value += (y0 / 2 + y1 / 2) * ((x1 - x0) / duration);
      }
    }
    const values = window.map(point => point[1]);
    const spread = Math.max(...values) - Math.min(...values);
    if (!finite(value) || !finite(spread)) return missing('Monitor statistics are not finite.');
    return {value, spread, count: points.filter(([iteration]) => iteration >= first && iteration <= last).length,
      total: points.length, first, last};
  }
  function finalValue(points) {
    if (!Array.isArray(points) || !points.length) return missing('No monitor samples were delivered.');
    if (!valid(points)) return missing('Monitor history contains invalid or unordered samples.');
    return summarize(points, ...bounds(points[0][0], points.at(-1)[0]));
  }
  function liftDrag(downforce, drag) {
    if (!valid(downforce) || !valid(drag)) return missing('L/D needs valid, ordered downforce and drag histories.');
    const commonFirst = Math.max(downforce[0][0], drag[0][0]);
    const commonLast = Math.min(downforce.at(-1)[0], drag.at(-1)[0]);
    if (commonFirst > commonLast) return missing('Downforce and drag have no overlapping iteration interval.');
    const [first, last] = bounds(commonFirst, commonLast);
    const forceMean = summarize(downforce, first, last), dragMean = summarize(drag, first, last);
    if (!finite(forceMean.value) || !finite(dragMean.value)) return missing('L/D mean forces are not finite.');
    const dragWindow = clip(drag, first, last);
    // Compare mean drag with both force magnitude and the drag amplitude. The
    // latter rejects cancellation even when downforce is also near zero.
    const scale = Math.max(Math.abs(forceMean.value), ...dragWindow.map(point => Math.abs(point[1])));
    if (nearZero(dragMean.value, scale, tolerances.drag)) return missing('L/D is undefined because mean drag is near zero in the common iteration window.');
    const value = forceMean.value / dragMean.value;
    if (!finite(value)) return missing('L/D is not finite.');
    const knots = [...new Set([...clip(downforce, first, last), ...dragWindow].map(point => point[0]))].sort((a, b) => a - b);
    const denominators = knots.map(iteration => interpolate(drag, iteration));
    const unsafeRange = denominators.some((denominator, i) => nearZero(denominator, scale, tolerances.drag) ||
      (i && Math.sign(denominator) !== Math.sign(denominators[i - 1])));
    const ratios = unsafeRange ? [] : knots.map((iteration, i) => interpolate(downforce, iteration) / denominators[i]);
    const range = ratios.length ? Math.max(...ratios) - Math.min(...ratios) : null;
    return {value, spread: finite(range) ? range : null,
      rangeReason: finite(range) ? '' : 'The instantaneous L/D range is unavailable. Drag crosses or approaches zero, or the range is non-finite.',
      count: Math.min(forceMean.count, dragMean.count), total: Math.min(downforce.length, drag.length), first, last,
      downforceCount: forceMean.count, dragCount: dragMean.count, downforceTotal: downforce.length, dragTotal: drag.length,
      downforceMean: forceMean.value, dragMean: dragMean.value};
  }
  function deltas(current, baseline, tolerance = tolerances.delta) {
    if (!finite(current?.value) || !finite(baseline?.value)) return {absolute: null, percent: null, reason: 'Both runs need a value to compute a delta.'};
    const absolute = current.value - baseline.value;
    if (!finite(absolute)) return {absolute: null, percent: null, reason: 'Delta is not finite.'};
    if (!finite(tolerance?.absolute) || tolerance.absolute < 0 || !finite(tolerance?.relative) || tolerance.relative < 0)
      return {absolute, percent: null, reason: 'Percent delta tolerance is invalid.'};
    // The baseline is small relative to the current value, not to itself.
    if (nearZero(baseline.value, current.value, tolerance))
      return {absolute, percent: null, reason: 'Percent delta is undefined for a near-zero baseline.'};
    const percent = absolute / Math.abs(baseline.value) * 100;
    return {absolute, percent: finite(percent) ? percent : null, reason: finite(percent) ? '' : 'Percent delta is not finite.'};
  }
  globalThis.AeroCompareStatistics = Object.freeze({finalValue, liftDrag, deltas, tolerances});
})();
