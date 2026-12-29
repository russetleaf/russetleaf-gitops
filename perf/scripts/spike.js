// This program is licensed under the terms of the GNU General Public License v3.0.
//
// The spike test (Phase 1 step 7.12): the request mix at the load profile's rate (the
// baseline's, 5 page views a second), then a jump to 10 times that rate within 10
// seconds, held 2 minutes, then a drop back to the baseline's rate for 5 minutes, to
// record the errors during the surge and the time the site takes to recover. Grafana:
// "A spike test verifies whether the system survives and performs under sudden and
// massive rushes of utilization." Run in staging first, then in production at a quiet
// time (spec 7.12). The thresholds are recorded, not used to stop the test.

import { discover, mixJourneys, options as runOptions, stagedScenario, summary, vusPerScenario } from './lib-common.js';
import { home } from './home.js';
import { posts } from './posts.js';
import { search } from './search.js';
import { restApi } from './rest-api.js';
import { adminSignIn } from './admin-sign-in.js';

export { home, posts, search, restApi, adminSignIn };

const SPIKE_MULTIPLE = Number(__ENV.SPIKE_MULTIPLE || 10);
const STAGES = [
  ['2m', 1],
  ['10s', SPIKE_MULTIPLE],
  ['2m', SPIKE_MULTIPLE],
  ['10s', 1],
  ['5m', 1],
];

// 80 VUs in all: about 400 MiB at 5 MB a VU, inside the runner's 512 MiB limit
// (perf/base), until a run measures the real use per VU (lib-common.js).
const JOURNEYS = mixJourneys();
const MAX_VUS = vusPerScenario(80, JOURNEYS);

export const options = runOptions(JOURNEYS, (journey, exec) => stagedScenario(journey, exec, STAGES, MAX_VUS));

export function setup() {
  return discover();
}

export function handleSummary(data) {
  return summary(data);
}
