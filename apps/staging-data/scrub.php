<?php
/**
 * The staging scrub and its check (step 5.6, spec "The scrub"), run by the Job
 * staging-scrub with `wp eval-file`, after MariaDB Operator's restore of the newest
 * production dump has completed and before staging WordPress exists.
 *
 * 1. Erasure requests: until step 5.12's erasure log exists, no past erasure can be
 *    re-applied, so a copy holding an erasure request not yet handled (a user_request post named
 *    remove_personal_data whose status is not request-completed) stops the run, as the spec asks ("a request received before
 *    5.12 stops staging runs until it is handled").
 * 2. The scrub, in one transaction: users' emails to user<ID>@example.invalid, their
 *    passwords to random values, their URLs and activation keys cleared; the user meta
 *    first_name, last_name, nickname and description cleared, and session_tokens,
 *    _application_passwords and community-events-location deleted; comments' authors'
 *    names, emails, URLs, IP addresses and user agents cleared; admin_email and
 *    new_admin_email replaced; privacy requests (user_request posts) and their meta
 *    deleted. Any failed statement rolls the whole transaction back.
 * 3. The site's addresses: https://russetleaf.dev and https://www.russetleaf.dev to
 *    https://staging.russetleaf.dev in every table (`wp search-replace --all-tables`), so
 *    media., docs. and mail domains are untouched.
 * 4. The check: every text column of the users, user meta, comments, comment meta and
 *    options tables is searched in MariaDB for an email address outside example.invalid
 *    and the site's own russetleaf.dev, empty values being allowed; any match fails the
 *    Job, so WordPress is never started on the copy. Posts and post meta (published
 *    content, which may quote addresses) are counted for the run's report, not failed.
 *    Only counts are printed, never a value, so no address the check finds reaches the
 *    Job's log or the run's results.
 *
 * Lines starting with "RESULT " are copied into the run's summary by staging-test.sh.
 * The copy is pseudonymous, not anonymous: logins and display names remain.
 *
 * This program is licensed under the terms of the GNU General Public License v3.0.
 *
 * @package RussetLeaf
 */

// phpcs:disable WordPress.DB.DirectDatabaseQuery -- a one-off scrub of a disposable copy

/**
 * Prints a result line for the run's summary.
 *
 * @param string $text The line, with no personal data.
 */
function rl_staging_result( string $text ): void {
	WP_CLI::line( 'RESULT ' . $text );
}

/**
 * Runs one statement inside the transaction, rolling back and stopping on an error.
 *
 * @param string $what  What the statement does, for the log.
 * @param string $query The SQL, already prepared.
 * @param bool   $quiet Whether to leave the row count out of the log.
 * @return int The rows it changed.
 */
function rl_staging_query( string $what, string $query, bool $quiet = false ): int {
	global $wpdb;
	$rows = $wpdb->query( $query ); // phpcs:ignore WordPress.DB.PreparedSQL.NotPrepared -- prepared by the caller
	if ( false === $rows || '' !== $wpdb->last_error ) {
		$wpdb->query( 'ROLLBACK' );
		WP_CLI::error( "Scrub failed at: {$what}; rolled back" );
	}
	if ( ! $quiet ) {
		WP_CLI::log( "{$what}: {$rows} row(s)" );
	}
	return (int) $rows;
}

global $wpdb;

// 1. Erasure requests not yet handled, before anything is changed. WordPress marks a
// handled request with the status 'request-completed' ("Admin has handled the request",
// wp-includes/post.php); pending, confirmed and failed requests still stop the run, as
// spec 5.6 sets ("stops staging runs until it is handled").
$rl_erasures = (int) $wpdb->get_var(
	$wpdb->prepare(
		"SELECT COUNT(*) FROM {$wpdb->posts} WHERE post_type = %s AND post_name = %s AND post_status <> %s",
		'user_request',
		'remove_personal_data',
		'request-completed'
	)
);
if ( $rl_erasures > 0 ) {
	rl_staging_result( "Erasure requests not yet handled in the copy: {$rl_erasures}; the erasure log is step 5.12's, so none can be re-applied: the run stops until they are handled" );
	WP_CLI::error( "{$rl_erasures} erasure request(s) in the copy and no erasure log (step 5.12): staging runs stop until they are handled" );
}
rl_staging_result( 'Erasure requests not yet handled in the copy: 0. Erasure log: not yet created (step 5.12), so no past erasure is re-applied' );

// 2. The scrub, in one transaction.
$rl_counts = array();
if ( false === $wpdb->query( 'START TRANSACTION' ) ) {
	WP_CLI::error( 'Cannot start the transaction' );
}

$rl_counts['users'] = rl_staging_query(
	'Users: emails, URLs and activation keys',
	$wpdb->prepare(
		"UPDATE {$wpdb->users} SET user_email = CONCAT('user', ID, %s), user_url = '', user_activation_key = ''",
		'@example.invalid'
	)
);

// A new random password for each user, hashed as WordPress hashes passwords; nobody
// knows any of them, so no production password works on staging.
foreach ( $wpdb->get_col( "SELECT ID FROM {$wpdb->users}" ) as $rl_user_id ) {
	rl_staging_query(
		'Users: a random password',
		$wpdb->prepare(
			"UPDATE {$wpdb->users} SET user_pass = %s WHERE ID = %d",
			wp_hash_password( wp_generate_password( 64, true, true ) ),
			(int) $rl_user_id
		),
		true
	);
}

