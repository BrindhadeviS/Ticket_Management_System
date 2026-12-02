// Updated Phase‑1 sandbox test script – see accompanying explanation for changes.

/**
 * Phase‑1 Sandbox Test & Verification Script
 *
 * PURPOSE
 *   • Create a logical PostgreSQL backup with `pg_dump`.
 *   • Restore that backup into a *new* sandbox database (unique per run).
 *   • Abort on any backup/restore failure – no empty DB is allowed.
 *   • Apply **only** Migration 006 (even if already recorded in schema_migrations).
 *   • Run verification suite with strict assertions:
 *        – edge‑case history handling
 *        – column defaults
 *        – safe timestamp parsing
 *        – pre‑ vs post‑migration data‑count & relationship checks (including test records)
 *        – attachment table existence
 *   • Drop the sandbox DB **only** if it was created by this run.
 *   • No changes to production DB, migrations, or application code.
 */

import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import pg from 'pg';
import dotenv from 'dotenv';
import { execSync } from 'child_process';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
dotenv.config({ path: path.resolve(__dirname, '../.env') });

const { Pool } = pg;

// -------------------------------------------------------------------
// Configuration (read from .env or fallback defaults)
// -------------------------------------------------------------------
const config = {
  host: process.env.DB_HOST || 'localhost',
  port: parseInt(process.env.DB_PORT || '5432', 10),
  user: process.env.DB_USER || 'postgres',
  password: process.env.DB_PASSWORD || '',
};

const pgDumpPath =
  'C:\\Program Files\\PostgreSQL\\18\\bin\\pg_dump.exe';

const pgRestorePath =
  'C:\\Program Files\\PostgreSQL\\18\\bin\\pg_restore.exe';

// Production‑test DB name (the one we back‑up).
const prodDbName = process.env.DB_NAME || 'ticket-management-test';
// Sandbox name – timestamped to guarantee uniqueness and safe identification.
const sandboxDbName = `${prodDbName}_sandbox_phase1_${Date.now()}`;
let sandboxCreated = false;

// -------------------------------------------------------------------
// Helper – abort with a clear message and propagate the error.
// -------------------------------------------------------------------
function abort(message) {
  console.error(`\n❌  ${message}`);
  // Throw an error so callers can perform cleanup before exiting.
  throw new Error(message);
}

// -------------------------------------------------------------------
// Step 1 – Logical backup with pg_dump (custom format)
// -------------------------------------------------------------------

function backupDatabase() {
  console.log('\n[1/8] Creating logical backup via pg_dump...');

  const backupDir = path.resolve(__dirname, '../backups');
  if (!fs.existsSync(backupDir)) {
    fs.mkdirSync(backupDir, { recursive: true });
  }

  const timestamp = Date.now();
  const dumpFile = path.join(
    backupDir,
    `backup_${prodDbName}_${timestamp}.dump`
  );

  const dumpCmd = [
    `"${pgDumpPath}"`,
    '-Fc',
    `-f "${dumpFile}"`,
    `-d "${prodDbName}"`,
    `-h "${config.host}"`,
    `-p "${config.port}"`,
    `-U "${config.user}"`,
  ].join(' ');

  try {
    execSync(dumpCmd, {
      stdio: 'inherit',
      env: { ...process.env, PGPASSWORD: config.password },
    });
  } catch (e) {
    abort(`pg_dump failed – backup not created: ${e.message}`);
  }

  // Verify the backup file exists.
  if (!fs.existsSync(dumpFile)) {
    abort('Backup file was not created.');
  }

  // Verify the backup file is non-empty.
  const stats = fs.statSync(dumpFile);

  if (stats.size === 0) {
    abort('Backup file is empty – pg_dump produced no output.');
  }

  console.log(`✓ Backup created at: ${dumpFile}`);
  return dumpFile;
}


// -------------------------------------------------------------------
// Step 2 – Restore dump into a brand‑new sandbox DB
// -------------------------------------------------------------------
async function restoreToSandbox(dumpFile) {
  console.log('\n[2/8] Restoring dump into sandbox database...');
  const sysPool = new Pool({ ...config, database: 'postgres' });

  try {
    await sysPool.query(`CREATE DATABASE "${sandboxDbName}"`);
    sandboxCreated = true;

    console.log(`✓ Empty sandbox database "${sandboxDbName}" created.`);

    const restoreCmd = [
      `"${pgRestorePath}"`,
      `-d "${sandboxDbName}"`,
      `-h "${config.host}"`,
      `-p "${config.port}"`,
      `-U "${config.user}"`,
      `"${dumpFile}"`,
    ].join(' ');

    execSync(restoreCmd, {
      stdio: 'inherit',
      env: { ...process.env, PGPASSWORD: config.password },
    });

    const sandboxPool = new Pool({
      ...config,
      database: sandboxDbName,
    });

    try {
      await sandboxPool.query('SELECT 1');
    } finally {
      await sandboxPool.end();
    }

    console.log('✓ Dump successfully restored to sandbox.');
  } catch (e) {
    abort(`Sandbox creation or restore failed: ${e.message}`);
  } finally {
    await sysPool.end();
  }
}

