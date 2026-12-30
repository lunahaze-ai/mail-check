# AI screenshot review

In **Job sourcing → Review screenshots**, a workspace admin can turn on **Auto-approve with AI**. The setting covers pending and future screenshots for all bidders in that workspace. Turning it off prevents in-flight decisions from being applied. Previous approvals remain in place.

## Before enabling

Use a trusted vision-capable server in **Settings → Model**. OfferPath uses its configured OpenAI-compatible chat endpoint and model. For a separate vision model served at the same endpoint, set OFFERPATH_SCREENSHOT_MODEL in the web worker environment before starting it. A text-only model cannot evaluate images. A changed endpoint or model requires enabling review again.

Screenshots may contain personal data. The server receives the image and review instructions, without the sheet's expected answers. Only enable this if that endpoint is approved for these images. Check the server's own logging and retention settings. Test in a separate workspace with representative non-sensitive screenshots before enabling in production. Include failed applications, code prompts, unrelated jobs and different ATS layouts.

## What the reviewer checks

- Only the latest pending screenshot for an unfinished job is eligible. The extension and existing upload checks associate it with the job.
- AI looks only at submission status. A clear generic success screen is enough, including localized confirmations. No company, role, URL comparison or email receipt is required by AI.
- Forms, required verification and submission errors are marked unfinished. Unclear screens stay available for manual review.
- OfferPath rechecks the evidence and job before using the same checked-row workflow as manual approval. It never rejects a screenshot automatically. AI can misread an image and cannot prove its authenticity.
- The workspace database records the model, enabling operator, outcome and review token. The accepted evidence reviewer has an ai:vision: prefix. The raw model response is not stored.

## Recovery

Enabling review and receiving uploads trigger processing. Opening the review window resumes pending work and checks once a minute while visible. After a model failure, retry is eligible after five minutes on the next trigger. An interrupted claim becomes eligible after two minutes. Manual approval and rejection remain available during outages. Screenshots already classified as uncertain stay with admins.
