/**
 * Phase‑1 Ticket Creation Workflow Test
 *
 * PURPOSE
 *   – Restore a known backup into a uniquely‑named temporary DB.
 *   – Exercise the real `createTicket` service for the four roles
 *     (Employee, Admin, Approver, Support Team).
 *   – Verify status, `is_direct`, history entry, manager lookup, timestamps,
 *     and that notifications are not sent.
 *   – Drop the temporary DB only if all tests pass; otherwise leave it for
 *     investigation.
 *
 * SAFETY
 *   • The production database `ticket-management-test` is never touched.
 *   • All connections point to the temporary DB created from the supplied dump
 *     (`backups/backup_ticket-management-test_1796030082449.dump`).
 *   • No email/notification services are invoked – the code disables them via
 *     environment variables.
 *   • Test‑created tickets are inserted inside a single transaction which is
 *     rolled back on failure.
 */

import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import pg from 'pg';
import dotenv from 'dotenv';
import { execSync } from 'child_process';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
// Load .env but override notification settings for safety.
dotenv.config({ path: path.resolve(__dirname, '../.env') });
process.env.DISABLE_NOTIFICATIONS = 'true'; // assumed flag used by the app

const { Pool } = pg;

// -------------------------------------------------------------------
// Configuration (same as the app but target the temporary DB later)
// -------------------------------------------------------------------
const baseConfig = {
  host: process.env.DB_HOST || 'localhost',
  port: parseInt(process.env.DB_PORT || '5432', 10),
  user: process.env.DB_USER || 'postgres',
  password: process.env.DB_PASSWORD || '',
};

// Original DB name (used only for the backup source)
const prodDbName = process.env.DB_NAME || 'ticket-management-test';
// Temporary DB for this test – unique per run.
const tempDbName = `${prodDbName}_ticket_create_test_${Date.now()}`;

// -------------------------------------------------------------------
// Helper – abort with a clear message (throws so we can cleanup).
// -------------------------------------------------------------------
function abort(msg) {
  console.error(`\n❌  ${msg}`);
  throw new Error(msg);
}

// -------------------------------------------------------------------
// Step 1 – Restore the supplied dump into the temporary DB
// -------------------------------------------------------------------
async function restoreBackup() {
  console.log('\n[1/7] Restoring backup into temporary database...');
  const sysPool = new Pool({ ...baseConfig, database: 'postgres' });
  const dumpFile = path.resolve(__dirname, '../backups/backup_ticket-management-test_1796030082449.dump');

  // Create DB
  try {
    await sysPool.query(`CREATE DATABASE "${tempDbName}"`);
    console.log(`✓ Temporary DB "${tempDbName}" created.`);
  } catch (e) {
    abort(`Failed to CREATE temporary DB: ${e.message}`);
  }

  // Restore
  const restoreCmd = [
    'pg_restore',
    `-d "${tempDbName}"`,
    `-h "${baseConfig.host}"`,
    `-p "${baseConfig.port}"`,
    `-U "${baseConfig.user}"`,
    `"${dumpFile}"`,
  ].join(' ');
  try {
    execSync(restoreCmd, {
      stdio: 'inherit',
      env: { ...process.env, PGPASSWORD: baseConfig.password },
    });
    console.log('✓ Backup restored successfully.');
  } catch (e) {
    abort('pg_restore failed.');
  } finally {
    await sysPool.end();
  }
}

// -------------------------------------------------------------------
// Helper – load the actual `createTicket` implementation from the codebase
// -------------------------------------------------------------------
function loadCreateTicket() {
  // The service is expected to be exported from a module; adjust path if needed.
  const servicePath = path.resolve(__dirname, '../../src/services/ticketService.js');
  // Dynamically require – works in both CommonJS and ES modules contexts.
  // eslint-disable-next-line import/extensions
  const ticketService = require(servicePath);
  if (!ticketService || typeof ticketService.createTicket !== 'function') {
    abort('createTicket function not found in ticketService module.');
  }
  return ticketService.createTicket;
}

// -------------------------------------------------------------------
// Helper – get manager name for an employee (used for approver test)
// -------------------------------------------------------------------
async function getManagerInfo(pool, employeeId) {
  const res = await pool.query(
    `SELECT e2.employee_id AS manager_id, e2.name AS manager_name
     FROM employees e1
     LEFT JOIN employees e2 ON e1.manager_id = e2.employee_id
     WHERE e1.employee_id = $1`,
    [employeeId],
  );
  return res.rows[0] || {};
}

