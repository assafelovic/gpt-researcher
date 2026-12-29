// Node runs the TypeScript reducer directly; resolve its extensionless local
// import the same way the Next.js bundler does.
import { registerHooks } from 'node:module';
import assert from 'node:assert/strict';
import { test } from 'node:test';

const loader = registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === './citations' && context.parentURL?.endsWith('/run.ts')) {
      return nextResolve('./citations.ts', context);
    }
    return nextResolve(specifier, context);
  },
});
const { reduceRun } = await import('../../frontend/nextjs/lib/research/run.ts');
loader.deregister();

const cost = (amount, t) => ({
  type: 'logs',
  content: 'research_step_finalized',
  output: `Finalized research step.\n💸 Total Research Costs: $${amount}`,
  t,
});
const outline = {
  type: 'logs',
  content: 'generating_subtopics',
  output: 'Generating subtopics',
  t: 2,
};

test('research costs preserve Python float scientific notation', () => {
  for (const value of ['1e-05', '1.25e-06', '0.0125']) {
    assert.equal(reduceRun('Example', [cost(value, 1)]).cost, Number(value));
  }
});

test('zero-cost detailed research sections keep already accrued costs', () => {
  const events = [cost('0.002', 1), outline, cost('0.0', 3)];
  assert.equal(reduceRun('Example', events).cost, 0.002);
  assert.equal(reduceRun('Example', [...events, cost('1e-05', 4)]).cost, 0.00201);
});

test('zero costs are distinguishable from missing cost events', () => {
  assert.equal(reduceRun('Example', [cost('0.0', 1)]).cost, 0);
  assert.equal(reduceRun('Example', []).cost, undefined);
});

test('missing or incomplete cost values do not overwrite known costs', () => {
  const events = [cost('0.002', 1), outline];
  for (const value of ['', '1e-', 'not available']) {
    assert.equal(reduceRun('Example', [...events, cost(value, 3)]).cost, 0.002);
    assert.equal(reduceRun('Example', [cost(value, 1)]).cost, undefined);
  }
});

test('ordinary decimal costs and existing detailed aggregation are unchanged', () => {
  assert.equal(reduceRun('Example', [cost('0.025', 1)]).cost, 0.025);
  assert.equal(reduceRun('Example', [cost('0.025', 1), outline, cost('0.005', 3)]).cost, 0.025 + 0.005);
});
