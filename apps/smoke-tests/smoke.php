<?php
/**
 * Staging's smoke tests (step 5.6, the plan's `apps/smoke-tests/` and the spec's
 * "Smoke tests"), run by the Job staging-smoke with `wp eval-file` in the release's own
 * image, once staging WordPress is healthy. Every check runs, and any failure fails the
 * Job, so a release that is corrupt, cannot load a plugin or breaks the site fails in
 * staging:
 *
 *   - the home page and the newest published posts load (200) through the Gateway with
 *     staging's real host, as visitors reach it (no X-Forwarded-Proto: the gateway
 *     replaces it, and the image always counts the site as HTTPS, step 5.2's decision 9B);
 *   - an upload goes to the staging bucket, and its deletion removes it;
 *   - `wp core verify-checksums` passes;
 *   - `wp plugin verify-checksums --all` passes for the plugins from WordPress's
 *     directory, failing on any "skipping" warning (it skips a plugin it has no
 *     checksums for and still exits 0); the others and the must-use plugins are checked
 *     against the file manifest built into the image (/opt/russetleaf/manifest/
 *     plugins.sha256, step 5.1): every listed file present with its hash, and no file
 *     the manifest does not list;
 *   - the active plugins, must-use plugins, loaded plugins and drop-ins match
 *     expected-plugins.txt;
 *   - `wp core update-db` completes, so a core update's database upgrade has run on the
 *     copy of production's data;
 *   - an authenticated REST request (/wp-json/wp/v2/users/me) succeeds with an
 *     application password made here for a test user, after the scrub;
 *   - each plugin's own check, added with the plugin (none yet).
 *
 * The PHP errors in the pods' logs are checked in Loki by staging-test.sh, for the whole
 * run. Lines starting with "RESULT " are copied into the run's summary; no password, key
 * or personal data is printed.
 *
 * This program is licensed under the terms of the GNU General Public License v3.0.
 *
 * @package RussetLeaf
 */

require_once ABSPATH . 'wp-admin/includes/file.php';
require_once ABSPATH . 'wp-admin/includes/media.php';
require_once ABSPATH . 'wp-admin/includes/image.php';
require_once ABSPATH . 'wp-admin/includes/plugin.php';
require_once ABSPATH . 'wp-admin/includes/user.php';

define( 'RL_SMOKE_GATEWAY', getenv( 'STAGING_GATEWAY' ) ? (string) getenv( 'STAGING_GATEWAY' ) : 'http://cilium-gateway-ingress-public.ingress.svc.cluster.local' );
define( 'RL_SMOKE_HOST', 'staging.russetleaf.dev' );
define( 'RL_SMOKE_EXPECTED', '/opt/staging-smoke/expected-plugins.txt' );
define( 'RL_SMOKE_MANIFEST', '/opt/russetleaf/manifest/plugins.sha256' );

$rl_smoke_failures = 0;

/**
 * Records one check's result for the log and the run's summary.
 *
 * @param string $name   The check.
 * @param bool   $ok     Whether it passed.
 * @param string $detail What it found, with no secret or personal data.
 */
function rl_smoke_check( string $name, bool $ok, string $detail = '' ): void {
	global $rl_smoke_failures;
	if ( ! $ok ) {
		++$rl_smoke_failures;
	}
	WP_CLI::line( sprintf( 'RESULT %s %s%s', $ok ? 'PASS' : 'FAIL', $name, '' === $detail ? '' : ": {$detail}" ) );
}

/**
 * A GET through the Gateway, as staging's visitors reach it through Cloudflare.
 *
 * @param string               $path    The path, starting with /.
 * @param array<string,string> $headers More headers.
 * @return array|WP_Error
 */
function rl_smoke_get( string $path, array $headers = array() ) {
	return wp_remote_get(
		RL_SMOKE_GATEWAY . $path,
		array(
			'headers'     => array_merge(
				array(
					'Host' => RL_SMOKE_HOST,
				),
				$headers
			),
			'redirection' => 0,
			'timeout'     => 30,
		)
	);
}

/**
 * Runs a WP-CLI command in its own process and returns its result.
 *
 * @param string $command The command, without "wp".
 * @return object With stdout, stderr and return_code.
 */
function rl_smoke_wp( string $command ) {
	return WP_CLI::runcommand(
		$command,
		array(
			'return'     => 'all',
			'launch'     => true,
			'exit_error' => false,
		)
	);
}

// The home page and the newest published posts.
$rl_response = rl_smoke_get( '/' );
$rl_code     = is_wp_error( $rl_response ) ? 0 : (int) wp_remote_retrieve_response_code( $rl_response );
rl_smoke_check( 'Home page', 200 === $rl_code, "HTTP {$rl_code}" );