// -------------------------------------------------------------------
// Step 3 – Connect to sandbox DB (single pool for the whole run)
// -------------------------------------------------------------------
function getSandboxPool() {
  return new Pool({ ...config, database: sandboxDbName });
}

// -------------------------------------------------------------------
// Step 4 – Verify required schema elements (attachment table)
// -------------------------------------------------------------------
async function verifySchema(pool) {
  console.log('\n[3/8] Verifying required schema elements...');
  const res = await pool.query(
    `SELECT table_name
     FROM information_schema.tables
     WHERE table_schema = 'public' AND table_name = 'ticket_attachments'`,
  );
  if (res.rowCount === 0) abort('Required table "ticket_attachments" does not exist in sandbox schema.');
  console.log('✓ Attachment table confirmed as "ticket_attachments".');
}

// -------------------------------------------------------------------
// Step 5 – Insert synthetic edge‑case tickets (unchanged logic)
// -------------------------------------------------------------------
async function injectEdgeCases(pool) {
  console.log('\n[4/8] Inserting synthetic edge‑case tickets...');
  const run = async (sql, desc) => {
    try {
      await pool.query(sql);
    } catch (e) {
      abort(`Failed to insert ${desc}: ${e.message}`);
    }
  };

  await run(
    `INSERT INTO tickets (id, title, description, category, sub_category, item, status, created_by, history)
     VALUES ('TKT-TEST-NULL-HIST', 'Test Null History', 'Desc', 'IT Support',
             'Hardware', 'Laptop', 'Open', 2, NULL)`,
    'NULL‑history record',
  );

  await run(
    `INSERT INTO tickets (id, title, description, category, sub_category, item, status, created_by, history)
     VALUES ('TKT-TEST-EMPTY-HIST', 'Test Empty History', 'Desc', 'IT Support',
             'Hardware', 'Laptop', 'Open', 2, '[]'::jsonb)`,
    'empty‑array history record',
  );

  await run(
    `INSERT INTO tickets (id, title, description, category, sub_category, item, status, created_by, history)
     VALUES ('TKT-TEST-SCALAR-HIST', 'Test Scalar History', 'Desc', 'IT Support',
             'Hardware', 'Laptop', 'Open', 2, '"legacy scalar string"'::jsonb)`,
    'scalar‑string history record',
  );

  await run(
    `INSERT INTO tickets (id, title, description, category, sub_category, item, status, created_by, approver_id, history)
     VALUES (
       'TKT-TEST-CONFLICT-HIST',
       'Test Conflicting History',
       'Desc',
       'IT Support', 'Hardware', 'Laptop',
       'Open',
       2,
       5,
       '[{"note":"Sent directly to Support Team","to":"Open","from":"—"}]'::jsonb
     )`,
    'conflicting‑direct‑to‑support record',
  );

  console.log('✓ Edge‑case tickets inserted.');
}

// -------------------------------------------------------------------
// Step 6 – Capture pre‑migration counts (now includes edge‑case records)
// -------------------------------------------------------------------
async function capturePreMigrationCounts(pool) {
  const cnt = await pool.query(`
    SELECT
      (SELECT COUNT(*) FROM tickets) AS tickets,
      (SELECT COUNT(*) FROM employees) AS employees,
      (SELECT COUNT(*) FROM ticket_attachments) AS attachments,
      (SELECT COUNT(*) FROM ticket_attachments WHERE ticket_id IS NOT NULL) AS attachment_refs
  `);
  return cnt.rows[0];
}

// -------------------------------------------------------------------
// Step 7 – Reset Migration 006 columns to NULL before re‑running migration
// -------------------------------------------------------------------
async function resetMigrationColumns(pool) {
  console.log('\n[5/8] Checking Migration 006 columns...');

  const requiredColumns = [
    'stage_entered_at',
    'is_stage_time_approximate',
    'is_direct',
    'is_direct_approximate',
  ];

  const result = await pool.query(
    `SELECT column_name
     FROM information_schema.columns
     WHERE table_schema = 'public'
       AND table_name = 'tickets'
       AND column_name = ANY($1::text[])`,
    [requiredColumns],
  );

  const existingColumns = result.rows.map(row => row.column_name);

  if (existingColumns.length === 0) {
    console.log(
      '✓ Migration 006 columns do not exist yet. Skipping reset.',
    );
    return;
  }

  if (existingColumns.length !== requiredColumns.length) {
    abort(
      'Partial Migration 006 schema detected. Manual inspection required.',
    );
  }

  await pool.query(`
    UPDATE tickets
    SET stage_entered_at = NULL,
        is_stage_time_approximate = NULL,
        is_direct = NULL,
        is_direct_approximate = NULL
  `);

  console.log('✓ Existing Migration 006 columns reset in sandbox.');
}