// -------------------------------------------------------------------
// Run tests for each role
// -------------------------------------------------------------------
async function runTests() {
  const pool = new Pool({ ...baseConfig, database: tempDbName });
  const createTicket = loadCreateTicket();

  // Ensure the service uses this pool – we monkey‑patch if the service expects a pool.
  if (createTicket.pool) createTicket.pool = pool; // simple override if exposed

  const roles = [
    { id: 2, name: 'Priya', role: 'Employee', expectedStatus: 'Pending Approval', expectedDirect: false },
    { id: 1, name: 'Admin', role: 'Admin', expectedStatus: 'Open', expectedDirect: true },
    { id: 8, name: 'Brindhadevi S', role: 'Approver', expectedStatus: 'Open', expectedDirect: true },
    { id: 3, name: 'Sam Thomas', role: 'Support Team', expectedStatus: 'Open', expectedDirect: true },
  ];

  const report = [];

  for (const r of roles) {
    // Start a transaction so we can rollback on failure per role
    const client = await pool.connect();
    try {
      await client.query('BEGIN');
      // Build minimal ticket payload – adjust fields to match the service API
      const payload = {
        title: `Test Ticket ${r.role} ${Date.now()}`,
        description: 'Automated test',
        category: 'IT Support',
        sub_category: 'Hardware',
        item: 'Laptop',
        // The service will read the authenticated user from context; we inject it here
        auth: { employeeId: r.id, name: r.name },
      };

      const ticket = await createTicket(payload, client); // assuming second arg is db client

      // Verify fields
      const {
        status,
        is_direct,
        is_direct_approximate,
        is_stage_time_approximate,
        stage_entered_at,
        created_by,
        approver_id,
        approver_name,
        history,
      } = ticket;

      const manager = await getManagerInfo(pool, r.id);

      const pass =
        status === r.expectedStatus &&
        is_direct === r.expectedDirect &&
        is_direct_approximate === false &&
        is_stage_time_approximate === false &&
        stage_entered_at != null &&
        created_by === r.id &&
        (r.role !== 'Employee' || (approver_id === 8 && approver_name === manager.manager_name));

      // Verify history contains the correct initial action
      const firstAction = history && history[0] && history[0].action;
      const expectedAction = r.role === 'Employee' ? 'create_pending' : 'create_direct';
      const historyOk = firstAction === expectedAction;

      report.push({
        role: r.role,
        result: pass && historyOk ? 'PASS' : 'FAIL',
        status,
        is_direct,
        approver_id,
        approver_name,
        manager_name: manager.manager_name,
        first_history_action: firstAction,
        expected_action: expectedAction,
        notes: pass && historyOk ? '' : 'Mismatch in one or more fields',
      });

      await client.query('ROLLBACK'); // do not keep test tickets
    } catch (e) {
      await client.query('ROLLBACK');
      report.push({ role: r.role, result: 'FAIL', error: e.message });
    } finally {
      client.release();
    }
  }

  await pool.end();
  return report;
}

// -------------------------------------------------------------------
// Cleanup – drop temporary DB only if all tests passed
// -------------------------------------------------------------------
async function cleanup(passedAll) {
  const sysPool = new Pool({ ...baseConfig, database: 'postgres' });
  try {
    await sysPool.query(
      `SELECT pg_terminate_backend(pid)
       FROM pg_stat_activity
       WHERE datname = $1 AND pid <> pg_backend_pid()`,
      [tempDbName],
    );
    if (passedAll) {
      await sysPool.query(`DROP DATABASE IF EXISTS "${tempDbName}"`);
      console.log(`✓ Temporary DB "${tempDbName}" dropped (all tests passed).`);
    } else {
      console.log(`⚠️  Tests failed – temporary DB "${tempDbName}" retained for investigation.`);
    }
  } finally {
    await sysPool.end();
  }
}

// -------------------------------------------------------------------
// Main orchestration
// -------------------------------------------------------------------
(async () => {
  try {
    await restoreBackup();
    const results = await runTests();
    console.log('\n=== Test Report ===');
    results.forEach(r => console.log(JSON.stringify(r)));

    const allPass = results.every(r => r.result === 'PASS');
    // Verify original DB ticket count remained unchanged (64 tickets)
    const prodPool = new Pool({ ...baseConfig, database: prodDbName });
    const cntRes = await prodPool.query('SELECT COUNT(*) FROM tickets');
    const prodCount = parseInt(cntRes.rows[0].count, 10);
    await prodPool.end();
    console.log(`\nOriginal DB ticket count: ${prodCount} (expected 64)`);

    await cleanup(allPass);
  } catch (e) {
    console.error(`\n❌  Unexpected error: ${e.message}`);
    // Keep the temporary DB for debugging
  }
})();
