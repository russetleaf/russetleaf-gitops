// This program is licensed under the terms of the GNU General Public License v3.0.
//
// The search journey (step 5.9): WordPress's search page for a word taken from a post's
// title, which runs a database query on every request.

import { discover, get, options as runOptions, pick, summary } from './lib-common.js';

export function search(data) {
  get(`/?s=${encodeURIComponent(pick(data.terms))}`, 'search');
}

export const options = runOptions({ search: 'search' });

export function setup() {
  return discover();
}

export function handleSummary(data) {
  return summary(data);
}

export default search;
