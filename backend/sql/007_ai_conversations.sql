-- 007_ai_conversations.sql
-- Follows approved tms-ai-feature-implementation-plan.md Section 5.1

BEGIN;

CREATE TABLE IF NOT EXISTS ai_conversations (
  conversation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  employee_id INTEGER NOT NULL REFERENCES employees(employee_id) ON DELETE CASCADE,
  role VARCHAR(50) NOT NULL,
  title VARCHAR(255) NOT NULL,
  context_type VARCHAR(50) DEFAULT 'dashboard',
  created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ai_messages (
  message_id BIGSERIAL PRIMARY KEY,
  conversation_id UUID NOT NULL REFERENCES ai_conversations(conversation_id) ON DELETE CASCADE,
  sender VARCHAR(20) NOT NULL CHECK (sender IN ('user', 'assistant')),
  content TEXT NOT NULL,
  referenced_ticket_ids JSONB DEFAULT '[]'::jsonb,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_ai_conversations_user 
ON ai_conversations(employee_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_ai_messages_conv 
ON ai_messages(conversation_id, created_at ASC);

COMMIT;
