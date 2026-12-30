# Application answer quality

## Bidder workflow

Open a job from OfferPath To do. On each new application site, choose **Allow on this site** and approve Chrome’s permission prompt. OfferPath automatically includes answers on tracked applications on permitted sites, including sites already granted access. Untracked tabs are excluded. **Stop & clear** discards answers and the pending preview and pauses capture for this job tab until **Resume answers**. To disable the site permanently, revoke site access in Chrome’s extension settings. You can still send a screenshot without enabling this option.

The extension records the latest observed value per question at form changes, focus changes, navigation actions and screenshot capture. It does not record keystrokes. For a multi-step form, keep using the same tab and origin. Changing origins starts a new snapshot. Previously authorized sites start automatically. Grant access only for new sites. Check the field count before sending. The preview freezes the captured answers together with the screenshot. Retake it after correcting an answer.

## Admin review

In **Review screenshots** or a saved screenshot's **View** dialog, open the quality indicator to inspect the observed questions. The snapshot is supplied by the browser and does not prove what the employer received. A high rating does not prove human authorship. Confirmation, application counts and payment are independent.

- **High** requires all observed fields filled, at least two profile matches and no outstanding concerns or unassessed written responses.
- **Mid** covers mixed results, including generic or repeated answers, unverified details and optional gaps.
- **Low** flags a profile mismatch or clearly irrelevant answer, or sufficient evidence of required gaps, placeholders or very poor completion.
- **Unrated** means insufficient usable information. Older screenshots are not retroactively scored.

Only recognized contact details and selected written responses are retained as values. Other supported controls record completion only. Sensitive fields are filtered by type and label. Do not enable on unrelated or sensitive forms. Screenshots themselves can still show personal information. Reports require workspace admin access, expire with their screenshot and are removed when the underlying image is cleared.

When AI screenshot review is enabled, up to six written responses are assessed separately for relevance and specificity using the configured local model (localhost, loopback or private IP). The prompt includes the selected questions and answers only. Text can contain personal information. If the model is unavailable, the field remains marked **Not assessed**. Profile comparison uses the assigned mailbox and saved Pilot fields, with labeled account notes as a fallback.

## Coverage

The form reader works on accessible labeled controls in the main document. Embedded forms, custom widgets, closed shadow roots, non-English labels, multi-origin applications and answers entered before enabling may be missed. Repeated questions across steps can replace earlier values. Snapshots are bounded to 100 questions and 24,000 serialized characters. Long responses are clipped to 1,200 characters. Ratings describe the captured fields only.

Deploy the platform first, then update the bidder Chrome extension from Job sourcing. Test with a non-production application and compare the preview count and saved report before rolling out to bidders.
