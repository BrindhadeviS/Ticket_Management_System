-- 006_add_stage_tracking.sql

-- Step 1: Add columns without default values
ALTER TABLE tickets 
ADD COLUMN IF NOT EXISTS stage_entered_at TIMESTAMP WITH TIME ZONE,
ADD COLUMN IF NOT EXISTS is_stage_time_approximate BOOLEAN,
ADD COLUMN IF NOT EXISTS is_direct BOOLEAN,
ADD COLUMN IF NOT EXISTS is_direct_approximate BOOLEAN;

-- Step 2: Backfill existing records safely with unified evidence logic
-- 2a. Stage timing: backfill using best available timestamp
UPDATE tickets 
SET stage_entered_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP),
    is_stage_time_approximate = TRUE
WHERE stage_entered_at IS NULL;

-- 2b. Direct-to-support identification:
-- Strict unified evidence evaluation. Uses safe array indexing (history->0) 
-- guarded by jsonb_typeof to prevent evaluation on non-array JSON.
UPDATE tickets 
SET is_direct = CASE 
      -- Unambiguous Direct Evidence:
      -- Explicit note 'Sent directly' AND no approver assigned
      WHEN jsonb_typeof(history) = 'array' 
           AND (history->0) IS NOT NULL 
           AND ((history->0->>'note') ILIKE '%Sent directly to Support Team%' 
                OR ((history->0->>'to') = 'Open' AND (history->0->>'from') = '—'))
           AND (approver_id IS NULL OR approver_id = 0)
      THEN TRUE

      -- Unambiguous Employee Approval Evidence:
      -- Explicit note 'Ticket created' OR initial status 'Pending Approval' AND approver assigned
      WHEN jsonb_typeof(history) = 'array' 
           AND (history->0) IS NOT NULL 
           AND ((history->0->>'note') ILIKE '%Ticket created%' 
                OR (history->0->>'to') = 'Pending Approval')
           AND approver_id IS NOT NULL 
           AND approver_id > 0
      THEN FALSE

      -- Conflicting or Ambiguous Evidence -> Must remain NULL
      ELSE NULL
    END,
    is_direct_approximate = CASE 
      -- Unambiguous Direct Evidence:
      WHEN jsonb_typeof(history) = 'array' 
           AND (history->0) IS NOT NULL 
           AND ((history->0->>'note') ILIKE '%Sent directly to Support Team%' 
                OR ((history->0->>'to') = 'Open' AND (history->0->>'from') = '—'))
           AND (approver_id IS NULL OR approver_id = 0)
      THEN FALSE

      -- Unambiguous Employee Approval Evidence:
      WHEN jsonb_typeof(history) = 'array' 
           AND (history->0) IS NOT NULL 
           AND ((history->0->>'note') ILIKE '%Ticket created%' 
                OR (history->0->>'to') = 'Pending Approval')
           AND approver_id IS NOT NULL 
           AND approver_id > 0
      THEN FALSE

      -- Ambiguous or Conflicting Evidence -> Marked Approximate
      ELSE TRUE
    END
WHERE is_direct IS NULL AND is_direct_approximate IS NULL;

-- Step 3: Enforce defaults for future records ONLY on stage timing and approximate flags
-- NOTE: is_direct deliberately has NO default to force explicit assignment on creation
ALTER TABLE tickets 
ALTER COLUMN stage_entered_at SET DEFAULT CURRENT_TIMESTAMP,
ALTER COLUMN is_stage_time_approximate SET DEFAULT FALSE,
ALTER COLUMN is_direct_approximate SET DEFAULT FALSE;

-- Step 4: Indexing
CREATE INDEX IF NOT EXISTS idx_tickets_stage_timing 
ON tickets(status, stage_entered_at);

CREATE INDEX IF NOT EXISTS idx_tickets_is_direct 
ON tickets(is_direct);

-- Step 5: Safe ISO 8601 Timestamp Parser
-- Requires explicit timezone ('Z' or [+-]HHMM / [+-]HH:MM)
-- so malformed, invalid, or legacy entries return NULL instead of throwing casting exceptions.
CREATE OR REPLACE FUNCTION public.safe_parse_iso_timestamptz(val text) 
RETURNS timestamptz AS $$
BEGIN
  -- Strict syntax requiring explicit timezone (Z or offset)
  IF val IS NULL OR val !~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})$' THEN
    RETURN NULL;
  END IF;
  
  -- Exception-safe casting (handles invalid calendar days e.g. Feb 31, leap years, invalid hours/offsets)
  RETURN val::timestamptz;
EXCEPTION WHEN OTHERS THEN
  RETURN NULL;
END;
$$ LANGUAGE plpgsql IMMUTABLE;
