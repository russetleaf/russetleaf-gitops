// This program is licensed under the terms of the GNU General Public License v3.0.
//
// The REST API journey (step 5.9): the latest posts from WordPress's REST API, as a
// client or a feed reader would read them.

import { discover, get, options as runOptions, summary } from './lib-common.js';

export function restApi() {
  get('/wp-json/wp/v2/posts?per_page=5', 'rest-api-posts');
}

export const options = runOptions({ rest_api: 'restApi' });

export function setup() {
  return discover();
}

export function handleSummary(data) {
  return summary(data);
}

export default restApi;
