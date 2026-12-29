// This program is licensed under the terms of the GNU General Public License v3.0.
//
// The breakpoint test (Phase 1 step 7.12): the request mix from the load profile's rate
// (the baseline's, 5 page views a second) up to BREAKPOINT_MULTIPLE times that rate
// (100 by default, 500 a second) over RAMP (1 hour by default), with the ramping
// arrival rate, which keeps adding load as the site slows. Grafana: "A breakpoint test
// must cause system failure", and "To stop the test using a threshold, you must define
// abortOnFail as true": the design's limits on the whole run (95th-percentile latency
// under 1 second, errors under 1%) stop the test when the site fails, after 30
// seconds' grace at the start. Run breakpoints only after the spike and the soak
// (spec 7.12). With more than one runner, each judges thresholds on its own share of
// the load, so until the rehearsal with two runners shows that every runner stops,
// the test runs with one runner, watched, and is stopped by deleting its TestRun.

import { discover, mixJourneys, options as runOptions, stagedScenario, summary, vusPerScenario } from './lib-common.js';
import { home } from './home.js';
import { posts } from './posts.js';
import { search } from './search.js';
import { restApi } from './rest-api.js';
import { adminSignIn } from './admin-sign-in.js';

export { home, posts, search, restApi, adminSignIn };

const MULTIPLE = Number(__ENV.BREAKPOINT_MULTIPLE || 100);
const RAMP = __ENV.RAMP || '1h';

// 150 VUs in all: about 750 MiB at 5 MB a VU, inside the runner's 1 GiB limit
// (perf/breakpoint), until a run measures the real use per VU (lib-common.js).
const JOURNEYS = mixJourneys();
const MAX_VUS = vusPerScenario(150, JOURNEYS);

export const options = runOptions(
  JOURNEYS,
  (journey, exec) => stagedScenario(journey, exec, [[RAMP, MULTIPLE]], MAX_VUS),
  true,
);

export function setup() {
  return discover();
}

export function handleSummary(data) {
  return summary(data);
}
