# ADR-0005: Prune and compress the store on the `data` branch

Date: 2026-12-09 · Status: Accepted · Amends: ADR-0002 (state storage)

## Context
ADR-0002 commits a raw `jobbot.sqlite` to the `data` branch and expected it to grow a
few MB a month. It grew to 100.5 MB in seven weeks instead. Arbeitnow alone supplied 93%
of the stored postings, and fewer than 1% of them reached a digest. GitHub rejects files
over 100 MB, so every weekly run from 2026-10-28 to 2026-12-03 failed to push its data
and sent no digest. The failure step was skipped, so no `crawl-failure` issue warned us.

## Decision
- Keep SQLite on the `data` branch, but commit it gzip-compressed as `jobbot.sqlite.gz`.
- Clear `description_text` for postings that reached no digest once they are 14 days
  old. Keep their dedupe keys and sightings, so they still count as seen.
- A failed push of the `data` branch fails the run and opens the `crawl-failure` issue.

## Alternatives rejected
- **Git LFS:** the free tier caps storage and bandwidth at 1 GB, and every weekly
  checkout of the database counts against the bandwidth cap.
- **Actions cache or artifacts:** rejected in ADR-0002 for the same reason, eviction.
- **Pruning alone:** buys time but leaves the store one noisy source away from the limit.

## Consequences
- The digest of a pruned posting can no longer be rebuilt from the store; its title, link
  and dedupe key survive.
- Each run decompresses the store before the crawl and compresses it after.
- Branch history still keeps every past version. Squash the `data` branch if a clone
  grows slow.
