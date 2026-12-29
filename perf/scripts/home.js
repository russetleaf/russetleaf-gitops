// This program is licensed under the terms of the GNU General Public License v3.0.
//
// The home page journey (step 5.9): the front page, as most visitors first see it.
// Run alone with the smoke profile, or as part of mix.js.

import { discover, get, options as runOptions, summary } from './lib-common.js';

export function home() {
  get('/', 'home');
}

export const options = runOptions({ home: 'home' });

export function setup() {
  return discover();
}

export function handleSummary(data) {
  return summary(data);
}

export default home;
