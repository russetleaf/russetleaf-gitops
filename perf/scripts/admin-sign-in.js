// This program is licensed under the terms of the GNU General Public License v3.0.
//
// The admin sign-in journey (step 5.9): staging only, never production, since only
// staging has the test identity provider (step 5.8). Until step 5.8 adds the sign-in
// through that provider, the journey requests only what needs no credential: the
// dashboard's address, which redirects to the sign-in page, and the sign-in page
// itself. It runs only when ADMIN_SIGN_IN=true, which only staging's TestRuns set.

import { discover, get, options as runOptions, summary } from './lib-common.js';

export function adminSignIn() {
  get('/wp-admin/', 'admin-redirect', 302);
  get('/wp-login.php', 'admin-sign-in-page');
}

export const options = runOptions({ admin_sign_in: 'adminSignIn' });

export function setup() {
  return discover();
}

export function handleSummary(data) {
  return summary(data);
}

export default adminSignIn;
