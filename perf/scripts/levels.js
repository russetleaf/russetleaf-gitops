// This program is licensed under the terms of the GNU General Public License v3.0.
//
// The load test at increasing traffic levels (Phase 3 step 5.4): the request mix at each
// multiple of the load profile's rate in LEVELS (1, 2 and 4 by default: 5, 10 and 20
// page views a second), each reached over a minute and held for LEVEL_DURATION (10
// minutes by default), with the ramping arrival rate, so every journey keeps its share
// as the total rises. The plan asks for three or more levels; spec 5.4 sets them from
// step 7.12's on-premises results, so LEVELS changes per session without a script
// change. The thresholds are recorded, not used to stop the test: each level's figures
// are read from the rl-k6 dashboard by time, and the summary gives the whole run's.

import { discover, mixJourneys, options as runOptions, stagedScenario, summary } from './lib-common.js';
import { home } from './home.js';
import { posts } from './posts.js';
import { search } from './search.js';
import { restApi } from './rest-api.js';
import { adminSignIn } from './admin-sign-in.js';

export { home, posts, search, restApi, adminSignIn };

const LEVELS = (__ENV.LEVELS || '1,2,4').split(',').map(Number);
const LEVEL_DURATION = __ENV.LEVEL_DURATION || '10m';

if (LEVELS.length < 1 || LEVELS.some((m) => !(m > 0))) {
  throw new Error(`LEVELS must be positive multiples, such as 1,2,4; got ${__ENV.LEVELS}`);
}

const STAGES = LEVELS.flatMap((multiple) => [
  ['1m', multiple],
  [LEVEL_DURATION, multiple],
]);

// Enough virtual users for the highest level, as spike.js allows 400 for 10 times.
const MAX_VUS = Math.max(100, Math.ceil(40 * Math.max(...LEVELS)));

export const options = runOptions(mixJourneys(), (journey, exec) => stagedScenario(journey, exec, STAGES, MAX_VUS));

export function setup() {
  return discover();
}

export function handleSummary(data) {
  return summary(data);
}
