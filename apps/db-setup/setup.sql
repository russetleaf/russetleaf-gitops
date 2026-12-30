-- The db-setup Job's statements (Phase 3 step 3.1, spec approach 4), run as the RDS
-- master user straight to the instance rl-aws-wordpress over TLS (step 1.6 decision 8,
-- answered B). Every statement is idempotent: on the first demo they create the
-- database and the user; on later demos, restored from the final snapshot, they find
-- both and change nothing.
--
-- The database's character set and collation are russetleaf.dev's
-- (platform/mariadb/base/database.yaml), so a dump moves between the sites unchanged.
CREATE DATABASE IF NOT EXISTS `wordpress`
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_520_ci;

-- The user wordpress signs in with IAM tokens through the AWS authentication plugin
-- (ADR 3007; step 1.6 decision 2, answered A: end-to-end IAM from RDS Proxy to MariaDB,
-- so no password exists for it anywhere), and only over TLS.
CREATE USER IF NOT EXISTS 'wordpress'@'%'
  IDENTIFIED WITH AWSAuthenticationPlugin AS 'RDS'
  REQUIRE SSL;

-- The privileges of russetleaf.dev's WordPress users (platform/mariadb/base/database.yaml),
-- on the wordpress database only.
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, DROP, ALTER, INDEX,
  CREATE TEMPORARY TABLES, LOCK TABLES
  ON `wordpress`.* TO 'wordpress'@'%';
