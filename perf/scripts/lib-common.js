// This program is licensed under the terms of the GNU General Public License v3.0.
//
// The parts every k6 script in perf/ shares (Phase 1 step 5.9, ADR 1024): the target,
// the request parameters, the thresholds, the profiles and the end-of-test summary.
// The file names are flat (lib-common.js, not lib/common.js) because the TestRuns load
// the scripts from one ConfigMap, whose keys cannot contain "/", mounted at /test.
//
// Every request goes to the gateway's Service inside the cluster with the site's Host
// header, never through Cloudflare (ADR 1024). Redirects are never followed: the site
// redirects to its public https:// address, and following one would send the test out
// of the cluster through Cloudflare.

import http from 'k6/http';
import { check, sleep } from 'k6';

// The gateway's Service in ingress and the site's name. Staging by default; the
// production baseline sets SITE_HOST=russetleaf.dev in its TestRun.
export const BASE_URL = __ENV.BASE_URL || 'http://cilium-gateway-ingress-public.ingress.svc.cluster.local';
export const SITE_HOST = __ENV.SITE_HOST || 'staging.russetleaf.dev';

// smoke: 1 virtual user for a minute, to find script errors before a larger test.
// load: the open-model load profile at a constant arrival rate (spec 5.9, decision 2 A):
// 5 page views a second across the journeys, 15 minutes for the baseline, 3 minutes
// for a gate run (DURATION=3m). The stress tests of step 7.12 set PROFILE to their own
// name (spike, soak, breakpoint), for the summary; their scripts set their own load.
export const PROFILE = __ENV.PROFILE || 'smoke';
export const DURATION = __ENV.DURATION || (PROFILE === 'load' ? '15m' : '1m');

// Each journey's share of the load profile, in iterations a minute; the four public
// journeys add up to 300 a minute, 5 a second. The rate is an assumption until a month
// of production traffic exists, when it is reset from Cloudflare's analytics (spec 5.9,
// decision 2 A; perf/README.md).
export const RATES_PER_MINUTE = {
  home: 120,
  posts: 120,
  search: 30,
  rest_api: 30,
  admin_sign_in: 6,
};

// The design's limits: 95th-percentile latency under 1 second, errors under 1%.
export const LATENCY_P95_MS = 1000;
export const ERROR_RATE = 0.01;

// Tags kept on every metric: the default system tags without url, so that each post's
// address does not become its own series in Prometheus; requests are named instead.
const SYSTEM_TAGS = ['proto', 'subproto', 'status', 'method', 'name', 'group', 'check', 'error', 'error_code', 'tls_version', 'scenario', 'service', 'expected_response'];

// The request parameters: the site's Host header, the X-Forwarded-Proto header that
// Cloudflare's tunnel sends (without it WordPress redirects to https://), and a name
// for the request in the metrics.
export function params(name, extra = {}) {
  return Object.assign({
    headers: { Host: SITE_HOST, 'X-Forwarded-Proto': 'https' },
    redirects: 0,
    tags: { name },
  }, extra);
}

export function url(path) {
  return `${BASE_URL}${path}`;
}

// A GET that counts as passed only with the expected status. In the smoke profile,
// whose virtual user has no arrival rate to hold it back, each request is followed by
// a second's pause, so a smoke test stays light.
export function get(path, name, status = 200) {
  const res = http.get(url(path), params(name));
  check(res, { [`${name} status ${status}`]: (r) => r.status === status });
  if (PROFILE === 'smoke') sleep(1);
  return res;
}

// What the journeys pick from, read once in setup(): the paths of the latest posts and
// search terms taken from their titles. The site's own content, so nothing is seeded.
export function discover() {
  const res = http.get(url('/wp-json/wp/v2/posts?per_page=20&_fields=link,title'), params('discover'));
  let posts = [];
  let terms = [];
  if (res.status === 200) {
    const items = res.json();
    posts = items.map((p) => p.link.replace(/^https?:\/\/[^/]+/, '')).filter((p) => p.startsWith('/'));
    terms = items
      .map((p) => (p.title && p.title.rendered ? p.title.rendered.split(/\s+/)[0] : ''))
      .filter((t) => /^[A-Za-z0-9-]{3,}$/.test(t));
  }
  if (posts.length === 0) posts = ['/'];
  if (terms.length === 0) terms = ['kubernetes', 'wordpress', 'backup'];
  return { posts, terms };
}

export function pick(list) {
  return list[Math.floor(Math.random() * list.length)];
}

// The thresholds of a run: overall, and for each journey's scenario, so the summary
// gives each journey's 95th-percentile latency and error rate.
export function thresholds(journeys, abortOnFail = false) {
  const latency = `p(95)<${LATENCY_P95_MS}`;
  const errors = `rate<${ERROR_RATE}`;
  const rule = (r) => (abortOnFail ? { threshold: r, abortOnFail: true, delayAbortEval: '30s' } : r);
  const t = {
    http_req_duration: [rule(latency)],
    http_req_failed: [rule(errors)],
    checks: ['rate>0.99'],
  };
  for (const j of journeys) {
    t[`http_req_duration{scenario:${j}}`] = [latency];
    t[`http_req_failed{scenario:${j}}`] = [errors];
  }
  return t;
}