$rl_posts = get_posts(
	array(
		'numberposts' => 3,
		'post_status' => 'publish',
		'post_type'   => 'post',
	)
);
rl_smoke_check( 'Published posts in the copy', count( $rl_posts ) > 0, count( $rl_posts ) . ' sampled' );
foreach ( $rl_posts as $rl_post ) {
	$rl_path     = (string) wp_parse_url( get_permalink( $rl_post ), PHP_URL_PATH );
	$rl_response = rl_smoke_get( '' === $rl_path ? '/' : $rl_path );
	$rl_code     = is_wp_error( $rl_response ) ? 0 : (int) wp_remote_retrieve_response_code( $rl_response );
	rl_smoke_check( "Post {$rl_post->ID}", 200 === $rl_code, "HTTP {$rl_code}" );
}

// An upload to the staging bucket, and its deletion.
$rl_tmp = wp_tempnam( 'staging-smoke.png' );
// A 1x1 PNG.
file_put_contents( $rl_tmp, base64_decode( 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==' ) ); // phpcs:ignore WordPress.WP.AlternativeFunctions
$rl_upload = media_handle_sideload(
	array(
		'name'     => 'staging-smoke.png',
		'tmp_name' => $rl_tmp,
	),
	0
);
if ( is_wp_error( $rl_upload ) ) {
	rl_smoke_check( 'Upload to the staging bucket', false, $rl_upload->get_error_code() );
} else {
	$rl_file   = (string) get_attached_file( $rl_upload );
	$rl_url    = (string) wp_get_attachment_url( $rl_upload );
	$rl_bucket = defined( 'S3_UPLOADS_BUCKET' ) ? S3_UPLOADS_BUCKET : '';
	rl_smoke_check(
		'Upload to the staging bucket',
		str_starts_with( $rl_bucket, 'rl-onprem-staging-media-' ) && str_starts_with( $rl_file, "s3://{$rl_bucket}/" ) && file_exists( $rl_file ),
		"bucket {$rl_bucket}"
	);
	rl_smoke_check( 'Upload URL on the staging media address', defined( 'S3_UPLOADS_BUCKET_URL' ) && str_starts_with( $rl_url, S3_UPLOADS_BUCKET_URL . '/' ) );
	wp_delete_attachment( $rl_upload, true );
	clearstatcache();
	rl_smoke_check( 'Upload deleted from the bucket', ! file_exists( $rl_file ) );
}

// WordPress's own checksums.
$rl_result = rl_smoke_wp( 'core verify-checksums' );
rl_smoke_check( 'wp core verify-checksums', 0 === $rl_result->return_code, trim( $rl_result->stdout . ' ' . $rl_result->stderr ) );

// Regular plugins from WordPress's directory: verify-checksums skips one it has no
// checksums for and still exits 0, so a "skipping" warning fails the check.
if ( array() === get_plugins() ) {
	rl_smoke_check( 'wp plugin verify-checksums --all', true, 'no regular plugins installed (every plugin is must-use, checked by the manifest)' );
} else {
	$rl_result = rl_smoke_wp( 'plugin verify-checksums --all' );
	rl_smoke_check(
		'wp plugin verify-checksums --all',
		0 === $rl_result->return_code && false === stripos( $rl_result->stdout . $rl_result->stderr, 'skipping' ),
		trim( $rl_result->stdout . ' ' . $rl_result->stderr )
	);
}

// The file manifest: every listed file present with its hash, and nothing unlisted.
$rl_listed  = array();
$rl_changed = array();
$rl_lines   = is_readable( RL_SMOKE_MANIFEST ) ? file( RL_SMOKE_MANIFEST, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES ) : false;
if ( false === $rl_lines || array() === $rl_lines ) {
	rl_smoke_check( 'File manifest', false, 'the image has no manifest at ' . RL_SMOKE_MANIFEST );
} else {
	foreach ( $rl_lines as $rl_line ) {
		if ( 1 !== preg_match( '/^([0-9a-f]{64})  (.+)$/', $rl_line, $rl_match ) ) {
			$rl_changed[] = 'unreadable manifest line';
			continue;
		}
		$rl_path               = ABSPATH . $rl_match[2];
		$rl_listed[ $rl_path ] = true;
		if ( ! is_file( $rl_path ) ) {
			$rl_changed[] = "missing {$rl_match[2]}";
		} elseif ( ! hash_equals( $rl_match[1], (string) hash_file( 'sha256', $rl_path ) ) ) {
			$rl_changed[] = "changed {$rl_match[2]}";
		}
	}
	foreach ( array( 'wp-content/plugins', 'wp-content/mu-plugins', 'wp-content/themes' ) as $rl_folder ) {
		if ( ! is_dir( ABSPATH . $rl_folder ) ) {
			continue;
		}
		$rl_files = new RecursiveIteratorIterator( new RecursiveDirectoryIterator( ABSPATH . $rl_folder, FilesystemIterator::SKIP_DOTS ) );
		foreach ( $rl_files as $rl_file_info ) {
			if ( $rl_file_info->isFile() && ! isset( $rl_listed[ $rl_file_info->getPathname() ] ) ) {
				$rl_changed[] = 'unlisted ' . substr( $rl_file_info->getPathname(), strlen( ABSPATH ) );
			}
		}
	}
	rl_smoke_check(
		'File manifest (plugins, must-use plugins, themes, drop-ins)',
		array() === $rl_changed,
		array() === $rl_changed ? count( $rl_listed ) . ' files match' : implode( ', ', array_slice( $rl_changed, 0, 20 ) )
	);
}

// The plugins WordPress runs against expected-plugins.txt.
$rl_expected = array(
	'active'   => array(),
	'must-use' => array(),
	'loaded'   => array(),
	'dropin'   => array(),
);
foreach ( (array) file( RL_SMOKE_EXPECTED, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES ) as $rl_line ) {
	if ( '' === trim( $rl_line ) || str_starts_with( ltrim( $rl_line ), '#' ) ) {
		continue;
	}
	$rl_parts = preg_split( '/\s+/', trim( $rl_line ) );
	if ( 2 !== count( $rl_parts ) || ! isset( $rl_expected[ $rl_parts[0] ] ) ) {
		rl_smoke_check( 'expected-plugins.txt', false, 'unreadable line' );
		continue;
	}
	$rl_expected[ $rl_parts[0] ][] = $rl_parts[1];
}
$rl_actual = array(
	'active'   => array_values( (array) get_option( 'active_plugins', array() ) ),
	'must-use' => array_keys( get_mu_plugins() ),
	'dropin'   => array_keys( get_dropins() ),
);
foreach ( $rl_actual as $rl_kind => $rl_names ) {
	$rl_missing    = array_diff( $rl_expected[ $rl_kind ], $rl_names );
	$rl_unexpected = array_diff( $rl_names, $rl_expected[ $rl_kind ] );
	rl_smoke_check(
		"Plugins: {$rl_kind}",
		array() === $rl_missing && array() === $rl_unexpected,
		trim( ( $rl_missing ? 'missing ' . implode( ' ', $rl_missing ) . ' ' : '' ) . ( $rl_unexpected ? 'unexpected ' . implode( ' ', $rl_unexpected ) : '' ) )
	);
}
$rl_included = array_flip( get_included_files() );
$rl_missing  = array();
foreach ( $rl_expected['loaded'] as $rl_name ) {
	if ( ! isset( $rl_included[ WPMU_PLUGIN_DIR . '/' . $rl_name ] ) ) {
		$rl_missing[] = $rl_name;
	}
}
rl_smoke_check( 'Plugins: loaded by russetleaf-loader.php', array() === $rl_missing, $rl_missing ? 'not loaded ' . implode( ' ', $rl_missing ) : '' );

// The database upgrade of a core update.
$rl_result = rl_smoke_wp( 'core update-db' );
rl_smoke_check( 'wp core update-db', 0 === $rl_result->return_code, trim( $rl_result->stdout ) );

// An authenticated REST request with an application password made for a test user.
// The user (the naming standard's rl-<role> rule; the name is provisional) and its
// password exist only in this run's disposable copy.
$rl_user_id = wp_insert_user(
	array(
		'user_login' => 'rl-staging-test',
		'user_pass'  => wp_generate_password( 64, true, true ),
		'user_email' => 'rl-staging-test@example.invalid',
		'role'       => 'subscriber',
	)
);
if ( is_wp_error( $rl_user_id ) ) {
	rl_smoke_check( 'REST API with an application password', false, 'test user: ' . $rl_user_id->get_error_code() );
} else {
	$rl_created = WP_Application_Passwords::create_new_application_password( $rl_user_id, array( 'name' => 'staging-smoke' ) );
	if ( is_wp_error( $rl_created ) ) {
		rl_smoke_check( 'REST API with an application password', false, 'application password: ' . $rl_created->get_error_code() );
	} else {
		$rl_response = rl_smoke_get(
			'/wp-json/wp/v2/users/me',
			array( 'Authorization' => 'Basic ' . base64_encode( 'rl-staging-test:' . $rl_created[0] ) )
		);
		$rl_code = is_wp_error( $rl_response ) ? 0 : (int) wp_remote_retrieve_response_code( $rl_response );
		$rl_body = is_wp_error( $rl_response ) ? array() : (array) json_decode( wp_remote_retrieve_body( $rl_response ), true );
		rl_smoke_check(
			'REST API with an application password',
			200 === $rl_code && (int) ( $rl_body['id'] ?? 0 ) === (int) $rl_user_id,
			"HTTP {$rl_code}"
		);
	}
	wp_delete_user( $rl_user_id );
}
unset( $rl_created );

// Each plugin's own check goes here, added with the plugin (for example, a form submits).

if ( $rl_smoke_failures > 0 ) {
	WP_CLI::error( "{$rl_smoke_failures} smoke check(s) failed" );
}
WP_CLI::success( 'Every smoke check passed' );