$rl_counts['usermeta cleared'] = rl_staging_query(
	'User meta: names, nicknames and descriptions',
	$wpdb->prepare(
		"UPDATE {$wpdb->usermeta} SET meta_value = '' WHERE meta_key IN (%s, %s, %s, %s)",
		'first_name',
		'last_name',
		'nickname',
		'description'
	)
);
$rl_counts['usermeta deleted'] = rl_staging_query(
	'User meta: sessions, application passwords and event locations',
	$wpdb->prepare(
		"DELETE FROM {$wpdb->usermeta} WHERE meta_key IN (%s, %s, %s)",
		'session_tokens',
		'_application_passwords',
		'community-events-location'
	)
);
$rl_counts['comments'] = rl_staging_query(
	'Comments: authors, emails, URLs, IP addresses and user agents',
	"UPDATE {$wpdb->comments} SET comment_author = '', comment_author_email = '', comment_author_url = '', comment_author_IP = '', comment_agent = ''"
);
$rl_counts['options'] = rl_staging_query(
	'Options: admin_email and new_admin_email',
	$wpdb->prepare(
		"UPDATE {$wpdb->options} SET option_value = %s WHERE option_name IN (%s, %s)",
		'admin@example.invalid',
		'admin_email',
		'new_admin_email'
	)
);
rl_staging_query(
	'Privacy requests: their meta',
	$wpdb->prepare(
		"DELETE pm FROM {$wpdb->postmeta} pm JOIN {$wpdb->posts} p ON p.ID = pm.post_id WHERE p.post_type = %s",
		'user_request'
	)
);
$rl_counts['privacy requests'] = rl_staging_query(
	'Privacy requests',
	$wpdb->prepare( "DELETE FROM {$wpdb->posts} WHERE post_type = %s", 'user_request' )
);

if ( false === $wpdb->query( 'COMMIT' ) ) {
	WP_CLI::error( 'The scrub did not commit' );
}
rl_staging_result(
	sprintf(
		'Scrub committed: %d user(s), %d user meta value(s) cleared and %d deleted, %d comment(s), %d option(s), %d privacy request(s) deleted',
		$rl_counts['users'],
		$rl_counts['usermeta cleared'],
		$rl_counts['usermeta deleted'],
		$rl_counts['comments'],
		$rl_counts['options'],
		$rl_counts['privacy requests']
	)
);

// 3. The site's addresses.
foreach ( array( 'https://russetleaf.dev', 'https://www.russetleaf.dev' ) as $rl_from ) {
	$rl_replaced = WP_CLI::runcommand(
		sprintf( 'search-replace %s %s --all-tables --format=count', escapeshellarg( $rl_from ), escapeshellarg( 'https://staging.russetleaf.dev' ) ),
		array(
			'return'     => true,
			'launch'     => false,
			'exit_error' => true,
		)
	);
	rl_staging_result( "search-replace {$rl_from}: " . trim( (string) $rl_replaced ) . ' replacement(s)' );
}

// 4. The check: counts only. MariaDB's REGEXP is PCRE2, so the lookahead allows the two
// domains; (?i) makes it case-insensitive whatever the column's collation.
// Pending the operator: spec 5.6 decision 24 (MariaDB's REGEXP, counts per column,
// rather than the Approach's `wp db search`).
$rl_pattern = '(?i)[a-z0-9._%+-]+@(?!(example\\.invalid|russetleaf\\.dev)([^a-z0-9.-]|$))[a-z0-9.-]+\\.[a-z]{2,}';

/**
 * The number of rows in each text column of a table that hold a disallowed address.
 *
 * @param string $table   The table's full name.
 * @param string $pattern The regular expression.
 * @return array<string, int> Counts by column, matches only.
 */
function rl_staging_matches( string $table, string $pattern ): array {
	global $wpdb;
	$columns = $wpdb->get_col(
		$wpdb->prepare(
			'SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND DATA_TYPE IN (%s, %s, %s, %s, %s, %s)',
			DB_NAME,
			$table,
			'char',
			'varchar',
			'tinytext',
			'text',
			'mediumtext',
			'longtext'
		)
	);
	$found = array();
	foreach ( $columns as $column ) {
		$count = (int) $wpdb->get_var(
			$wpdb->prepare( "SELECT COUNT(*) FROM `{$table}` WHERE `{$column}` <> '' AND `{$column}` REGEXP %s", $pattern ) // phpcs:ignore WordPress.DB.PreparedSQL.InterpolatedNotPrepared -- names from information_schema
		);
		if ( '' !== $wpdb->last_error ) {
			WP_CLI::error( "The check could not search {$table}.{$column}" );
		}
		if ( $count > 0 ) {
			$found[ "{$table}.{$column}" ] = $count;
		}
	}
	return $found;
}

$rl_failed = array();
foreach ( array( $wpdb->users, $wpdb->usermeta, $wpdb->comments, $wpdb->commentmeta, $wpdb->options ) as $rl_table ) {
	$rl_failed += rl_staging_matches( $rl_table, $rl_pattern );
}
$rl_listed = array();
foreach ( array( $wpdb->posts, $wpdb->postmeta ) as $rl_table ) {
	$rl_listed += rl_staging_matches( $rl_table, $rl_pattern );
}

foreach ( $rl_listed as $rl_where => $rl_count ) {
	rl_staging_result( "Published content, not failed: {$rl_count} row(s) of {$rl_where} hold an address outside the allow-list" );
}
if ( array() !== $rl_failed ) {
	foreach ( $rl_failed as $rl_where => $rl_count ) {
		rl_staging_result( "Check FAILED: {$rl_count} row(s) of {$rl_where} hold an address outside the allow-list" );
	}
	WP_CLI::error( 'The scrub check found addresses outside example.invalid and russetleaf.dev: WordPress is not started' );
}
rl_staging_result( 'Scrub check passed: no address outside example.invalid and russetleaf.dev in users, user meta, comments, comment meta or options' );
