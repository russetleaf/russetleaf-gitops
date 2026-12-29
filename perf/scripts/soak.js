// This program is licensed under the terms of the GNU General Public License v3.0.
//
// The soak test (Phase 1 step 7.12): the request mix at the load profile's rate (the
// baseline's, 5 page views a second) for 6 hours overnight (DURATION), to find what
// shows only after extended use. Grafana: "This test type checks for common
// performance defects that show only after extended use. Those problems include
// response time degradation, memory or other resource leaks, data saturation, and
// storage depletion." The memory, connection and disk trends are read from Grafana for
// the same window (spec 7.12).

import { arrivalScenario, discover, mixJourneys, options as runOptions, summary } from './lib-common.js';
import { home } from './home.js';
import { posts } from './posts.js';
import { search } from './search.js';
import { restApi } from './rest-api.js';
import { adminSignIn } from './admin-sign-in.js';

export { home, posts, search, restApi, adminSignIn };

const SOAK_DURATION = __ENV.DURATION || '6h';

export const options = runOptions(mixJourneys(), (journey, exec) => arrivalScenario(journey, exec, SOAK_DURATION));

export function setup() {
  return discover();
}

export function handleSummary(data) {
  return summary(data);
}
