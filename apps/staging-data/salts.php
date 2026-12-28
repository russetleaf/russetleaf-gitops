<?php
/**
 * Throwaway keys and salts for a test Job's WP-CLI (step 5.6).
 *
 * The image's wp-config.php refuses to load without the eight keys and salts, one file
 * each. A test Job that only runs WP-CLI against the staging database signs no cookie
 * and checks no nonce, so it gets random values of its own in an emptyDir, written
 * here, rather than a mount of staging WordPress's Secret (which does not exist yet when
 * the scrub runs).
 *
 * Usage: php salts.php <folder>
 *
 * This program is licensed under the terms of the GNU General Public License v3.0.
 *
 * @package RussetLeaf
 */

if ( 2 !== $argc ) {
	fwrite( STDERR, "Usage: php salts.php <folder>\n" );
	exit( 64 );
}

$folder = $argv[1];
if ( ! is_dir( $folder ) && ! mkdir( $folder, 0700, true ) ) {
	fwrite( STDERR, "salts.php: cannot create {$folder}\n" );
	exit( 1 );
}

foreach ( array( 'AUTH_KEY', 'SECURE_AUTH_KEY', 'LOGGED_IN_KEY', 'NONCE_KEY', 'AUTH_SALT', 'SECURE_AUTH_SALT', 'LOGGED_IN_SALT', 'NONCE_SALT' ) as $name ) {
	// 48 random bytes as 64 base64 characters, above wp-config.php's 32-character minimum.
	if ( false === file_put_contents( $folder . '/' . $name, base64_encode( random_bytes( 48 ) ) ) ) {
		fwrite( STDERR, "salts.php: cannot write {$name}\n" );
		exit( 1 );
	}
}
