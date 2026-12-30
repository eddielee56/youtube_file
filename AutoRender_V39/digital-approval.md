# V39 digital approval

After LEE reviews the complete draft, Muse stores the decision at the runtime project's `approvals/<event_key url-quoted>.approval.json`. Use Python `urllib.parse.quote(event_key, safe='')` for the filename. The JSON object has `event_key`, `draft_sha256`, `approved_by` (exactly `LEE`), `approved_at` (ISO 8601 with timezone), `decision` (`approved` or `rejected`), and `note` (a string). Restrict write access to the project and approval directory to trusted operators. The record is trusted project data, not a signature or proof of identity.

Compute `draft_sha256` from the entire parsed V39 draft using `autorender_v39.draft_sha256(item)`. It hashes UTF-8 bytes from Python `json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)`. Input may be UTF-8 with a BOM. Formatting and object key order are ignored, while changing any field value invalidates the record.

The review decision supplies the preview confirmation. The effective `checked_at` is the approval date in UTC+8. The original draft stays intact so the next validation can recompute its hash. The two-day freshness limit and `valid_until` still apply. If there is an explicit digital record, a rejection or hash mismatch stops the run even if manual flags exist. Drafts without a record can still use the existing manual preview approval fields.

V43 considers the latest digital decision, unless a newer weekly report already selects another event. It validates the selected draft before switching the weekly topic and backs up the prior report as `weekly_topic_review.json.bak`. Dry runs report readiness without switching topics. Preview approval does not authorize publication.
