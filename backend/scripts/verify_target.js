import pool from '../src/config/db.js';

async function verifyTarget() {
  console.log('--- VERIFYING TARGET DATABASE AFTER MIGRATIONS ---');

  // 1. Check migrations applied
  const migRes = await pool.query('SELECT filename, applied_at FROM schema_migrations ORDER BY filename');
  console.log('Schema Migrations Applied:');
  migRes.rows.forEach(r => console.log(`  - ${r.filename} at ${r.applied_at}`));

  // 2. Check counts
  const tktRes = await pool.query('SELECT count(*) FROM tickets');
  const empRes = await pool.query('SELECT count(*) FROM employees');
  const catRes = await pool.query('SELECT count(*) FROM categories');
  const attRes = await pool.query('SELECT count(*) FROM ticket_attachments');
  const clarRes = await pool.query('SELECT count(*) FROM ticket_clarifications');

  console.log('\nEntity Counts:');
  console.log(`  - Tickets: ${tktRes.rows[0].count} (Expected: 64 intact)`);
  console.log(`  - Employees: ${empRes.rows[0].count} (Expected: 19 intact)`);
  console.log(`  - Categories: ${catRes.rows[0].count} (Expected: 10 intact)`);
  console.log(`  - Attachments: ${attRes.rows[0].count} (Expected: 10 intact)`);
  console.log(`  - Clarifications: ${clarRes.rows[0].count} (Expected: 7 intact)`);

  // 3. Check stage_entered_at backfill
  const nullStageRes = await pool.query('SELECT count(*) FROM tickets WHERE stage_entered_at IS NULL');
  console.log(`\nStage Tracking Verification:`);
  console.log(`  - Tickets with NULL stage_entered_at: ${nullStageRes.rows[0].count} (Expected: 0)`);

  // 4. Check is_direct classification breakdown
  const directBreakdown = await pool.query(`
    SELECT
      is_direct,
      is_direct_approximate,
      count(*)
    FROM tickets
    GROUP BY is_direct, is_direct_approximate
    ORDER BY is_direct NULLS LAST, is_direct_approximate
  `);
  console.log('\nis_direct Breakdown:');
  directBreakdown.rows.forEach(r => {
    console.log(`  - is_direct=${r.is_direct}, approximate=${r.is_direct_approximate}: ${r.count} tickets`);
  });

  // 5. Test safe_parse_iso_timestamptz on target DB
  const parseRes = await pool.query(`
    SELECT
      public.safe_parse_iso_timestamptz('2026-11-17T03:45:00.000Z') AS valid_z,
      public.safe_parse_iso_timestamptz('2026-11-17T09:15:00+05:30') AS valid_offset,
      public.safe_parse_iso_timestamptz('2026-02-31T12:00:00Z') AS invalid_feb31,
      public.safe_parse_iso_timestamptz('2026-11-17T09:15:00') AS missing_tz,
      public.safe_parse_iso_timestamptz('17 Nov, 09:15') AS legacy_string
  `);
  console.log('\nFunction Verification (safe_parse_iso_timestamptz):');
  console.log('  - Valid Z:', parseRes.rows[0].valid_z ? 'OK' : 'FAIL');
  console.log('  - Valid +05:30:', parseRes.rows[0].valid_offset ? 'OK' : 'FAIL');
  console.log('  - Invalid Feb 31 caught safely:', parseRes.rows[0].invalid_feb31 === null ? 'OK' : 'FAIL');
  console.log('  - Missing TZ rejected safely:', parseRes.rows[0].missing_tz === null ? 'OK' : 'FAIL');
  console.log('  - Legacy format rejected safely:', parseRes.rows[0].legacy_string === null ? 'OK' : 'FAIL');

  // 6. Test AI tables
  const aiTables = await pool.query(`
    SELECT table_name
    FROM information_schema.tables
    WHERE table_name IN ('ai_conversations', 'ai_messages')
  `);
  console.log('\nAI Tables in Target DB:', aiTables.rows.map(r => r.table_name).join(', '));

  await pool.end();
}

verifyTarget().catch(err => {
  console.error('Target verification error:', err);
  process.exit(1);
});
