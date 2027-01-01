<?php
/**
 * The burst test's staging posts (Phase 2 step 2.6), run by the Job burst-posts-<action>
 * with WP-CLI against staging WordPress's database.
 *
 * Usage: wp eval-file burst-posts.php create <count> | reset | delete
 *
 * - create <count>: makes sure <count> published posts tagged burst-test exist (it
 *   creates only the missing ones, so it can run again), from paragraphs written for
 *   the test below (no copied content), then prints one line starting with
 *   RL_BURST_IDS and every burst-test post's ID, lowest first, for the sender's list.
 *   The Job sets no SUMMARY_QUEUE_URL, so the summary-queue plugin registers no hook
 *   and publishing these posts queues nothing; the script refuses to run if it is set.
 * - reset: deletes the summary meta (step 2.3's three protected keys) of every
 *   burst-test post, so the next run summarizes them all again.
 * - delete: the clean-up: deletes every burst-test post for good (no trash) and the
 *   burst-test tag.
 *
 * It runs only where WordPress's environment type is staging.
 *
 * This program is licensed under the terms of the GNU General Public License v3.0.
 *
 * @package RussetLeaf
 */

const RL_BURST_TAG          = 'burst-test';
const RL_BURST_MAX_POSTS    = 1000;
// PENDING: the summary's meta key names wait on Phase 2 step 2.3's decision 2 (the names of the
// summarizer's role, capability and meta keys), recommendation A; these follow it.
const RL_BURST_SUMMARY_KEYS = array( '_rl_summary', '_rl_summary_model', '_rl_summary_prompt_version' );

/**
 * Paragraphs written for the test, on running a small self-hosted site. Each post takes
 * six of the twelve, chosen by its number, so the posts differ in order and content.
 */
const RL_BURST_PARAGRAPHS = array(
	'A small site that runs on its own hardware has to answer the same questions as a large one: what happens when a disk fails, when a certificate expires, or when an update breaks a plugin. The difference is that one person answers them, so every answer has to be written down and tested before it is needed, rather than remembered during an outage.',
	'Backups are only as good as the last restore. A nightly dump that nobody has loaded into a fresh database is a hope, not a backup. A monthly restore drill, timed from the moment the database is declared lost to the moment the site answers again, turns the hope into a measured recovery time that can be compared with the target.',
	'Monitoring starts with the question a visitor would ask: does the front page load, and does it load quickly? An outside check that fetches the page every minute answers it from where visitors are. Inside the cluster, the metrics explain why the answer changed: a slow database query, a full disk, or a pod that keeps restarting.',
	'Every change to the cluster goes through Git. A pull request shows what will change, the checks render the manifests and test them, and the deployment tool applies only what was merged. When something goes wrong, the history shows what changed and when, and reverting the commit is the rollback.',
	'Caching does most of the work for a blog. Pages that are the same for every visitor can be served from memory for minutes at a time, and the database sees only the requests that really need it: comments, searches and the editor. Measuring the cache hit rate during a load test shows how much headroom the cache really provides.',
	'Security on a small site is mostly about removing what is not needed. No password sign-in where a single sign-on provider can be used, no write access to the code from the web server, no open ports beyond the ones the site needs, and no secret stored in plain text in a repository, even a private one.',
	'Upgrades are safest when they are small and frequent. A minor version every few weeks, tested in staging with the same data shape as production, rarely surprises anyone. A major version left for a year becomes a project of its own, with deprecated settings, changed defaults and plugins that no longer load.',
	'A staging environment earns its cost only when it matches production closely enough to catch problems. The same image, the same chart and a scrubbed copy of the production database make most problems appear in staging first, where they cost an afternoon rather than an outage.',
	'Load tests answer a planning question: how much traffic can the site take before visitors notice? Running the same test after each significant change shows whether a release made the site slower, and a breakpoint test shows where it fails and whether it recovers on its own once the load falls.',
	'Logs are most useful when they are searchable from one place. Shipping every pod and node log to a central store, with labels for the application and the environment, means an error in the web server can be followed to the database query that caused it without signing in to each machine.',
	'Costs on a small site come from a few large items: the hardware and its power on premises, and in the cloud the always-on services such as load balancers, gateways and databases. A monthly review against each supplier\'s bill keeps the totals honest and shows when a cheaper option has become worth the effort.',
	'Documentation is what lets a site outlive the memory of the person who built it. A runbook for each alert, a setup guide for each manual procedure and a decision record for each significant choice mean that the next person, or the same person a year later, can rebuild the site from nothing.',
);

if ( 'staging' !== wp_get_environment_type() ) {
	WP_CLI::error( 'burst-posts.php runs only on staging (WP_ENVIRONMENT_TYPE=staging).' );
}

