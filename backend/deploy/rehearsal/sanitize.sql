-- Scrubs personal data from a RESTORED COPY of the production database, so the Django takeover
-- can be rehearsed on real schema, settings, workflows and volumes without real people in it.
-- Run only on a disposable database whose name contains "rehearsal" (it refuses otherwise):
--
--   createdb los_rehearsal && pg_restore --no-owner -d los_rehearsal los-YYYYMMDD.dump
--   psql -v ON_ERROR_STOP=1 -d los_rehearsal -f backend/deploy/rehearsal/sanitize.sql
--
-- Kept, because Django's migrations and the rehearsal's checks read them: every id and foreign
-- key, workflow, settings (minus encrypted secrets), templates, rulesets, legal documents,
-- statuses, states, workflow versions, amounts and dates. Row counts are unchanged except
-- sessions and password tokens, which are deleted (both are leaf tables).
--
-- Everything that names or reaches a person is replaced; NULLs stay NULL and JSON keeps its
-- type ({} or []), so the schema's NOT NULL constraints hold. Emails are replaced by one
-- pseudonym per address (salted with a random value that exists only during this run), so the
-- links the application makes by email (a customer's cases, a draft's owner, a signer) still
-- join, and users_email_key stays unique.
--
-- Signature seals no longer verify afterwards (their signed fields changed); that is expected.
-- Stored documents (the blob folder) are not part of the database and are not needed here.

\set ON_ERROR_STOP on
DO $$
BEGIN
  IF current_database() NOT LIKE '%rehearsal%' THEN
    RAISE EXCEPTION 'Refusing to sanitize %: the database name must contain "rehearsal".', current_database();
  END IF;
END $$;

BEGIN;

CREATE TEMP TABLE sanitize_salt ON COMMIT DROP AS SELECT gen_random_uuid()::text AS salt;
CREATE FUNCTION pg_temp.pseudonym(address text) RETURNS text LANGUAGE sql STABLE AS $$
  SELECT CASE WHEN address IS NULL THEN NULL
    ELSE 'p-' || left(md5((SELECT salt FROM sanitize_salt) || lower(trim(address))), 20) || '@sanitized.invalid' END
