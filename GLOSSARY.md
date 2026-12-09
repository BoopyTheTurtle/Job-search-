# Job Search Bot

A personal bot that collects job postings once a week from sources whose terms allow it
and emails one digest per search.

## Crawling

**Source**:
One job board, API, feed or employer career site the bot reads postings from.
_Avoid_: Feed, provider, site

**Crawl**:
One weekly pass over every enabled source. All searches share it.
_Avoid_: Scrape, fetch run

**Posting**:
One job advertisement as a source publishes it. Duplicates from several sources collapse
into one posting.
_Avoid_: Job ad, listing, vacancy

**Source yield**:
The share of a source's new postings that reach at least one digest. It measures source
quality.
_Avoid_: Hit rate, conversion

## Searching

**Search**:
One profile of wanted roles, places, languages and seniority, with its own digest and
email. The user's word "stream" means a search.
_Avoid_: Stream, profile, feed

**Digest**:
The weekly email of one search: its new matching postings, ranked by score.
_Avoid_: Newsletter, report

**Role family**:
A group of related job titles that a search asks for, such as software development or
private equity.
_Avoid_: Category, job type

**Applied AI**:
The role family for people who build products, automations and agents with existing AI
models: AI engineers, AI automation specialists, agent developers, AI solutions and
forward-deployed engineers. It excludes training models, ML research and data science.
_Avoid_: AI/ML, vibe coding jobs, prompt jobs

**Degree gate**:
Posting wording that makes a degree a hard requirement ("PhD required", "Master's in
Computer Science required"). Wording that accepts equivalent experience is no gate.
_Avoid_: Degree requirement

## Places

**Home country**:
The country the candidate lives in: Latvia. Postings there count as eligible.

**Eligible region**:
A region a remote posting must allow work from for the candidate to apply.
_Avoid_: Allowed location

**Hybrid region**:
A region where a search accepts hybrid postings. A hybrid posting anywhere in Latvia
counts.
