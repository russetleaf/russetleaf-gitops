// This program is licensed under the terms of the GNU General Public License v3.0.
//
// The stress test with recovery (Phase 3 step 5.4): the plan's "ramp until failure, and
// check it recovers on its own". The request mix ramps from the load profile's rate up
// to STRESS_MULTIPLE times it (100 by default) over RAMP (1 hour by default), as
// breakpoint.js does, then falls back to the load profile's rate within 30 seconds;
// from then on a second set of scenarios, one per journey named <journey>_recovery,
// holds the load profile's rate for RECOVERY (10 minutes by default).
//
// Unlike breakpoint.js, nothing stops the run when the thresholds fail (no
// abortOnFail), since an aborted run never measures the recovery: the breaking point is
// read from the rl-k6 dashboard, where the whole run's 95th-percentile latency passes 1
// second or its errors pass 1%, and the operator stops the run by deleting its TestRun
// if the stack fails in a way that recovery cannot follow. The ramp's own thresholds
// therefore fail by design; the recovery is the <journey>_recovery entries in the
// RL_K6_SUMMARY line, each with the design's limits (95th-percentile latency under 1
// second, errors under 1%). The NodePool's limits cap how many nodes the ramp can add.

import {
  arrivalScenario,
  discover,
  ERROR_RATE,
  LATENCY_P95_MS,
  mixJourneys,
  options as runOptions,
  stagedScenario,
  summary,
  vusPerScenario,
} from './lib-common.js';
import { home } from './home.js';
import { posts } from './posts.js';
import { search } from './search.js';
import { restApi } from './rest-api.js';
import { adminSignIn } from './admin-sign-in.js';

export { home, posts, search, restApi, adminSignIn };

const MULTIPLE = Number(__ENV.STRESS_MULTIPLE || 100);
const RAMP = __ENV.RAMP || '1h';
const RECOVERY = __ENV.RECOVERY || '10m';
const DROP = '30s';

if (!(MULTIPLE > 1)) {
  throw new Error(`STRESS_MULTIPLE must be above 1; got ${__ENV.STRESS_MULTIPLE}`);
}

// A k6 duration such as 1h, 10m, 30s or 1h30m, in seconds.
function seconds(duration) {
  const units = { h: 3600, m: 60, s: 1 };
  let total = 0;
  const re = /(\d+)([hms])/g;
  let match;
  let consumed = '';
  while ((match = re.exec(duration)) !== null) {
    total += Number(match[1]) * units[match[2]];
    consumed += match[0];
  }
  if (consumed !== duration || total === 0) throw new Error(`not a duration: ${duration}`);
  return total;
}

// 150 VUs in all, as breakpoint.js allows: about 750 MiB at 5 MB a VU, inside the
// runner's 1 GiB limit (perf/aws-stress), until a run measures the real use per VU
// (lib-common.js). The recovery scenarios' VUs are taken out of that total first, since
// the ramp's graceful stop can overlap their start; the ramp's scenarios share the rest.
const journeys = mixJourneys();
const recovery = Object.fromEntries(
  Object.entries(journeys).map(([journey, exec]) => [journey, arrivalScenario(journey, exec, RECOVERY)]),
);
const recoveryVUs = Object.values(recovery).reduce((sum, s) => sum + s.maxVUs, 0);
const RAMP_VUS = Math.max(1, vusPerScenario(150, journeys) - Math.ceil(recoveryVUs / Object.keys(journeys).length));
const built = runOptions(journeys, (journey, exec) => stagedScenario(journey, exec, [[RAMP, MULTIPLE], [DROP, 1]], RAMP_VUS));

const recoveryStart = `${seconds(RAMP) + seconds(DROP)}s`;
for (const journey of Object.keys(journeys)) {
  const name = `${journey}_recovery`;
  built.scenarios[name] = Object.assign(recovery[journey], { startTime: recoveryStart });
  built.thresholds[`http_req_duration{scenario:${name}}`] = [`p(95)<${LATENCY_P95_MS}`];
  built.thresholds[`http_req_failed{scenario:${name}}`] = [`rate<${ERROR_RATE}`];
}

export const options = built;

export function setup() {
  return discover();
}

export function handleSummary(data) {
  return summary(data);
}