$$;
CREATE FUNCTION pg_temp.emptied(value jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE jsonb_typeof(value) WHEN 'object' THEN '{}'::jsonb WHEN 'array' THEN '[]'::jsonb ELSE value END
$$;

-- Nobody can sign in with a copied credential; use manage.py create_admin on the copy.
DELETE FROM sessions;
DELETE FROM password_tokens;
UPDATE users SET
  email = pg_temp.pseudonym(email),
  name = 'User ' || left(id::text, 8),
  phone = CASE WHEN phone IS NULL THEN NULL ELSE '+260000000000' END,
  password_hash = CASE WHEN password_hash IS NULL THEN NULL ELSE 'sanitized' END,
  totp_secret = NULL,
  recovery_codes = CASE WHEN recovery_codes IS NULL THEN NULL ELSE '[]'::jsonb END;

UPDATE applications SET
  applicant_email = pg_temp.pseudonym(applicant_email),
  applicant_name = 'Applicant ' || left(id::text, 8),
  applicant_phone = CASE WHEN applicant_phone IS NULL THEN NULL ELSE '+260000000000' END,
  company_name = CASE WHEN company_name IS NULL THEN NULL ELSE 'Company ' || left(id::text, 8) END,
  data = '{}'::jsonb,
  contact_verification = CASE WHEN contact_verification IS NULL THEN NULL ELSE '{}'::jsonb END,
  kyc = pg_temp.emptied(kyc),
  checks = pg_temp.emptied(checks),
  verifications = pg_temp.emptied(verifications),
  valuations = pg_temp.emptied(valuations),
  identity_flags = pg_temp.emptied(identity_flags),
  info_request = pg_temp.emptied(info_request),
  lms_error = CASE WHEN lms_error IS NULL THEN NULL ELSE 'error' END;

UPDATE application_drafts SET
  email = pg_temp.pseudonym(email),
  applicant_name = CASE WHEN applicant_name IS NULL THEN NULL ELSE 'Applicant' END,
  applicant_phone = CASE WHEN applicant_phone IS NULL THEN NULL ELSE '+260000000000' END,
  company_name = CASE WHEN company_name IS NULL THEN NULL ELSE 'Company' END;

UPDATE partner_staff SET name = 'Staff ' || left(id::text, 8), nrc = CASE WHEN nrc IS NULL THEN NULL ELSE '000000/00/0' END,
  employee_number = CASE WHEN employee_number IS NULL THEN NULL ELSE 'E-' || left(id::text, 8) END;
UPDATE application_documents SET filename = CASE WHEN filename IS NULL THEN NULL ELSE 'document' END,
  pathname = 'sanitized/' || id::text, url = 'sanitized/' || id::text,
  lms_file_url = CASE WHEN lms_file_url IS NULL THEN NULL ELSE 'sanitized/' || id::text END,
  ai_analysis = pg_temp.emptied(ai_analysis),
  meta = CASE WHEN meta IS NULL THEN NULL ELSE meta - 'aiAnalysis' - 'extracted' END;
UPDATE application_events SET message = 'event', actor_label = 'Actor', detail = CASE WHEN detail IS NULL THEN NULL ELSE '{}'::jsonb END;
UPDATE audit_log SET detail = CASE WHEN detail IS NULL THEN NULL ELSE '{}'::jsonb END, actor_label = 'Actor',
  ip = CASE WHEN ip IS NULL THEN NULL ELSE '0.0.0.0' END, user_agent = CASE WHEN user_agent IS NULL THEN NULL ELSE 'sanitized' END;
UPDATE prescreens SET facts = pg_temp.emptied(facts), rule_results = pg_temp.emptied(rule_results),
  ai_review = pg_temp.emptied(ai_review), ai_error = CASE WHEN ai_error IS NULL THEN NULL ELSE 'error' END;
UPDATE appraisals SET officer_name = CASE WHEN officer_name IS NULL THEN NULL ELSE 'Officer' END, rationale = 'rationale',
  conditions = CASE WHEN conditions IS NULL THEN NULL ELSE 'conditions' END;
UPDATE consents SET ip = CASE WHEN ip IS NULL THEN NULL ELSE '0.0.0.0' END;
UPDATE locations SET latitude = -15.4167, longitude = 28.2833, note = CASE WHEN note IS NULL THEN NULL ELSE 'note' END,
  captured_by_name = CASE WHEN captured_by_name IS NULL THEN NULL ELSE 'Staff' END;
UPDATE crb_reports SET report = CASE WHEN report IS NULL THEN NULL ELSE '{}'::jsonb END;
UPDATE notifications SET title = 'notification', body = CASE WHEN body IS NULL THEN NULL ELSE 'notification' END;
UPDATE signatures SET signer_name = 'Signer', signer_email = coalesce(pg_temp.pseudonym(signer_email), signer_email),
  image = CASE WHEN image IS NULL THEN NULL ELSE '' END,
  ip = CASE WHEN ip IS NULL THEN NULL ELSE '0.0.0.0' END, user_agent = CASE WHEN user_agent IS NULL THEN NULL ELSE 'sanitized' END;
UPDATE error_reports SET message = 'error', stack = NULL, detail = CASE WHEN detail IS NULL THEN NULL ELSE '{}'::jsonb END;
-- A privacy request keeps its type, dates and outcome; its email hash becomes a hash of a hash,
-- distinct per request as before but no longer matching any real address.
UPDATE data_requests SET email_hash = md5((SELECT salt FROM sanitize_salt) || email_hash);

-- Secrets stored in settings (encrypted with the production LOS_SECRETS_KEY) are useless without
-- that key, which the rehearsal must never be given; drop them so nothing tries to decrypt them.
UPDATE settings SET value = (
  SELECT coalesce(jsonb_object_agg(k, v), '{}'::jsonb) FROM jsonb_each(value) AS e(k, v)
  WHERE NOT (jsonb_typeof(v) = 'string' AND v #>> '{}' LIKE 'enc:v1:%')
) WHERE jsonb_typeof(value) = 'object';

COMMIT;

SELECT 'users' AS table_name, count(*) FROM users UNION ALL
SELECT 'applications', count(*) FROM applications UNION ALL
SELECT 'application_documents', count(*) FROM application_documents UNION ALL
SELECT 'audit_log', count(*) FROM audit_log;