// One journey's scenario at its constant arrival rate in the load profile.
export function arrivalScenario(journey, exec, duration) {
  return {
    executor: 'constant-arrival-rate',
    exec,
    rate: RATES_PER_MINUTE[journey],
    timeUnit: '1m',
    duration,
    preAllocatedVUs: Math.max(2, Math.ceil(RATES_PER_MINUTE[journey] / 30)),
    maxVUs: Math.max(10, Math.ceil(RATES_PER_MINUTE[journey] / 6)),
  };
}

// One journey's scenario in the chosen profile.
export function scenario(journey, exec) {
  if (PROFILE === 'load') return arrivalScenario(journey, exec, DURATION);
  return { executor: 'constant-vus', exec, vus: 1, duration: DURATION };
}

// One journey's scenario at a changing arrival rate (step 7.12): each stage's target is
// a multiple of the journey's rate in the load profile, so every journey keeps its
// share as the total rises and falls. The ramping-arrival-rate executor keeps adding
// iterations as the site slows, which a breakpoint test needs.
export function stagedScenario(journey, exec, stages, maxVUs) {
  const base = RATES_PER_MINUTE[journey];
  return {
    executor: 'ramping-arrival-rate',
    exec,
    startRate: base,
    timeUnit: '1m',
    preAllocatedVUs: Math.max(2, Math.ceil(base / 30)),
    maxVUs: Math.max(maxVUs, Math.max(2, Math.ceil(base / 30))),
    stages: stages.map(([duration, multiple]) => ({ duration, target: Math.round(base * multiple) })),
  };
}

// Each scenario's share of a runner's VUs: the total a runner's memory holds, split
// evenly over the journeys, so the whole run never starts more VUs than the runner's
// memory limit allows. k6: "Simple tests use ~1-5MB per VU. (1000VUs = 1-5GB)"
// (https://grafana.com/docs/k6/latest/testing-guides/running-large-tests/). The totals
// are set at 5 MB a VU, the top of that range, until a run measures this suite's real
// use per VU (k6's method: run with 100 VUs and multiply the memory used); MAX_VUS
// overrides the total for that measurement and after it. When the VUs run out, k6 counts
// dropped_iterations: the generator, not the site, limited the rate.
export function vusPerScenario(total, journeys) {
  const budget = Number(__ENV.MAX_VUS || total);
  return Math.max(1, Math.floor(budget / Object.keys(journeys).length));
}

// The journeys of the request mix ({ scenario: exported function name }), with the
// admin sign-in only where ADMIN_SIGN_IN=true (staging, once step 5.8 provides the test
// identity provider).
export function mixJourneys() {
  const journeys = { home: 'home', posts: 'posts', search: 'search', rest_api: 'restApi' };
  if (__ENV.ADMIN_SIGN_IN === 'true') journeys.admin_sign_in = 'adminSignIn';
  return journeys;
}

// The options of a run of the given journeys ({ name: exported function }).
export function options(journeys, makeScenario = scenario, abortOnFail = false) {
  const scenarios = {};
  for (const [journey, exec] of Object.entries(journeys)) {
    scenarios[journey] = makeScenario(journey, exec);
  }
  return {
    scenarios,
    thresholds: thresholds(Object.keys(journeys), abortOnFail),
    systemTags: SYSTEM_TAGS,
    tags: { testid: __ENV.TESTID || 'manual', site: SITE_HOST },
    summaryTrendStats: ['avg', 'med', 'p(95)', 'max'],
  };
}

function metric(data, name, stat) {
  const m = data.metrics[name];
  return m && m.values && stat in m.values ? m.values[stat] : null;
}

// The end-of-test summary: one line starting with RL_K6_SUMMARY and the run's figures as
// JSON (each journey's 95th-percentile latency in milliseconds and error rate, and the
// whole run's), which the regression gate reads from the runner's log, then a short
// text summary for a person reading the log.
export function summary(data) {
  const journeys = {};
  for (const name of Object.keys(data.metrics)) {
    const found = /^http_req_duration\{scenario:(.+)\}$/.exec(name);
    if (found) {
      const j = found[1];
      journeys[j] = {
        p95_ms: metric(data, name, 'p(95)'),
        med_ms: metric(data, name, 'med'),
        error_rate: metric(data, `http_req_failed{scenario:${j}}`, 'rate'),
      };
    }
  }
  const result = {
    testid: __ENV.TESTID || 'manual',
    site: SITE_HOST,
    profile: PROFILE,
    duration: DURATION,
    p95_ms: metric(data, 'http_req_duration', 'p(95)'),
    med_ms: metric(data, 'http_req_duration', 'med'),
    error_rate: metric(data, 'http_req_failed', 'rate'),
    requests: metric(data, 'http_reqs', 'count'),
    thresholds_passed: Object.values(data.metrics).every((m) => !m.thresholds || Object.values(m.thresholds).every((t) => t.ok)),
    journeys,
  };
  const lines = [`RL_K6_SUMMARY ${JSON.stringify(result)}`];
  lines.push(`run ${result.testid} on ${result.site}, profile ${result.profile}, ${result.requests} requests`);
  lines.push(`overall: p95 ${Number(result.p95_ms).toFixed(1)} ms, errors ${(100 * Number(result.error_rate)).toFixed(2)}%`);
  for (const [j, v] of Object.entries(journeys)) {
    lines.push(`${j}: p95 ${Number(v.p95_ms).toFixed(1)} ms, errors ${(100 * Number(v.error_rate)).toFixed(2)}%`);
  }
  lines.push(`thresholds ${result.thresholds_passed ? 'passed' : 'FAILED'}`);
  return { stdout: `${lines.join('\n')}\n` };
}
