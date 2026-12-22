'use strict';
// Node-only regression test. REPORTS_VIEW is the absolute path to the ReportsView.vue under review.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { test } = require('node:test');
const source = fs.readFileSync(process.env.REPORTS_VIEW, 'utf8');
const start = source.indexOf('const currentIssueResults = computed(');
const end = source.indexOf('const selectedReportCount = computed(', start);
assert.ok(start !== -1 && end > start, 'Update the probe to match the extracted report selector');
const selector = new vm.Script(source.slice(start, end) + '\ncurrentIssueResults.value', {
  filename: 'ReportsView.vue', lineOffset: source.slice(0, start).split('\n').length - 1,
});
const uuid = n => '3782ebeb-9c2c-4449-bb88-' + String(n).padStart(12, '0');
const rows = Array.from({length: 9}, (_, i) => ({
  execution_case_id: uuid(i + 1), case_name: 'failed-' + (i + 1), status: 'FAILED',
}));
function visible(requested) {
  const report = { id: uuid(100), case_results: rows };
  const query = { executionId: report.id, executionCaseId: requested };
  const selected = selector.runInNewContext({
    computed: f => ({ get value() { return f(); } }),
    currentReport: { value: report }, linkedId: { value: report.id },
    route: { query }, requestedCase: { value: requested }, linkedCaseId: { value: requested },
  }, {timeout: 500});
  return Array.from(selected, item => item.execution_case_id);
}

test('an explicitly selected first failed case is visible', () => {
  assert.ok(visible(uuid(1)).includes(uuid(1)));
});
test('the link to a ninth failed case must not silently omit its evidence', () => {
  const selected = visible(uuid(9));
  assert.ok(selected.includes(uuid(9)),
    'Requested failed case #9, visible failed cases: ' + selected.map(id => Number(id.slice(-12))).join(', '));
});