// -------------------------------------------------------------------
// Step 8 – Apply Migration 006 using a **single dedicated client**
// -------------------------------------------------------------------
async function applyMigration006(pool) {
  console.log('\n[6/8] Applying Migration 006 (only) to sandbox DB...');
  const sqlPath = path.resolve(__dirname, '../sql/006_add_stage_tracking.sql');
  const sql = fs.readFileSync(sqlPath, 'utf8');

  const client = await pool.connect(); // dedicated client for the whole transaction
  try {
    await client.query('BEGIN');
    await client.query(sql);
    await client.query('COMMIT');
    console.log('✓ Migration 006 executed successfully.');
  } catch (e) {
    await client.query('ROLLBACK');
    abort(`Migration 006 failed: ${e.message}`);
  } finally {
    client.release();
  }
}

// -------------------------------------------------------------------
// Step 9 – Verification suite (assertions)
// -------------------------------------------------------------------
async function runVerification(pool, preCounts) {
  console.log('\n[7/8] Running verification test suite...');

  const assert = (cond, msg) => {
    if (!cond) abort(msg);
  };

  // -------------------------------------------------
  // 9a – Edge‑case classification results
  // -------------------------------------------------
  const edgeRes = await pool.query(`
    SELECT id, is_direct, is_direct_approximate, stage_entered_at, is_stage_time_approximate
    FROM tickets
    WHERE id LIKE 'TKT-TEST-%'
    ORDER BY id
  `);

  const conflictRow = edgeRes.rows.find(r => r.id === 'TKT-TEST-CONFLICT-HIST');
  assert(
    conflictRow && conflictRow.is_direct === null && conflictRow.is_direct_approximate === true,
    'Conflict record classification incorrect.',
  );

  const scalarRow = edgeRes.rows.find(r => r.id === 'TKT-TEST-SCALAR-HIST');
  assert(
    scalarRow && scalarRow.is_direct === null && scalarRow.is_direct_approximate === true,
    'Scalar‑history record classification incorrect.',
  );

  const nullHistRow = edgeRes.rows.find(r => r.id === 'TKT-TEST-NULL-HIST');
  assert(nullHistRow, 'NULL‑history test record missing after migration.');

  const emptyHistRow = edgeRes.rows.find(r => r.id === 'TKT-TEST-EMPTY-HIST');
  assert(emptyHistRow, 'Empty‑history test record missing after migration.');

  console.log('✓ Edge‑case classification assertions passed.');

  // -------------------------------------------------
  // 9b – Column defaults (is_direct must have NO default)
  // -------------------------------------------------
  const defaults = await pool.query(`
    SELECT column_name, column_default
    FROM information_schema.columns
    WHERE table_name = 'tickets'
      AND column_name IN ('is_direct', 'is_direct_approximate', 'stage_entered_at')
  `);
  const isDirectCol = defaults.rows.find(c => c.column_name === 'is_direct');
  assert(isDirectCol && !isDirectCol.column_default, 'Column is_direct should NOT have a default value.');
  console.log('✓ Column default assertions passed.');

  // -------------------------------------------------
  // 9c – safe_parse_iso_timestamptz behavior
  // -------------------------------------------------
  console.log('\n[8/8] Testing safe_parse_iso_timestamptz...');
  const parseTests = [
    { input: '2026-11-17T03:45:00.000Z', shouldBeNull: false, label: 'Valid ISO‑8601 Z' },
    { input: '2026-11-17T09:15:00+05:30', shouldBeNull: false, label: 'Valid ISO‑8601 +05:30' },
    { input: '2026-11-17T09:15:00', shouldBeNull: true, label: 'Missing timezone' },
    { input: '2026-02-31T12:00:00Z', shouldBeNull: true, label: 'Invalid calendar date' },
    { input: '2026-11-17T25:61:00Z', shouldBeNull: true, label: 'Invalid time' },
    { input: '2026-11-17T12:00:00+99:99', shouldBeNull: true, label: 'Invalid offset' },
    { input: '17 Nov, 09:15', shouldBeNull: true, label: 'Legacy localized format' },
    { input: 'not-a-date', shouldBeNull: true, label: 'Arbitrary text' },
    { input: null, shouldBeNull: true, label: 'NULL value' },
  ];

  for (const { input, shouldBeNull, label } of parseTests) {
    const res = await pool.query(`SELECT safe_parse_iso_timestamptz($1) AS ts`, [input]);
    const gotNull = res.rows[0].ts === null;
    assert(
      gotNull === shouldBeNull,
      `safe_parse_iso_timestamptz test failed for "${label}" – expected ${shouldBeNull ? 'NULL' : 'non‑NULL'}`,
    );
  }
  console.log('✓ safe_parse_iso_timestamptz assertions passed.');

  // -------------------------------------------------
  // 9d – Data‑count & relationship integrity (pre vs post)
  // -------------------------------------------------
  const postCounts = await pool.query(`
    SELECT
      (SELECT COUNT(*) FROM tickets) AS tickets,
      (SELECT COUNT(*) FROM employees) AS employees,
      (SELECT COUNT(*) FROM ticket_attachments) AS attachments,
      (SELECT COUNT(*) FROM ticket_attachments WHERE ticket_id IS NOT NULL) AS attachment_refs
  `);
  const pc = postCounts.rows[0];

  assert(pc.tickets === preCounts.tickets, 'Ticket count changed after migration.');
  assert(pc.employees === preCounts.employees, 'Employee count changed after migration.');
  assert(pc.attachments === preCounts.attachments, 'Attachment count changed after migration.');
  assert(
    pc.attachment_refs === preCounts.attachment_refs,
    'Attachment foreign‑key relationships altered after migration.',
  );

  console.log('✓ Data‑count and relationship integrity verified.');
}

