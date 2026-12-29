// This program is licensed under the terms of the GNU General Public License v3.0.
//
// The request mix (step 5.9): every journey at once, each as its own scenario at its
// share of the profile's rate (lib-common.js, RATES_PER_MINUTE). The smoke and load
// TestRuns, the production baseline and the regression gate run this script. The admin
// sign-in joins only where ADMIN_SIGN_IN=true (staging); production leaves it out.

import { discover, options as runOptions, summary } from './lib-common.js';
import { home } from './home.js';
import { posts } from './posts.js';
import { search } from './search.js';
import { restApi } from './rest-api.js';
import { adminSignIn } from './admin-sign-in.js';

export { home, posts, search, restApi, adminSignIn };

const journeys = { home: 'home', posts: 'posts', search: 'search', rest_api: 'restApi' };
if (__ENV.ADMIN_SIGN_IN === 'true') journeys.admin_sign_in = 'adminSignIn';

export const options = runOptions(journeys);

export function setup() {
  return discover();
}

export function handleSummary(data) {
  return summary(data);
}
