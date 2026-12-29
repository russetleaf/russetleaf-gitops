// This program is licensed under the terms of the GNU General Public License v3.0.
//
// The spike test (Phase 1 step 7.12): the request mix at the load profile's rate (the
// baseline's, 5 page views a second), then a jump to 10 times that rate within 10
// seconds, held 2 minutes, then a drop back to the baseline's rate for 5 minutes, to
// record the errors during the surge and the time the site takes to recover. Grafana:
// "A spike test verifies whether the system survives and performs under sudden and
// massive rushes of utilization." Run in staging first, then in production at a quiet
// time (spec 7.12). The thresholds are recorded, not used to stop the test.
//
// SPIKE_HOLD (2 minutes by default) lengthens the surge for the EKS spike (Phase 3 step
// 5.4), which times the HPA and Karpenter: a new node takes longer than 2 minutes to
// join and take pods, so its TestRun holds the surge for 10.

import { discover, mixJourneys, options as runOptions, stagedScenario, summary } from './lib-common.js';
import { home } from './home.js';
import { posts } from './posts.js';
import { search } from './search.js';
import { restApi } from './rest-api.js';
import { adminSignIn } from './admin-sign-in.js';

export { home, posts, search, restApi, adminSignIn };

const SPIKE_MULTIPLE = Number(__ENV.SPIKE_MULTIPLE || 10);
const SPIKE_HOLD = __ENV.SPIKE_HOLD || '2m';
const STAGES = [
  ['2m', 1],
  ['10s', SPIKE_MULTIPLE],
  [SPIKE_HOLD, SPIKE_MULTIPLE],
  ['10s', 1],
  ['5m', 1],
];

export const options = runOptions(mixJourneys(), (journey, exec) => stagedScenario(journey, exec, STAGES, 400));

export function setup() {
  return discover();
}

export function handleSummary(data) {
  return summary(data);
}
