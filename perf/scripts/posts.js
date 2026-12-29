// This program is licensed under the terms of the GNU General Public License v3.0.
//
// The posts journey (step 5.9): one of the latest posts, picked at random from the
// paths setup() read from the REST API, so the test reads the site's own content.

import { discover, get, options as runOptions, pick, summary } from './lib-common.js';

export function posts(data) {
  get(pick(data.posts), 'post');
}

export const options = runOptions({ posts: 'posts' });

export function setup() {
  return discover();
}

export function handleSummary(data) {
  return summary(data);
}

export default posts;