/**
 * Every burst-test post's ID, lowest first.
 *
 * @return int[]
 */
function rl_burst_ids() {
	return array_map(
		'intval',
		get_posts(
			array(
				'post_type'        => 'post',
				'post_status'      => 'any',
				'tag'              => RL_BURST_TAG,
				'fields'           => 'ids',
				'posts_per_page'   => -1,
				'orderby'          => 'ID',
				'order'            => 'ASC',
				'no_found_rows'    => true,
				'suppress_filters' => true,
			)
		)
	);
}

/**
 * Post number $n's content: six of the paragraphs, as paragraph blocks.
 *
 * @param int $n The post's number, from 1.
 * @return string
 */
function rl_burst_content( $n ) {
	$count  = count( RL_BURST_PARAGRAPHS );
	$blocks = array();
	for ( $k = 0; $k < 6; $k++ ) {
		// A step of 5 is coprime with 12, so the six paragraphs are always different.
		$paragraph = RL_BURST_PARAGRAPHS[ ( $n + 5 * $k ) % $count ];
		$blocks[]  = "<!-- wp:paragraph -->\n<p>" . esc_html( $paragraph ) . "</p>\n<!-- /wp:paragraph -->";
	}
	return implode( "\n\n", $blocks );
}

/**
 * Create the missing posts up to $wanted, then print every burst-test post's ID.
 *
 * @param int $wanted The number of posts wanted.
 */
function rl_burst_create( $wanted ) {
	if ( '' !== (string) getenv( 'SUMMARY_QUEUE_URL' ) ) {
		WP_CLI::error( 'SUMMARY_QUEUE_URL is set: publishing would queue every post. Run in the Job, which leaves it unset.' );
	}
	wp_defer_term_counting( true );
	$existing = count( rl_burst_ids() );
	for ( $n = $existing + 1; $n <= $wanted; $n++ ) {
		$post_id = wp_insert_post(
			array(
				'post_type'    => 'post',
				'post_status'  => 'publish',
				'post_title'   => sprintf( 'Burst test post %03d', $n ),
				'post_content' => rl_burst_content( $n ),
			),
			true
		);
		if ( is_wp_error( $post_id ) ) {
			WP_CLI::error( "post {$n}: " . $post_id->get_error_message() );
		}
		wp_set_post_tags( $post_id, array( RL_BURST_TAG ) );
	}
	wp_defer_term_counting( false );
	$ids = rl_burst_ids();
	WP_CLI::line( 'RL_BURST_IDS ' . implode( ' ', $ids ) );
	WP_CLI::success( sprintf( '%d burst-test posts (%d created).', count( $ids ), max( 0, $wanted - $existing ) ) );
}

/**
 * Delete the summary meta of every burst-test post.
 */
function rl_burst_reset() {
	$ids = rl_burst_ids();
	foreach ( $ids as $post_id ) {
		foreach ( RL_BURST_SUMMARY_KEYS as $key ) {
			delete_post_meta( $post_id, $key );
		}
	}
	WP_CLI::success( sprintf( 'Summaries cleared on %d burst-test posts.', count( $ids ) ) );
}

/**
 * Delete every burst-test post for good, and the tag.
 */
function rl_burst_delete() {
	$ids = rl_burst_ids();
	foreach ( $ids as $post_id ) {
		if ( ! wp_delete_post( $post_id, true ) ) {
			WP_CLI::error( "post {$post_id} was not deleted" );
		}
	}
	$term = get_term_by( 'slug', RL_BURST_TAG, 'post_tag' );
	if ( $term ) {
		wp_delete_term( $term->term_id, 'post_tag' );
	}
	WP_CLI::success( sprintf( '%d burst-test posts and the %s tag deleted.', count( $ids ), RL_BURST_TAG ) );
}

$rl_burst_action = isset( $args[0] ) ? $args[0] : '';
switch ( $rl_burst_action ) {
	case 'create':
		$rl_burst_count = isset( $args[1] ) ? (int) $args[1] : 0;
		if ( $rl_burst_count < 1 || $rl_burst_count > RL_BURST_MAX_POSTS ) {
			WP_CLI::error( 'Usage: create <count>, with a count from 1 to ' . RL_BURST_MAX_POSTS . '.' );
		}
		rl_burst_create( $rl_burst_count );
		break;
	case 'reset':
		rl_burst_reset();
		break;
	case 'delete':
		rl_burst_delete();
		break;
	default:
		WP_CLI::error( 'Usage: wp eval-file burst-posts.php create <count> | reset | delete' );
}