// -------------------------------------------------------------------
// Step 10 – Cleanup (drop sandbox DB only if created by this run)
// -------------------------------------------------------------------
async function cleanupSandbox() {
  if (!sandboxCreated) {
    console.log('\nSkipping cleanup: this run did not create a sandbox.');
    return;
  }

  console.log('\nCleaning up: dropping sandbox database...');

  const sysPool = new Pool({
    ...config,
    database: 'postgres',
  });

  try {
    await sysPool.query(
      `SELECT pg_terminate_backend(pid)
       FROM pg_stat_activity
       WHERE datname = $1
         AND pid <> pg_backend_pid()`,
      [sandboxDbName],
    );

    await sysPool.query(
      `DROP DATABASE "${sandboxDbName}"`,
    );

    sandboxCreated = false;

    console.log(`✓ Sandbox "${sandboxDbName}" removed.`);
  } catch (e) {
    console.error(`⚠️ Failed to drop sandbox DB: ${e.message}`);
    throw e;
  } finally {
    await sysPool.end();
  }
}

// -------------------------------------------------------------------
// Main driver – orchestrates the steps with robust cleanup on failure
// -------------------------------------------------------------------
async function main() {
  console.log('====================================================');
  console.log('PHASE 1: DATABASE FOUNDATION & TEST VERIFICATION');
  console.log('====================================================');

  // 1️⃣ Backup
  const dumpFile = backupDatabase();

  // 2️⃣ Restore to sandbox
  await restoreToSandbox(dumpFile);

  // 3️⃣ Connect to sandbox
  const sandboxPool = getSandboxPool();

  try {
    // 4️⃣ Verify required schema elements.
    await verifySchema(sandboxPool);

    // 5️⃣ Edge‑case data insertion.
    await injectEdgeCases(sandboxPool);

    // 6️⃣ Capture pre‑migration counts (includes edge‑case records).
    const preCounts = await capturePreMigrationCounts(sandboxPool);

    // 7️⃣ Reset Migration 006 columns to NULL before re‑running migration.
    await resetMigrationColumns(sandboxPool);

    // 8️⃣ Migration 006 only (single client transaction).
    await applyMigration006(sandboxPool);

    // 9️⃣ Run verification/assertion suite.
    await runVerification(sandboxPool, preCounts);
  } finally {
    await sandboxPool.end();
  }

  // 10️⃣ Cleanup
  await cleanupSandbox();

  console.log('\n✅  Phase‑1 sandbox test completed successfully.');
}

// -------------------------------------------------------------------
// Execute with top‑level error handling that also triggers cleanup
// -------------------------------------------------------------------
main()
  .catch(async (err) => {
    console.error(`\n❌ Phase-1 sandbox test failed: ${err.message}`);

    try {
      await cleanupSandbox();
    } catch (cleanupError) {
      console.error(
        `❌ Sandbox cleanup failed: ${cleanupError.message}`,
      );
    }

    process.exitCode = 1;
  });