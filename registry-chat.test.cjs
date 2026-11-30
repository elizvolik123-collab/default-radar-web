const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test } = require('node:test');
const { execFileSync } = require('node:child_process');
const vm = require('node:vm');

const app = readFileSync(join(__dirname, 'app.js'), 'utf8');
const start = app.indexOf('\nfunction registryListRequest(');
const end = app.indexOf('\nasync function ask(', start);
assert.ok(start >= 0 && end > start, 'The registry parser must be present in app.js');
// Run the production declaration without starting the DOM and worker.
const registryListRequest = vm.runInNewContext(
  `"use strict";\n${app.slice(start, end)}\nregistryListRequest`, {}, { filename: 'app.js' },
);

const defaultPage = { status: 'Дефолт', kind: '', days: 0, offset: 0 };

test('routes real questions and paginates the bundled market snapshot', () => {
  const python = process.platform === 'win32' ? 'python' : 'python3';
  execFileSync(python, ['-B', join(__dirname, 'test_registry_chat.py')], {stdio: 'pipe'});
});

function assertRequest(question, expected, previous) {
  const result = structuredClone(registryListRequest(question, previous));
  assert.ok(result, 'Expected a registry request');
  const { all = false, ...filters } = result;
  const { all: expectedAll = false, ...expectedFilters } = expected;
  assert.deepEqual(filters, expectedFilters);
  assert.equal(all, expectedAll);
}

const fullListQuestions = [
  'дай список всех дефолтных бумаг',
  'Полный перечень дефолтных облигаций',
  'Покажи все дефолтные бонды',
  'Пожалуйста, выпиши мне полный список дефолтных выпусков!',
  'все бумаги в дефолте',
  'Дай полный перечень облигаций с дефолтом',
  'Покажи весь список дефолтных облигаций',
];

for (const question of fullListQuestions) {
  test(`requests the full default list for «${question}»`, () => {
    assertRequest(question, { ...defaultPage, all: true }, {
      registryPage: { ...defaultPage, offset: 20 },
    });
  });
}

const marketQuestions = [
  'выпиши список дефолтных облигаций',
  'Какие дефолтные бумаги?',
  'Покажи облигации в дефолте',
  'Дай список бумаг с дефолтом',
  'Перечень дефолтных бондов',
];

for (const question of marketQuestions) {
  test(`starts an ordinary default page for «${question}»`, () => {
    assertRequest(question, defaultPage, { registryPage: { ...defaultPage, offset: 10 } });
  });
}

test('continues from the most recent response cursor', () => {
  assertRequest('Покажи ещё', { ...defaultPage, offset: 10 }, {
    registryPage: { ...defaultPage, offset: 10 },
  });
  assertRequest('Следующая страница', { ...defaultPage, offset: 20 }, {
    registryPage: { ...defaultPage, offset: 20 },
  });
  assert.equal(registryListRequest('Покажи ещё', { text: 'Какой выпуск вас интересует?' }), null);
  assert.equal(registryListRequest('Покажи ещё'), null);
});

test('keeps the active period and payment filters on a continuation', () => {
  const couponPage = { status: 'Все', kind: 'Купон', days: 7, offset: 10 };
  assertRequest('Покажи ещё', couponPage, { registryPage: couponPage });
});

test('starts a new filter when the follow-up names a different category', () => {
  assertRequest('Покажи ещё технические дефолты', {
    ...defaultPage, status: 'Технический дефолт',
  }, { registryPage: { ...defaultPage, offset: 10 } });
});

test('keeps ordinary period and technical-default requests filtered and paginated', () => {
  assertRequest('Список дефолтных облигаций за последние 30 дней', { ...defaultPage, days: 30 });
  assertRequest('Список технических дефолтов', { ...defaultPage, status: 'Технический дефолт' });
  assertRequest('Кто не выплатил купон?', { ...defaultPage, status: 'Все', kind: 'Купон' });
});

test('keeps period and technical-default filters when the complete list is requested', () => {
  assertRequest('список всех дефолтных бумаг за 30 дней', { ...defaultPage, days: 30, all: true });
  assertRequest('полный список технических дефолтов', {
    ...defaultPage, status: 'Технический дефолт', all: true,
  });
});

const outOfScopeQuestions = [
  'Дай список всех дефолтных бумаг на 30.11.2026',
  'Дай список дефолтных бумаг с 1 по 30 ноября',
  'Не показывай список всех дефолтных бумаг',
  'Дай список всех бумаг без дефолтов',
  'Дай список всех дефолтных бумаг РЖД',
  'Список всех дефолтных облигаций компании «Нафтатранс плюс»',
  'Дай полный список облигаций с риском дефолта',
  'Могут ли эти бумаги уйти в дефолт?',
  'Дай статус дефолта по выпуску RU000A10BB75',
  'Покажи дефолтную облигацию',
  'Дай полный перечень облигаций',
  'Был ли дефолт?',
];

for (const question of outOfScopeQuestions) {
  test(`leaves «${question}» to the ordinary chat`, () => {
    assert.equal(
      registryListRequest(question, { registryPage: { ...defaultPage, offset: 10 } }), null,
    );
  });
}
