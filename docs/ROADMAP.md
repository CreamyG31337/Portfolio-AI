# Portfolio-AI Roadmap — Intelligence & UX

**This is the master plan. Start here.** Created 2026-06-09 from a full design review of the
collection → synthesis → presentation pipeline. If you only remember one doc, remember this one.

| Doc | Relationship to this one |
|-----|--------------------------|
| **This doc → [Phase H](#phase-h--close-the-learn--synthesize-loop-active)** | **Closed 2026-07-27:** H1–H7 shipped. Ideas quality P1–P6 closed (P5 by product judgment 2026-07-29). Measurement rig M1–M5 shipped — see §2.4. |
| **This doc → [AI Assistant](#ai-assistant--decide-chat-surface-shipped--wishlist)** | **Decide chat surface (2026-07):** Today pulse + tools shipped; wishlist is parallel polish (not blocking I/K). |
| **This doc → [§2.8 Zero-review operation](#28-zero-review-operation--backlog-do-first)** | **Do first (2026-11-12):** nothing may depend on the user reading or clicking. Ideas auto-admit into the scored universe, every directional claim gets scored, a paper book tracks "would following the system have helped", YouTube lists auto-apply. |
| **This doc → [§2.7 Attention inbox](#27-attention-inbox--personal-context-silvia-review--backlog)** | **Backlog (2026-11-12):** borrows from Silvia — persisted per-user alert inbox (Radar-style) with earnings/move alerts + email push, assistant user-memory, linked citations, export. Consumes existing artifacts; parallel to I/J/K. |
| **This doc → [Phase I](#phase-i--collection-quality--macro-context-worldmonitor-borrows)** | **Backlog (post-H):** story dedup, FRED/stress → regime, Form 4 P/S filter — from [`research/WORLDMONITOR.md`](research/WORLDMONITOR.md). Do not start until Phase H closes. |
| **This doc → [Phase J](#phase-j--event--news-catalyst-backtesting)** | **Backlog (post-I):** backtest news/world-event windows against price moves to find securities with predictable, high-magnitude responses (e.g. defense names in conflict escalations, COVID-era theme winners). Learn-layer research; not a new collector binge. |
| **This doc → [Phase K](#phase-k--youtube-captions--research-articles)** | **Backlog (post-H, prefer after I1):** pull video captions/subtitles → normalize into `research_articles`-shaped rows so existing extract/summarize/meta paths analyze them (earnings calls, IR, curated finance channels). Absorbs the deferred “earnings-call transcript” idea from Phase G. |
| [`docs/PHASE_JK_PLAN.md`](PHASE_JK_PLAN.md) | **Integration brief for Phases J + K** (2026-07-22): how captions and event playbooks plug into `research_articles` → meta / Ideas / Today / dossier / source-ROI. Read before implementing either phase. |
| [`docs/PHASE_G_PLAN.md`](PHASE_G_PLAN.md) | Phase G brief (2026-06-11): provenance, dilution, EDGAR filings, confluence. **G1–G5 + G7 shipped; G6 optional.** No longer the primary kickoff — see Phase H. |
| [`docs/INSIGHTS.md`](INSIGHTS.md) | Human thesis threads + **Decide-layer job map** (meta vs Insights eval vs Action Queue review — table + mermaid). Not Sector Insights; not fund `fund_thesis`. |
| [`docs/meta_analysis_roadmap.md`](meta_analysis_roadmap.md) | Deep detail on the meta-analysis layers (Phases 1–3 shipped). This doc supersedes its "Later phases" section as the prioritized plan. |
| [`docs/executive_trade_scoring_plan.md`](executive_trade_scoring_plan.md) | Executive conflict rubric for `chamber='Executive'` — **v1 shipped (Phase H6)**. |
| [`docs/AI_TASK_QUEUE_DESIGN.md`](AI_TASK_QUEUE_DESIGN.md) | Infra status for the AI task queue. Any new LLM job in this plan should be queue-managed. |
| [`docs/DASHBOARD_RESEARCH_LOOP.md`](DASHBOARD_RESEARCH_LOOP.md) | How the Action Queue / market brief / enrichment currently fit together. |

---

## Ops housekeeping (small, no phase)

- [ ] **Drop the split-repair backup tables** once ITA/CRWD look right on the dashboard for a
  week or two (added 2026-11-13). They were taken before `split_guard` first applied the ITA 3:1
  and CRWD 4:1 splits ([`corporate_actions.md`](corporate_actions.md)):
  `drop table bak_split_20261113_trade_log, bak_split_20261113_positions;`
- [ ] Run `scripts/export_clean_schema.py` to pick up the new `corporate_actions` table and
  `apply_stock_split()` function (added 2026-11-13).

## The one-paragraph thesis

**As of 2026-07-15:** Collect and Learn *plumbing* are ahead of the loop that joins them.
`stance_history` + `stance_outcomes` + Today / Ideas / track-record / Phase G risk signals are
live, but the system's center of gravity is still one layer too early: synthesis
(`ticker_meta_analysis`) still reasons without insider clusters, dilution/filing/confluence
events, or its own prior stance + hit rate; the **source-ROI report** (G1's reason for being)
is still unbuilt even though ~30d outcome data matured ~2026-07-10. Hold the June guardrail —
*no new collectors until Learn says which earn their keep* — and cash in that unlock before
§4.5 / §4.6 / §5.3 / G6.

*(Historical June thesis, for context: the system was production-pipeline-rich and
consumption-poor — nightly meta overwrite destroyed memory, and screens were source-centric.
Pillars 1–2 and Phases A–G largely closed those gaps; Phase H closes the Learn→Synthesize /
Learn→Collect arrows.)* The north star is unchanged: *help a human answer what to buy/sell,
with inspectable outputs* — never autonomous execution.

## The four-layer mental model

```mermaid
flowchart LR
    subgraph Collect["1 · COLLECT — rich, frozen until Learn exists"]
        A1["SearXNG market research"]
        A2["Alpha Hunter (site dorks)"]
        A3["Opportunity discovery"]
        A4["RSS + email ingest"]
        A5["Reddit / StockTwits"]
        A6["Congress + insider trades"]
        A7["ETF Watchtower holdings"]
        A8["Benchmarks / dividends"]
        A9["YouTube captions → articles ← Phase K"]
    end
    subgraph Synthesize["2 · SYNTHESIZE — shipped, healthy"]
        B1["ticker_analysis"]
        B2["ticker_meta_analysis<br/>stance · confidence · contradictions"]
        B3["sector_meta_analysis"]
        B4["market_daily_brief (regime)"]
        B5["social / congress AI"]
        B6["ui_ai_summaries"]
    end
    subgraph Decide["3 · DECIDE — exists, but buried"]
        C1["Action Queue + ai_review<br/>ALIGNED / TENSION / STALE"]
        C2["Advisory rebalance"]
        C3["Insights theses + due review<br/>/insights · llm_reply advisory"]
    end
    subgraph Learn["4 · LEARN — plumbing shipped; ROI loop open (Phase H)"]
        D1["stance_history ledger ✓"]
        D2["Outcome scoring 7/30/90d ✓"]
        D3["Stance-flip events ✓"]
        D4["Track-record screen ✓"]
        D5["Source-ROI report ← missing"]
        D6["Prior stance → meta bundle ← missing"]
        D7["Event/news catalyst backtest ← Phase J"]
    end
    Collect --> Synthesize --> Decide --> Learn
    Learn -.->|"down-weight noisy sources"| Synthesize
    Learn -.->|"kill collectors that never pay off"| Collect
    Learn -.->|"event→ticker playbooks when macro rhymes"| Decide
```

The feedback-loop confusion of early 2026 came from repeatedly enriching layer 2 (sector priors,
regime fusion — all good work) while the loop never **terminated** anywhere: no grader (layer 4)
and no surface a human reads daily (layer 3 is one card among ~15 on the dashboard). By mid-2026
those surfaces and the ledger shipped; the **2026-07-15** failure mode is different — collectors
and score plumbing without reading outcomes (or Phase G risk signals) back into synthesis.

**Decide-layer job map** (meta vs Insights eval vs Action Queue review vs fund thesis — table +
flow mermaid, circularity guards): [`INSIGHTS.md` → Analysis layers](INSIGHTS.md#analysis-layers--what-each-pass-is-for).

## Key findings from the 2026-07-15 design review

Cross-checked roadmap + Phase G + meta docs against scheduler jobs, `build_artifact_bundle` in
`meta_analysis_service.py`, and consumers of each data table. **Verdict: on track, not lost** —
architecture and discipline are sound; center of gravity is still one layer too early (Collect /
Learn plumbing ahead of Learn→Synthesize / Learn→Collect wiring).

### Three diagnostic questions

1. **Collecting as much as possible?** **Yes — arguably enough.** ~55 scheduler jobs (prices,
   benchmarks, SearXNG/RSS/email/scrape news, social, congress, US + Canadian insiders, ETF
   holdings, SEC filings, dilution, dividends). Known gaps (G6 short volume, §4.5 short interest,
   §4.6 13F, §5.3 FEC) stay **gated** behind Learn proving existing collectors earn their keep.
   **Do not add collectors now.**
2. **All available to the LLM for reasoning?** **No — biggest real gap.** Ticker meta bundle has
   analysis rows, signals, market regime, sector prior, social, articles, congress, human theses.
   It does **not** include:
   - **Insider clusters** — 130k rows + cluster detection shipped; **zero** insider consumption in
     the meta service (Today-only for humans).
   - **Dilution / SEC filing / confluence events** — Phase G risk work is Today/dossier-facing;
     invisible to `ticker_meta_analysis`.
   - **Own stance history + hit rate** — ledger writes nightly; nothing reads prior stance or
     outcomes back into the prompt (nightly amnesia). Confluence counts some signals mechanically
     but there is no LLM reasoning over “cluster + dilution + I was BULLISH at 0.8 last week.”
3. **Outputs feed back as inputs for more complex reasoning?** **Partially.** Confluence (G4) and
   Advise recombine mechanically. Contradiction drill-down exists but stays gated (~1.7/day vs
   ~10/day bar — correct). Missing: **source-ROI report** (G1 provenance’s payoff; 30d outcomes
   matured ~2026-07-10 — **highest-leverage unbuilt item**); **temporal memory** in synthesis
   (`market_brief` never reads prior briefs; sector `rotation_rank` has no delta — cannot say
   “risk-off five sessions” or “energy rank climbed three weeks”). History rows already accumulate;
   nothing reads them back.

### Data collected into a void (confirmed)

| Dead / half-wired end | Reality |
|----------------------|---------|
| **Executive trades** | Open Cabinet → `congress_trades` (`chamber='Executive'`) with Congress UI filter. **H6 shipped 2026-07-21:** executive sessions use a policy/contract rubric instead of the degenerate committee prompt. Spot-check scores after deploy; kill collector only if v1 stays useless. |
| **Weekly retro** | Computes flips + hit rates Sundays; Mailgun code shipped 2026-06-20; recipient resolves from the dashboard account (H3). Sends failed until 2026-12-30 because `mailgun_send_domain` in `system_settings` named a domain Mailgun did not have; fixed and delivery confirmed. |
| **Congress Learn exemption** | Herd → `stance_history` shipped as **Phase H5** (2026-07-20). **5.1b / 5.1c** still open. |
| **Ideas inbox labels** | H7 (2026-07-27): zero *human* Accept/Dismiss. Ideas quality **P1–P6 closed** (why-care UI, cleanup script, low-value filters, `idea_score`; P5 by product judgment 2026-07-29). ~~Habit bar remains: genuine Accept/Dismiss.~~ **2026-11-12:** human Accept/Dismiss is no longer a success bar. Ideas get measured by auto-admit + stance outcomes ([§2.8 Z1](#28-zero-review-operation--backlog-do-first)). Exclude `auto_cleanup` from label sets. |

### Failure mode to watch

Not detail-obsession — **collectors are more fun than loops.** Phase G shipped four valuable
collectors while source-ROI, retro email hookup, and bundle injection of the new signals sat
unbuilt. Hold the roadmap’s own sequencing: close Learn→Synthesize / Learn→Collect before any
new feed.

### Ordered next work → Phase I (**I4**, **I2**), then J

*Updated 2026-11-03.* **⏰ Due ~2026-12-01: K15 monthly YouTube re-check** (promoted channels,
K12/K13 lists, newsletters edge) — see the K checklist. **Data-pipeline audit (2026-11-02/03):** RSS ingest was never scheduled
(now every 3h, #660); per-ticker article sentiment was generated but never stored (now stored and
shown to ticker/meta analysis, #661); ~25% of Sep–mid-Oct transcripts held leaked model reasoning
instead of a summary (147 re-summarized via the AI queue); CI deploys ignored host-file
`AI_QUEUE_*` overrides (#662); K5 re-check done (below). **[Data-usage audit](DATA_USAGE_AUDIT.md)
(2026-11-03):** insider ingest silently dropping ~all rows since mid-Aug and Opportunity Discovery
stuck on one query since July (both fixed); newsletters (174/30d, summarized) and
`market_relationships` never reach analysis — next opportunities, ranked in that doc.

*2026-09-29.* Phase H closed 2026-07-27; Ideas quality P1–P6 + measurement rig M1–M5
shipped; I1 story dedup shipped 2026-07-29; Phase K through **K5** is done (allowlist kept,
sweep staleness fixed — re-check ~2026-11-01). Aug–Sep work went to ops and polish off-roadmap:
[Grok Bot](GROK_BOT_RESEARCH.md) weekday X sweeps → `grok_x_briefs` → Today / Action Queue
(2026-09-10/12, Bot routine live), UI glossary + help tips, PostgREST 1000-row pagination
fixes, Yahoo split-cliff back-adjustment, and Ollama routing while the 3090 was out.
Next, in order: **I4** (SEC/Fed RSS + 3 SearXNG queries — cheap), **I2** (FRED stress →
`regime_json`), then **J1–J3** (event corpus + abnormal-return engine; I1 prerequisite met).
Parallel small items: AI Assistant **A10 / A5 / A6**, Pillar 5 **5.1b / 5.1c**, measurement
**M6**. Cross-source idea clusters stay later (need widened I1).

---

## Key findings from the 2026-06-09 design review

> Status note (2026-07-15): items 1–4 and most of 5–6 were addressed by Phases A–G + Insights /
> Advise. Remaining spirit of item 5 (short interest, etc.) and the Learn→Collect dashed arrow
> are now Phase H / gated §4.5–4.6. Do not re-open Pillar 1 ledger work.

1. **Stance history is destroyed nightly.** `ticker_meta_analysis` has `UNIQUE (ticker)`
   (`database/schema/research/tables/ticker_meta_analysis.sql`) and the save path does
   `ON CONFLICT (ticker) DO UPDATE` (`web_dashboard/meta_analysis_service.py`). Yesterday's
   stance is unrecoverable. Phase 4 (outcome feedback) is **impossible** with current tables.
   Every week without a ledger is history lost forever — this is the time-sensitive item.
2. **Screens are source-centric, not decision-centric.** Congress, insiders, social, ETF,
   research, signals each have a page; no page answers "what changed and what deserves my
   attention today?"
3. **The alpha pipeline has no terminus.** `alpha_research` / `opportunity_discovery` articles
   land in the research list and stop. No triage, no accept-into-watchlist action, no feedback
   on which finds were good.
4. **The dashboard sprawls (~15 cards).** Portfolio tracking and intelligence are interleaved;
   neither is well served.
5. **No event/risk tracking that matters for micro-caps:** earnings dates, dilution filings,
   liquidity/exit risk, short interest. (Only "earnings" in the codebase is a growth ratio in
   `web_dashboard/signals/fundamental_signal.py`.)
6. **The "cheap learns" from the meta roadmap were never run** (six SQL-only audits gating the
   LLM-driven-research-selection shapes A–E).

---

## Pillar 1 — Give the system a memory (P0, do first)

### 1.1 `stance_history` append-only ledger (Research DB)

Sketch (adapt to local conventions; match `ticker_meta_analysis` migration style):

```sql
CREATE TABLE IF NOT EXISTS stance_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticker TEXT NOT NULL,
    source TEXT NOT NULL,        -- 'ticker_meta' | 'ticker_analysis' | 'action_queue' | 'sector_meta'
    fund_key TEXT,               -- NULL for fund-agnostic sources; set for action_queue rows
                                 -- (action is fund-conditional: BUY only when fund doesn't hold, etc.)
    stance TEXT NOT NULL,        -- BULLISH/BEARISH/NEUTRAL/... or BUY/SELL/RISK/WATCH
    confidence NUMERIC,
    as_of TIMESTAMPTZ NOT NULL,
    price_at_stance NUMERIC,     -- close near as_of; NULL ok, backfillable from benchmark/price data
    key_drivers JSONB,
    risk_flags JSONB,
    model_used TEXT,
    source_ref JSONB,            -- pointer back to source row (id, inputs digest)
    created_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_stance_history_ticker_asof ON stance_history (ticker, as_of DESC);
```

Wire one INSERT into each save path — start with `meta_analysis_service.py` (the overwrite
offender), then `ticker_analysis_service.py` and the action-queue AI review job. Skip the
insert when stance + confidence are unchanged from the latest ledger row for that
(ticker, source, fund_key) to avoid noise rows.

**Action-queue mapping (decided 2026-06-10):** `action_queue_ai_review` rows store only a
*non-directional* verdict (ALIGNED/TENSION/STALE) — the directional `action`
(BUY/SELL/RISK/WATCH) is computed in-memory in
`web_dashboard/action_queue_service.py::build_action_queue_items()` and never persisted.
So the ledger hook must live **inside the review job at the moment it holds the queue item**:
record the mechanical `action` as `stance` (with `fund_key`), and store the AI `verdict` +
`one_liner` in the metadata jsonb (`source_ref`). The verdict-as-metadata enables the single
best calibration question in the system: *do TENSION-flagged actions hit less often than
ALIGNED ones?* If not, the AI review pass adds no information and can be retired.

### 1.2 Outcome scoring job (no LLM)

New scheduler module (e.g. `web_dashboard/scheduler/jobs_stance_outcomes.py`), nightly, cheap:

```sql
CREATE TABLE IF NOT EXISTS stance_outcomes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    stance_id UUID NOT NULL REFERENCES stance_history(id),
    horizon_days INT NOT NULL,            -- 7 | 30 | 90
    ticker_return NUMERIC,
    benchmark_return NUMERIC,             -- ^RUT same window (micro-cap book)
    excess_return NUMERIC,
    scored_at TIMESTAMPTZ DEFAULT now(),
    UNIQUE (stance_id, horizon_days)
);
```

For each ledger row aged ≥ horizon and not yet scored: compute ticker return vs ^RUT from
existing benchmark/price data. A BULLISH stance with positive excess return = a hit. This single
table converts every stance into a scored prediction.

**Directional scoring applies only to directional stances** (BULLISH/BEARISH, BUY/SELL).
WATCH is neutral-attention and RISK means "held position + elevated fear" — scoring RISK as
bearish would mislabel it. V1: keep RISK/WATCH rows in the ledger but exclude them from
directional hit-rate; a later pass can score RISK on realized drawdown/volatility instead.
The track-record screen (§2.4) should slice hit rate by `source`, confidence band, **and the
ai_review verdict in metadata** (ALIGNED vs TENSION calibration).

### 1.3 Stance-flip detection

With history, flips are computable: compare the two latest ledger rows per (ticker, source).
Expose as `GET /api/dashboard/stance-flips?since=...`. Flips are **more interesting than
stances** — they are the top item on the Today screen (Pillar 2) and candidates for the
contradiction drill-down (Pillar 3).

---

## Pillar 2 — Decision-centric screens

Four questions, four surfaces. Mostly aggregation over existing APIs/tables; almost zero new AI.

### 2.1 "Today" briefing screen — *what changed, what needs my attention?*

New route (e.g. `/today`) + `GET /api/today/briefing`, new template + `web_dashboard/src/js/today.ts`
(remember: edit TypeScript, never `static/js`). Sidebar link via `web_dashboard/shared_navigation.py`.

Content, in priority order (every block already has a data source):

| Block | Source |
|-------|--------|
| Market regime card | existing `GET /api/dashboard/market-brief` (`regime_canonical`) |
| Stance flips since yesterday | new (Pillar 1.3) |
| Top Action Queue items + ai_review verdicts | existing `GET /api/dashboard/action-queue` |
| New high-relevance alpha/opportunity articles | `research_articles` via `research_repository.py` |
| Watchlist movers (price/signal deltas) | existing signals data |
| Upcoming dividends / events | existing dividends data; earnings once 4.4 ships |

Migrate the intelligence cards (market brief, portfolio snapshot AI, fund digest) from the
dashboard to this screen; the dashboard returns to pure portfolio tracking. This fixes the
15-card sprawl without losing anything.

### 2.2 Ideas inbox — *which new ideas merit attention?*

The missing terminus for the alpha pipeline. New `/ideas` screen showing
`alpha_research` + `opportunity_discovery` articles as a ranked triage queue
(relevance score, extracted tickers, age), with three actions per row:

- **Accept** → add ticker(s) to watchlist via `web_dashboard/watchlist_access.py`
- **Dismiss** / **Snooze**

Persist decisions in a small Research-DB table (e.g. `idea_triage(article_id, status, decided_at, notes)`).

> **Correction (2026-07-27).** This section used to claim "accept/dismiss clicks become labeled
> data for the article relevance scorer." **Retract that.** At one user's click volume the label
> count is orders of magnitude short of training a text relevance model; "Dismiss" conflates
> *junk* / *real idea, bad stock* / *already knew* / *no time*; and ranking-then-labelling-the-top
> is a bandit with no exploration, so it would confirm whatever it started believing.
>
> Ideas is a **universe-selection tool, not a measurement tool.** Accept's value is as a
> *routing action* — it admits a ticker into the nightly analysis universe, where
> `stance_history` → `stance_outcomes` already produces a real, outcome-based signal with no
> clicks required. "Which alpha sources produce ideas worth having?" is therefore answerable via
> `research_articles → stance_history.metadata->'evidence'->'article_ids' → stance_outcomes`,
> a join whose plumbing G1 already built. Empty `idea_triage` blocks **no** measurement.

**Manual watchlist (shipped 2026-07):** `/watchlist` + ticker-page Add/Remove for friend tips
and ad-hoc names (bulk paste, soft-remove, tier). Do **not** route those through Ideas —
Ideas stays discovery triage only.

> **Ideas quality (shipped 2026-07-27).** Inbox was unusable because `DATA_BACKED` (a *genre*
> label for data dumps) mapped to the top `relevance_score`, and cards truncated the model's
> own "why care" conclusion. Plan: [`.cursor/plans/ideas_inbox_quality.plan.md`](../.cursor/plans/ideas_inbox_quality.plan.md).
>
> **Shipped:** P1 why-care UI (`conclusion` primary, full text, HTML escape); P2 cleanup
> script `web_dashboard/scripts/cleanup_ideas_inbox.py` (`decided_by='auto_cleanup'`); P3
> low-value title/URL filters; P4 inbox-only `idea_score` + `low_signal` (hidden by default);
> P5 closed by product judgment 2026-07-29 (fewer, better ideas — no formal baseline left
> open). **Deliberately not shipped:** banning `stockanalysis.com` — measured 43% junk /
> 57% useful; filtering beats banning.
>
> **Label hygiene:** `auto_cleanup` rows are **not** user labels. Any triage-usage metric,
> relevance training, or "is Ideas being used?" check must filter
> `decided_by <> 'auto_cleanup'` (or it will read machine dismissals as engagement — the trap
> H7's empty-triage finding was guarding against). Undo cleanup with
> `DELETE FROM idea_triage WHERE decided_by = 'auto_cleanup';`.
>
> **Later — cross-source idea clusters (not started).** Today an “idea” is one
> `research_articles` row (Ideas inbox = Alpha/Opportunity only); email lives in a separate
> `newsletters` table; YouTube can land as `YouTube Transcript` articles (K2) but is not
> wired into I1 or Ideas yet; I1 corroboration only merges near-duplicate *Market News* titles.
> Goal: one triageable idea that can group evidence from
> news, newsletters, YouTube transcripts, and other research (story identity + shared tickers /
> themes), so Accept/Dismiss applies to the catalyst once — not once per source. Prerequisites:
> widen I1 beyond Market News (+ optional newsletter bridge); do **not** stuff friend tips or
> raw email into Ideas without a cluster layer.

### 2.3 Ticker dossier upgrade — *evidence timeline*

On ticker details, render all artifacts on one chronological axis under the price chart:
signals, congress trades, insider buys/sells, social spikes, article publications, stance
history (Pillar 1). "Three insiders bought the week before the stance flipped" is invisible
across six tabs and obvious on one timeline. Plotly (already used there) handles this as a
scatter/annotation layer on the price chart.

### 2.4 Track-record screen — *was the system right?*

Once `stance_outcomes` has ~30 days of rows: hit rate by source, sector, and confidence band;
best/worst calls; calibration (does confidence 0.8 actually hit more than 0.5?). This screen is
the input for deciding which collection jobs to keep (the Learn→Collect dashed arrow).

> ✅ **Measurement rig M1–M5 shipped 2026-07-27**
> ([`.cursor/plans/measurement_rig.plan.md`](../.cursor/plans/measurement_rig.plan.md)):
> dead-letter unscoreable rows so the queue drains; per-ticker benchmark (geography + cap
> band) recorded on each `stance_outcomes` row; sign-adjusted excess; `scoring_version`
> rescore; always-bullish / shuffled / by-direction baselines. **Headline metric is
> `hit_rate − baseline_hit_rate` (with `n`), not raw hit rate.** M5 found no detectable
> directional edge vs chance on the current sample — ordinary, not damning. **M6** (fund
> primary benchmark for portfolio reporting) is still open. Still do **not** retire or
> retune collectors until follow-ups below (CIs / pre-registered primary metric) land.

#### 2.4b Measurement follow-ups (deferred — triggers, not dates)

Deliberately out of the repair plan; each is worth doing once the rig is trustworthy.
M1–M5 are done — these remain gated on judgment / sample power, not on the jammed queue.

| Item | Why | Trigger |
|------|-----|---------|
| ~~**Insider buy-vs-sell event study**~~ | ✅ **Shipped 2026-07-27 — the positive control PASSES.** See result below. | done |
| **News-sentiment event study** | Answers "is trading on positive/negative news effective?" directly from `research_articles.sentiment` + tickers + forward returns. Also needs no clicks. | After the insider study validates the rig |
| **Confidence intervals + clustered errors** | ~29 stances per ticker over 46 days are not independent, and stances correlate across tickers on market moves. Effective *n* is in the low hundreds, not 1,884. Point estimates invite over-reading. | **Eligible** — baselines (M5) shipped; do before any source retirement |
| **Pre-registered primary metric per source** | 3 horizons × N sources × 3 confidence bands × ALIGNED/TENSION is dozens of rates; some look terrible by chance. Retiring a collector on its worst slice kills good collectors. | Before the first source-ROI retirement decision |
| **Score delistings as realized losses** | Unscoreable rows are currently dropped / dead-lettered. For a micro-cap book those are disproportionately delistings — i.e. the worst outcomes — so dropping them biases hit rate **upward**. Needs a judgment call on assumed magnitude. | After reviewing the M1 dead-letter ticker set |
| **Sector-level benchmark refinement** | Cap band + geography (repair plan M2a) is the 90% fix; sector-relative scoring is the refinement. | Only if sector slices show systematic bias after M2b |
| **M6 · Fund primary benchmark** | Effective-dated fund benchmark for *portfolio* reporting (not stance scoring). | Optional; does not block Learn→Collect decisions |

**Standing rule:** the headline number is `hit_rate − baseline_hit_rate`, never `hit_rate`
alone, and every rate ships with its `n`.

#### 2.4c Positive control — insider buy-vs-sell (shipped 2026-07-27)

[`web_dashboard/scripts/insider_event_study.py`](../web_dashboard/scripts/insider_event_study.py).
135,487 Form 4 filings → 27,734 company-day events, 900-ticker random sample.

**Within-ticker paired test** (each stock its own control, so size/sector/benchmark cancel):

```
30d   purchase - sale  +2.03%   se 0.86   t +2.36   n=253 tickers   buys won 55.3%
 7d   purchase - sale  +0.27%   se 0.45   t +0.61   n=263 tickers
```

**The rig can detect a real effect at 30d.** That is what makes the stance track record's
null result meaningful rather than merely uninformative. The 7d/30d pattern — near zero at a
week, significant at a month — matches the post-event-drift shape in the insider literature,
so the horizon scaling is corroborating rather than contradictory.

##### ⚠️ Two methodology traps this exposed — read before any future event study

1. **The cross-sectional spread has the WRONG SIGN** (−0.82% at 30d) while the paired test is
   positive. Insider purchases concentrate in small caps and sales in large caps, so when
   market cap is unknown both legs fall back to the broad index and the smaller-cap purchase
   basket is penalised. That bias does **not** cancel in a naive spread. Always pair
   within-ticker, or size-match, before comparing two baskets drawn from different parts of
   the cap spectrum.
2. **Event date must be `disclosure_date`, never `transaction_date`.** Filing lag here is a
   median of 2 days, 28% beyond 2 days, max 68. Measuring from the trade date captures moves
   nobody could have traded on and manufactures large fake alpha. Entry is the first close
   *strictly after* disclosure, since `disclosure_date` carries no reliable intraday time.

Events are deduped to (ticker, day, direction): a company-day with eight filers is one
event, not eight, or clustered filings dominate the mean and effective *n* collapses.

### 2.5 Cross-cutting polish

- **Freshness/provenance badge component**: standardized `as_of` + `model_used` chip rendered
  on every AI card/row (data already persisted nearly everywhere — Phase 1 item 7).
- **Thesis-status column on holdings tables**: latest meta stance vs the position you hold —
  ALIGNED / TENSION / STALE, the action-queue concept extended to the whole book.
- **Trade journal tie-in**: when a trade is logged, snapshot the artifacts that existed at that
  moment (stance, signals, queue verdict) so retrospectives show what the system believed at
  trade time.

### 2.6 Insights — human thesis threads (shipped + backlog)

**Shipped:** `/insights` + Research tables `ticker_theses` / `thesis_entries` /
`thesis_evidence`. Soft archive. Axes: disposition × intent. Human `review` bumps
`last_reviewed_at`. Moat bootstrap script is optional and noisy — see
[`INSIGHTS.md`](INSIGHTS.md).

**Immediate review loop (shipped 2026-07):** due queue (14d soft / 30d hard) +
`insights_thesis_evaluation` job posting advisory `llm_reply` only (no disposition flip,
no `stance_history` writes). Pattern donor: `action_queue_ai_review_job` — separate
prompt/table. Do **not** confuse with fund `thesis_update_job`. Schedule: Tue/Thu 18:30 ET
(global AI lock). **Automation quick wins (2026-07):** digest-gated skip when saved research
unchanged; soft-archive weak drafts after 3× `INSUFFICIENT_DATA`; meta inject skips
unreviewed weak/bootstrap. Details: [`INSIGHTS.md`](INSIGHTS.md).

#### Backlog R1 — Inject active theses into `ticker_meta` artifact bundle — **shipped 2026-07**

**Shipped:** `build_artifact_bundle_with_evidence` appends `### Human ticker thesis threads`
+ artifact family `"human_thesis"`. Weak/bootstrap drafts are labeled so meta does not
launder them. Gated by `META_ANALYSIS_HUMAN_THESIS` (default on) and
`META_ANALYSIS_HUMAN_THESIS_SCOPE` default **`holdings`** (production positions only) to
avoid a one-shot meta refresh backlog across every thesis ticker. Prompt rule #8 in
`TICKER_META_ANALYSIS_PROMPT` reconciles human disposition vs automated artifacts.

Widen later with `META_ANALYSIS_HUMAN_THESIS_SCOPE=holdings_or_recent` or `all`.

**Design notes (history):**

- Injection site: end of `build_artifact_bundle_with_evidence` — section
  `### Human thesis threads`, append family `"human_thesis"`.
- Pull via `format_human_theses_for_meta_bundle` (active only; truncate opening + latest
  review/`llm_reply`).
- Label bootstrap / `weak_context` clearly so meta does not launder weak SearXNG noise
  into stance (short-ticker false matches taught this the hard way).
- Keep naming distinct from fund philosophy (`Human ticker thesis` vs `fund_thesis`).

#### Backlog R2 — Ideas / Today stale + contradiction surfacing — **shipped 2026-07**

**Shipped:** Today block `theses_attention` (“Theses due / in tension”) from
`list_theses_attention` (due/stale/weak + latest `llm_reply` `TENSION`/`STALE_THESIS`).
Ideas inbox badges overlapping tickers via `thesis_attention` on idea rows — not a third
inbox. Deep links: `/insights?thesis=<id>` (and `#id`) open the thread detail.

**Design notes (history):**

- Today block candidate: “Theses due / in tension” from `list_theses_due` + latest
  `llm_reply.verdict in (TENSION, STALE_THESIS)`.
- Ideas: badge tickers that already appear as discovery/queue items — avoid a third inbox.
- After R1, meta contradictions vs human disposition can feed future work; R2 uses eval-job
  verdicts + due queue.
- Click-through to `/insights?thesis=…` for human `review` (still advisory).

#### Backlog R3 — Optional stance ledger for thesis advice — **shipped 2026-07**

**Shipped:** `insights_thesis_evaluation` calls `record_stance_safe(..., source=
"thesis_ai_review")` for `HOLDS` / `TENSION` / `STALE_THESIS` (not `INSUFFICIENT_DATA`).
Stance = suggested disposition if present, else current thesis disposition (mapped to
BULLISH/BEARISH/NEUTRAL). Metadata keeps verdict + `advisory_only`. Separate source — never
overwrites `ticker_meta_analysis` / `action_queue_ai_review` rows. Enables hit-rate
calibration of thesis advice vs queue TENSION later.

#### Advise v0 — ranked buy/sell pack — **shipped 2026-07**

**Shipped:** `advise_service.build_advise_recommendations` merges Action Queue (+ AI review +
meta conflict) with Insights attention into a ranked `advise_pack` on Today briefing (no LLM,
not auto-trade). Flags `dual_tension` when queue and thesis both say TENSION; BUY+SELL conflict
prefers SELL. UI: `#today-advise` after market regime.

#### Advise v1 — Learn reweight + lock-retry for queue review — **shipped 2026-07**

**Shipped:** Advise scores multiply by track-record hit rates (source + ALIGNED/TENSION verdict)
when sample sizes are large enough; recent confluence bullish/risk adjusts rank (risk can
downgrade BUY→RISK). `action_queue_ai_review` and `insights_thesis_evaluation` schedule a
one-shot AI-lock retry (same pattern as market brief / UI summaries) and log
`skipped_ai_lock` instead of failing silently.

### AI Assistant — Decide chat surface (**shipped** + wishlist)

**Created 2026-07-24.** Chat is a Decide-layer *consumption* surface over data Today / queue /
research already produce — not a new collector and not auto-trading. Keep wishlist work
**parallel** to Phase H (do not displace H7); prefer small PR-sized items.

#### Shipped (2026-07-24)

| Piece | What |
|-------|------|
| **Today Intelligence Pulse** | Lean context block: market brief + top candidates (`ai_intelligence_pulse.py`). Toggle: `ai_include_intelligence_pulse`. |
| **Signal fallback** | When Action Queue / Advise are empty (common: no BUYs, SELL/RISK need held), rank watchlist `signal_analysis` (SELL→BUY→WATCH; skip HOLD) — `ai_assistant_candidates.py`. |
| **v1 tools** | `list_entry_candidates`, `get_ticker_setup`, `get_market_brief`, `get_sector_rotation`, `get_signals_overview`, `get_holdings_snapshot`, `search_web`, `search_research` — question matrix in `ai_assistant_question_matrix.py`. |
| **Tool loop** | Chat handler tool rounds (max 3) + SSE `{status:"tool"}`; skip search/RAG prefetch when tools on. |
| **Reliable reads** | Service-role Supabase after fund ACL for watchlist/signals (`ai_assistant_clients.py`); degraded pulse (no market / 0 candidates) caches ≤90s instead of 6h closed-session TTL. |
| **Quality harness** | `web_dashboard/scripts/quality_test_ai_assistant_chat.py` → `verification/ai_assistant_quality_latest.json`. Offline probes still fail for Flask-bound tools (`get_holdings_snapshot` / `get_trade_history` → “Working outside of request context”); see wishlist **A10**. |
| **A11 · Chat session persistence** (2026-07-25, rebuilt 2026-12-22) | Any number of saved conversations per fund in `ai_conversations` / `ai_conversation_messages`: search, rename, pin, delete, open by link (`?chat=<id>`). Answers are generated by the server (`ai_chat_runs.py`), so leaving the page does not lose them and any browser can rejoin. Replaces the single transcript in `ai_assistant_chats`, which is kept but no longer used. |
| **A2 · Contradiction-aware pulse/candidates** (2026-07-24) | Shared `candidate_tension` / `annotate_and_demote_tension` (`ai_assistant_candidates.py`) flag + demote (not drop) live-signal-vs-stored-research conflicts across pulse + `list_entry_candidates`; formatter shows a `TENSION` column. Signal fallback now held-gates SELL/RISK (a non-held SELL is never surfaced — mirrors action-queue semantics; root-caused as fallback design, **not** dust/multi-fund). |
| **A3 · Single ranking source** (2026-07-24) | `advise_service.rank_candidate_pack` is the one builder both the chat pulse (`ai_intelligence_pulse._fetch_candidates`) and Today (`today_briefing_service.build_today_briefing`) call: `build_advise_recommendations` → shared held-gated **signal fallback** when advise is empty → A2 tension annotate + demote. Today `advise_pack` now **inherits** the signal fallback + A2 `tension` badge (+ `advise_source`), so when the queue/Insights are empty Today shows the same watchlist candidates as chat instead of "no items". Chat pulse stays held-safe: it passes **no** Insights/confluence Learn inputs (a bearish thesis / BUY→RISK flip on a non-held name would manufacture an unheld SELL/RISK) — held-gated Learn reweight in chat is deferred to **A7**. |
| **A8 · History & investigation tools** (2026-07-24) | Four read-only tools so the chat can answer past-performance / "what moved this" questions instead of being capped at the auto-injected 365-day summary (`ai_assistant_tools.py`): **`get_portfolio_performance`** (windowed total return / peak / max drawdown / downsampled equity curve; `window='all'` = since inception — wraps `calculate_portfolio_value_over_time_flask`), **`get_trade_history`** (past executed trades filtered by ticker/action/since + buy/sell summary — wraps `get_trade_log_flask`; sell rows now carry `realized_pnl` and the summary reports `realized_pnl_by_currency`, surfaced from the FIFO-computed `trade_log.pnl`/`cost_basis` stored at sell time — added 2026-07-25), **`get_price_history`** (a ticker's daily closes: high/low, % change, the 5 biggest single-day moves with dates + downsampled curve — wraps `MarketDataFetcher.fetch_price_data`), and **`search_web` widened** with a `time_range` bucket (day/week/month/year, default week) so older events are reachable. All thin wrappers (no new collectors, no auto-trading); pure read/report so A2/A3 held-safety is untouched. Token control: each history payload is capped to ≤12 curve points + ≤5 moves server-side. Question matrix gains families 11 (`portfolio_performance`) + 12 (`event_investigation`, price_history→search_web). Partially delivers wishlist **A4**. |
| **A9 · Decide/Learn read tools** (2026-07-25) | Five more read-only wrappers finishing wishlist **A4** so open-ended questions consume existing scored artifacts instead of inventing Learn answers (`ai_assistant_tools.py`): **`get_track_record`** (Learn-layer hit rate + avg excess-return vs benchmark sliced by stance source / verdict / evidence domain = source-ROI, plus best/worst calls — wraps `build_track_record_summary`; ranks sources by sample size, exposes `hit_rate_pct`), **`get_theses_attention`** (human thesis threads flagged due/stale/weak or LLM `TENSION`/`STALE_THESIS` — wraps `list_theses_attention`; advisory, never auto-trade), **`get_confluence`** (recent confluence events = independent signal families aligning on a ticker, score + bullish/risk direction — wraps `fetch_recent_confluence_events`), **`get_ideas_triage`** (untriaged Alpha Research / Opportunity Discovery from the last 14d, highest relevance first — wraps `fetch_alpha_ideas`), and **`get_earnings_calendar`** (next scheduled earnings per ticker via on-demand yfinance `.calendar`, no DB writes / no scheduler — compose with `get_holdings_snapshot` for "holdings reporting soon?"). Question matrix gains families 13–17. Prompt catalog + two compose rules added so the model routes to them. Unit tests in `tests/test_ai_assistant_wishlist_tools.py` (services mocked); live probe confirmed all five return real data. All pure read/report — A2/A3 held-safety untouched. |

**Not “market closed”:** `Market: (unavailable)` means Research DB brief fetch failed (or no row) — briefs are cached and should load after hours. UI copy is model-agnostic (“the model can call tools…”).

#### Wishlist (benefit from more changes)

Ordered by leverage for the chat surface; all stay human-in-the-loop.

| ID | Item | Why |
|----|------|-----|
| **A1** | **Multi-backend tool calling** | Tools currently default on for the GLM transport (`backend == "glm"`). Model dropdown already lists Qwen / Granite / others — extend the tool loop (or Ollama-native tools) so non-GLM picks get the same Decide path instead of prefetch-only. |
| **A2** | ✅ **shipped 2026-07-24** — Contradiction-aware pulse / candidates | Quality runs showed signal `SELL` + analysis `stance: BUY` on the same ticker (e.g. CLS.TO, MU). Now flags/demotes TENSION and held-gates non-held SELL. Today `advise_pack` UI surfaces `dual_tension` **and** the A2 `tension` badge as of A3 (2026-07-24). Still open: a softer "unconfirmed" flag for WATCH-vs-directional-stance divergence (intentionally out of scope to avoid noise). |
| **A3** | ✅ **shipped 2026-07-24** — Single ranking source with Today Advise | `advise_service.rank_candidate_pack` now the one builder for chat pulse + Today `advise_pack` (advise → held-gated signal fallback → A2). Today inherited fallback + `tension` badge + `advise_source`. Follow-up lives in **A7** (held-gated Learn reweight in chat) and optionally routing the `list_entry_candidates` tool through the same wrapper. |
| **A4** | ✅ **shipped** (**A8** 2026-07-24 + **A9** 2026-07-25) — Tool catalog v2 | **A8:** portfolio performance, trade history, price history, widened `search_web`; **realized P&L in `get_trade_history`** ✅ (2026-07-25, surfaced from persisted FIFO `trade_log.pnl`/`cost_basis`, per-currency). **A9 (2026-07-25):** `get_track_record` (source-ROI / hit rate), `get_theses_attention`, `get_confluence`, `get_ideas_triage`, `get_earnings_calendar` (on-demand yfinance). All thin read wrappers over existing artifacts — open-ended questions now consume scored Learn/Decide outputs instead of inventing them. Liquidity slice intentionally deferred (no existing scored artifact to wrap). |
| **A5** | **Pulse health in the UI** | Context preview still looks “fine” when market is unavailable. Chip or one-line reason (`research_db:…`) + optional “refresh context” when degraded. |
| **A6** | **Sector tool honesty** | `get_sector_rotation` often hits `INSUFFICIENT_DATA` when ETF Analysis articles are thin — return that reason clearly; don’t pretend sector narrative exists. (Data fix stays ETF/meta ops, not chat.) |
| **A7** | **Learn reweight in chat candidates** | Mirror Advise v1: multiply candidate scores by track-record hit rates when n is large enough, so chat discovery inherits the Learn→Decide arrow. Seam is ready — pass `track_record` (and held-safe Insights/confluence) into `rank_candidate_pack` from the chat pulse; A3 deliberately withheld those from chat to avoid manufacturing unheld SELL/RISK, so this must held-gate thesis/confluence-derived SELL/RISK before enabling. |
| **A10** | **Quality harness Flask app-context shim** | Offline `quality_test_ai_assistant_chat.py` tool probes hit “Working outside of request context” for `get_holdings_snapshot` / `get_trade_history` (and thus can’t exercise earnings→holdings compose or any holdings/trade question). Small fix: push a Flask `app.app_context()` (and whatever fund/session stubs those wrappers need) in the harness so the full matrix can run without a live request. Does not change production tool behavior. |

#### Still out of scope for this surface

| Item | Why |
|------|-----|
| Auto-orders from chat / tools | North star unchanged |
| Stuffing friend tips into Ideas via chat | Watchlist / Ideas separation stays |
| New collectors “for the assistant” | Assistant consumes existing artifacts; Phase H/I/J/K own feeds |

### 2.7 Attention inbox + personal context (Silvia review) — **backlog**

**Created 2026-11-12** from a review of Silvia (cfosilvia.com), a commercial "personal AI CFO"
(Pompliano / ProCap, ~20k users). Its research is much shallower than ours. What it does better
is **push**, **personal context**, and **checkable answers**. Every item below consumes artifacts
we already produce: no new collectors, no auto-trading. Parallel polish like the A-wishlist, so
it does not block I/J/K.

What Silvia offers and how we compare:

| Silvia feature | Our equivalent | Gap |
|---|---|---|
| **Radar**: a ranked feed of earnings, breaking news, big moves and account changes on *your* holdings, with an unread badge and per-alert on/off "Schedules" | Today (`today_briefing_service.py`) already returns stance flips, filing + dilution alerts, insider clusters, congress herd, confluence, theses attention and watchlist movers | Today is a **snapshot you have to visit**. It has no persisted items, no read/unread state, no badge, no per-user toggles and **no earnings block** (0 refs in the service) |
| "She remembers everything" | `ai_conversations` stores transcripts (A11) | No lasting **facts about the user** (goals, risk limits, "never suggest X") that carry across chats |
| Answers cite specific accounts / holdings / transactions | Handler tells the model to cite tool results (`ai_chat_handler.py`) | Citations are plain text, not links you can follow to the trade, ticker or article |
| Goals: target + date + linked accounts → % complete, projected finish, needed monthly contribution | Portfolio value history per fund | None |
| Download / email any Artifact (CSV, PDF) | Digest email infra (`outbound_digest_builder.py`) | No export from chat answers or research reports |
| Research: 2–5 min async report, history list, shareable link | Research workers, `search_web`, `search_research` | No "ask a deep question, come back later" mode in the chat |

| ID | Item | Notes | Size |
|----|------|-------|------|
| **S1** | **Attention inbox (Radar)**: persist alert items | New `user_alerts` table (`user_id`, `fund`, `kind`, `ticker`, `severity`, `source_ref`, `created_at`, `read_at`, `dismissed_at`, dedup key). Have the jobs that already feed Today write a row when they fire (filing/dilution, insider cluster, congress herd, confluence, stance flip, theses attention), filtered to holdings + watchlist. Today reads from the table, not just a recompute. Sidebar badge = unread count. Add to `CRITICAL_APP_TABLES` only if we decide alert history is irreplaceable (probably not). | M |
| **S2** | **Earnings + big-move alerts** | Pillar 4.4 is still the missing Today block. Daily job over holdings + watchlist using the A9 `get_earnings_calendar` logic → T-7 / T-1 alerts into S1. Add a price-move threshold alert (e.g. \|1d\| > 2σ of trailing 60d) from existing price data. | S |
| **S3** | **Per-user alert settings + push** | Settings page toggles per `kind` (on / off / email). Reuse the Mailgun outbound path for an "urgent only" email (dilution, earnings tomorrow, stance flip on a held name). Real-time push is out of scope; a batched daily email is enough. | S |
| **S4** | **Assistant memory (user facts)** | `assistant_memory` table per user: short facts the user asked the model to remember, plus confirmed ones it proposed. Injected into the system prompt and **viewable/editable/deletable in Settings** (no hidden memory). A tool `remember_fact` the model calls only on an explicit user ask. Consider seeding from active Insights theses. | M |
| **S5** | **Linked citations in chat** | Tool results carry stable refs (`trade:<id>`, `ticker:<sym>`, `article:<id>`, `thesis:<id>`). Model emits them as `[ref]` markers; the frontend renders links to `/ticker_details`, the trade log, research articles. Makes answers checkable, in line with "inspectable outputs". Extend the quality harness to check that cited refs exist. | M |
| **S6** | **Export from chat / reports** | "Download CSV" for tabular tool outputs and "Email me this" for an answer or report via the existing digest email path. | S |
| **S7** | **Goals** *(optional; low priority)* | Per-fund or per-contributor goal: target value + date → % complete, projected date at the trailing contribution + return pace, needed monthly amount. Mainly useful for Chimera contributors. | S/M |
| **S8** | **Async deep research from chat** *(optional)* | "Research this" button queues a multi-step job on the AI task queue; the result lands as a saved report with a permalink and shows up as an S1 alert when done. | M |

**Do not borrow:** whole-life net-worth tracking (real estate, vehicles, collectibles), Plaid bank
links and spending categories, phone/SMS chat, usage tiers. Wrong product: this is a portfolio
research tool, not a budgeting app.

**Zero-review rule applies (§2.8):** the inbox is a convenience, never a measurement. Read and
dismiss state must not feed any metric. Every S1 alert kind that implies a direction (insider
cluster, dilution, stance flip, congress herd, confluence, big move) gets an auto-scored
outcome via Z3, so we learn which alert kinds are worth having without anyone reading them. S4
stores only facts the user explicitly asked it to remember; there is no "confirm proposed
memories" queue.

**Suggested order:** after Z1–Z3. Then S1 → S2 → S3 (S2 is the cheapest visible win and closes
4.4), then S5 → S4. S6–S8 as appetite allows.

### 2.8 Zero-review operation — **backlog, do first**

**Created 2026-11-12.** Operating constraint from the (only) user: *"I don't have time to read
all the random insights and act on them, and that makes testing their usefulness difficult.
Make sure nothing depends on me reviewing it."*

Evidence that review-gated designs fail here: `idea_triage` has had **0 human decisions** since
June (H7). Ideas only enter the scored analysis universe through Accept, so **no Ideas output has
ever been measured**. The Insights review queue, K13 monthly approvals and the delisting
"judgment call" are the same pattern.

**Rule (also in Guardrails):** every feature must run, get measured and improve with **zero
human reads or clicks**. Human input (Accept, theses, watchlist adds, memory) is an *optional
extra signal*. It is never a gate, a prerequisite or a success metric. A new surface that makes
a claim ships **with its automatic scorer**, or it does not ship.

| ID | Item | Replaces | Size |
|----|------|----------|------|
| **Z1a** | ✅ **built 2026-11-12: Ideas scored directly (`alpha_idea` ledger).** Every Alpha Research / Opportunity Discovery article with BULLISH/BEARISH sentiment and ≤3 tickers becomes one `stance_history` row per ticker (`source='alpha_idea'`, `source_ref_id` = article id, event dedupe per article). Entry is the **next weekday after fetch** (avoids the §2.4c same-day trap). `metadata.idea` carries domain, `idea_score`, `low_signal`. Deliberately **not** in `evidence.article_ids`, so H1 domain numbers don't shift. Excluded from stance-flip detection (`EVENT_STANCE_SOURCES`). No LLM. Nightly job `alpha_idea_ledger` 23:00 ET (`idea_stance_service.py`, `scheduler/jobs_alpha_idea_ledger.py`). Backfill + scoring-backlog drain: `web_dashboard/scripts/backfill_alpha_idea_stances.py --execute --score-rounds 20`. Track record shows `alpha_idea` as its own source automatically. **First result (backfill 2026-11-12, 180d, 745 stances, 23 unpriceable):** ideas are 94% BULLISH and **lag the benchmark**: hit 50.9% / mean signed excess +0.11% at 7d (n=687), **44.4% / −2.37% at 30d** (n=586), **38.6% / −4.72% at 90d** (n=464). That is worse than `ticker_analysis` (43.5% / −0.49% at 30d). The few BEARISH ideas were right (54% at 30d, n=24). By domain at 30d: benzinga.com 37.4% / −4.44% (n=174), fool.com 45.7% / −0.92% (n=265). `idea_score` can't be judged: 97% of directional ideas score 8+. Caveats: one ~6-month regime, overlapping windows, effective n far below the row count, no CIs yet (§2.4b). Reading: so far the Ideas inbox surfaces names that underperform. Do **not** build Z1b auto-admit on this. ✅ **Per-domain / per-`idea_score`-band slice shipped** as the retro's "Ideas scorecard" section (`idea_scorecard_service.py`, `2ef74d79`). Acting on bad domains automatically is Z6 (after CIs). | Measuring ideas via human Accept | S |
| **Z1b** | *(optional, only if Z1a shows ideas carry edge)* **Ideas auto-admit (probation tier).** Each day the top-N ideas by `idea_score` (N≈3–5, capped for LLM queue load) enter the nightly analysis universe as `watched_tickers_v2` `tier='probation'` with an expiry (≈45d). They get stanced → `stance_history` (`source` tagged with the originating article / source) → `stance_outcomes` like any ticker. On expiry they drop out unless held or manually watched. Accept still works as a shortcut; it is no longer the only way in. Source-ROI for alpha/opportunity sources then falls out of the existing G1 join. | "Habit bar: genuine Accept/Dismiss" (H7, §2.2) | M |
| **Z2** | *(2026-11-12: the Action Queue never emits BUY, only SELL/RISK/WATCH on held names, so entries come from Z3's nightly `advise_pack` ledger; build after it has a few weeks of rows. The exit half — "would selling on SELL have helped" — can start from `action_queue_ai_review` SELL rows now.)* **Paper book (shadow portfolio).** One mechanical, rules-only portfolio that follows the Decide layer: enters on Advise / Action Queue BUY, exits on SELL/RISK or after N days, equal weight, with a cost haircut, no LLM. Daily NAV vs benchmark and vs the real funds. Answers *"would following the system have beaten what I actually did?"*, the usefulness question no hit-rate slice answers. Lives in the Research DB; never touches broker accounts (not auto-trading). One line in the weekly retro. | Human judging whether queue items were good | M |
| **Z3** | ✅ *(2026-11-12: Today `advise_pack` is now recorded nightly at 22:45 ET as `source=advise_pack` (`advise_stance_service.py`, `scheduler/jobs_advise_pack_ledger.py`; all-funds pack only, state dedupe, BUY→BULLISH, SELL→BEARISH, WATCH/RISK kept non-directional). First dry run: 2 SELL, 2 BUY, 8 WATCH; S1 alerts don't exist yet; chat is optional since it only fires when someone chats.)* **Score every directional claim.** Anything that implies a direction writes a `stance_history` row with its own `source`, so `stance_outcomes` scores it automatically: S1 alert kinds, chat-surfaced candidates (`source='chat'`, logged when `list_entry_candidates` / pulse returns them), Today `advise_pack`, Phase J playbook hits. Track record / source-ROI then rank *surfaces*, not just collectors. | Reading alerts/briefs to judge them | S/M |
| **Z4** | **Auto-apply YouTube promote/block (K13/K15) as a monthly job.** Same thresholds the script prints, plus hysteresis (two consecutive months), max 2 changes per run, and each change logged with before/after into `system_settings` history. Fully reversible; the retro email lists what changed. | "Run monthly; a human approves" | S |
| **Z5** | ⏸️ **Re-scoped 2026-11-12 after reviewing the set.** Only 51 of ~7,840 stances (0.65%) are dead-lettered, all `no_ticker_price`. They are mostly symbol problems (NTDTY = 29 rows, the Nintendo ADR is NTDOY; BRKB) and take-privates/acquisitions (WBA, KVUE, VMW, THS, GETY), not bankruptcies. The −100% rule below would score takeover targets as total losses, so it is not built. Cheap fix if wanted: symbol aliases in `candidate_price_symbols`. Revisit if the dead-letter share passes ~3%. Original idea: **Default delisting rule.** Score a dead-lettered ticker as −100% if the last 10 trading days before disappearance show no >20% jump (delisting/bankruptcy), else as the last price (acquisition). Report hit rate under both the rule and "dropped" so the bias is visible. No human review of the dead-letter set. | "Needs a judgment call" (§2.4b) | S |
| **Z6** | **Automatic source demotion.** Once CIs and the pre-registered primary metric (§2.4b) land: a source whose primary metric is below baseline with the CI excluding zero for two consecutive monthly runs gets evidence weight 0 in meta bundles automatically (collector keeps running, so it can recover). Deleting a collector stays a code change. | Human reading source-ROI tables | M |
| **Z7** | **Retro email is the only touchpoint, and it is optional.** The weekly retro (already sent) gains: paper book vs benchmark vs real funds (Z2), top/bottom surfaces by edge (Z3), and what Z1/Z4/Z6 changed automatically. Nothing waits on it being read. | — | S |

**Also re-scoped by this rule:**

- **Insights theses (§2.6):** optional input. The `theses_attention` "due for review" list is
  informational. Thesis advice is already scored via the R3 ledger, which is the real measure.
  No new work should depend on humans writing or reviewing theses.
- **Phase J:** seed event windows automatically from existing articles (theme clustering +
  dates). Do not hand-seed.
- **Measurement follow-ups (§2.4b) "triggers":** fire automatically when the condition holds
  (e.g. sample size reached); results land in the retro. Nobody needs to remember to run them.

**Order:** Z1 + Z3 first (they make everything else measurable), then Z2, Z5, Z4, Z7; Z6
after the §2.4b CIs.

---

## Pillar 3 — Smarter loops (only after Pillars 1–2)

1. **Run the six "cheap learns"** from
   [`meta_analysis_roadmap.md` → Exploratory section](meta_analysis_roadmap.md#exploratory--llm-driven-research-selection):
   article supply audit, domain health, theme-coverage stress test, contradiction supply,
   hypothesis-evaluable check, discovery-target check. SQL/log-only, ~30 min each. They gate
   everything below.
2. **Shape C — Contradiction Drill-Down** (likely winner per the roadmap's own decision rule):
   when ticker meta produces `contradictions ≥ 2` or `confidence < 0.5`, enqueue a targeted
   second research pass for that ticker; output a drill-down memo artifact + refreshed stance.
   This *is* the "feed data back into itself" idea — scoped, inspectable, consuming a signal
   the system already produces. Use the AI task queue, not a new legacy-lock job.
3. **Weekly retro newsletter** (infra exists in `jobs_outbound_newsletter.py`): stance flips of
   the week, hit rates from `stance_outcomes`, best/worst calls. The system reviewing itself
   instead of producing more forward chatter. (This also satisfies meta roadmap Phase 2c's
   "digests consume `regime_canonical`" when implemented.)
4. **Shape A — Smart Prioritizer** (optional, after C): use meta outputs + staleness to rank
   the nightly research queue instead of round-robin.
5. **Event / news catalyst backtesting** (Phase J, after I1): labeled world-event windows +
   article evidence → abnormal returns → repeatable `event_class` playbooks → Ideas/Today when
   live news rhymes. See [Phase J](#phase-j--event--news-catalyst-backtesting).
6. **YouTube captions → articles** (Phase K, after H; prefer after I1): allowlisted channels /
   earnings uploads → caption text landed as `research_articles` so summarize/meta/J2 reuse
   the same path. See [Phase K](#phase-k--youtube-captions--research-articles).

## Pillar 4 — New things to track (micro-cap-focused)

Ordered by value-per-effort:

| # | Tracker | Why / How | Effort |
|---|---------|-----------|--------|
| 4.1 | **Dilution watch** | #1 micro-cap killer. Monitor EDGAR full-text for S-3 / 424B5 / ATM offerings / reverse splits on holdings + watchlist. SEC plumbing exists (`web_dashboard/scheduler/sec_form4_poc.py`). Surface on Today screen + dossier. | M |
| 4.2 | **Insider cluster-buy detection** — **shipped 2026-06-11** | 130k insider rows already collected. "3+ distinct insiders buying within 30 days" is one SQL view + a Today-screen block. No new collection. | S |
| 4.3 | **Liquidity / exit-risk panel** — **shipped 2026-06-11 (panel; holdings column open)** | Position size ÷ avg dollar volume = "days to exit" per holding. Pure math on existing data; more honest micro-cap risk than beta. Holdings-table column + portfolio panel. | S |
| 4.4 | **Earnings calendar** | Genuinely absent. Earnings dates for holdings/watchlist (yfinance), countdown badges on Today + dossier; optional pre-earnings AI note later. *(2026-11-12: on-demand lookup exists as chat tool `get_earnings_calendar` (A9), but Today still has no earnings block — folded into §2.7 **S2**.)* | M |
| 4.5 | **Short interest** | FINRA bi-monthly; days-to-cover on dossier. | M |
| 4.6 | **13F ownership deltas** | Quarterly EDGAR; institutional accumulation/distribution on dossier. | M/L |

---

## Pillar 5 — Congress trade intelligence (aggregation + external validation)

**Added 2026-06-15** after reviewing GovGreed (govgreed.com), a proprietary platform that scores
congressional trading ("Greediness" scores, "Triple Signals", leaderboards) off the same public
STOCK Act / committee / FEC data we already collect. The takeaways below are deliberately scoped to
fit this repo's guardrails — **not** to adopt their paid API as a runtime dependency.

### What we already have (do not rebuild)

A future agent should treat the congress pipeline as **mature** and additive-only:

| Capability | Where |
|------------|-------|
| Trade ingestion (FMP every 12 min + Capitol Trades scraper) | `web_dashboard/scheduler/jobs_congress.py` |
| Politician identity + party/state/chamber | `web_dashboard/utils/politician_mapping.py`, `politicians` table |
| Committee → sector mapping ("complicated sector stuff") | `data/committee_map.py` → `committees.target_sectors` (filled by `scripts/fill_committee_target_sectors.py`) |
| Committee jurisdiction cheat-sheet for the LLM | `data/committee_jurisdictions.py` (`COMMITTEE_CONTEXT`) |
| Per-trade + per-session AI conflict scoring | `congress_trades_analysis`, `congress_trade_sessions` (Postgres): `conflict_score`, `confidence_score`, `risk_pattern`, `reasoning` |
| Trade-level realized return tracking | `congress_trade_returns` (`pct_change` vs entry adj close) |
| Reconstructed positions | `web_dashboard/scheduler/jobs_congress_positions.py` |
| Per-ticker congress context into synthesis | `meta_analysis_service.py::_fetch_congress_snippets` (feeds `ticker_meta_analysis` bundle) |

**The honest gap vs GovGreed:** we have committee-overlap + trade + AI scoring, but we lack
(a) **cross-politician aggregation** (leaderboards, herd detection, late-filer flags), (b) **FEC
campaign-contribution** data (the third leg of their "Triple Signal"), and (c) congress as a
**forward signal** on the Today screen the way insider clusters (§4.2) already are.

### 5.1 Congress aggregation trackers (aggregation only — fits the "no new collection" guardrail)

Pure SQL/aggregation over tables we already populate, mirroring the **shipped** insider-cluster
pattern (`insider_clusters_service.py` → `GET /api/insiders/cluster-buys` → Today-screen block).
No new collection job, no new LLM call site.

| # | Tracker | Definition (existing columns) | Effort |
|---|---------|-------------------------------|--------|
| 5.1a | **Congress herd buys** | N+ distinct `politician_id` with `type='Purchase'` on one `ticker` within a lookback window (`congress_trades`); rank held/watchlist tickers first | S |
| 5.1b | **Politician "greediness" leaderboard** | Aggregate `congress_trades_analysis.conflict_score` (volume-weighted by `amount` band) per politician; join `congress_trade_returns.pct_change` for a "do their conflicted trades actually win?" column | S |
| 5.1c | **Late-filer flag** | `disclosure_date − transaction_date` > 45 days (STOCK Act window); surface as a data-quality / signal-quality badge on the congress page and dossier | S |

Surface 5.1a on the **Today** briefing next to `insider_cluster_buys` (feature-flagged,
INSUFFICIENT_DATA-safe). 5.1b/5.1c extend the existing congress page/dossier. Record any directional
"follow the herd" reading as a **scoreable stance** in `stance_history` (`source='congress_herd'`)
so Pillar 1's outcome scoring grades it automatically — this is the disciplined version of their
leaderboard, with a built-in honesty check.

### 5.2 GovGreed external-validation audit (read-only benchmark — *not* a runtime dependency)

Per the agreed approach: use GovGreed's **free tier** (20 calls/day, `X-API-Key`) only to
**spot-check our own conclusions**, exactly like the read-only "cheap-learn" audits above. One
manual script, no scheduler job, no production code path.

- `web_dashboard/scripts/validate_against_govgreed.py` (manual; mirrors
  `run_cheap_learn_audits.py` shape): pull a small sample of their top signals / a few
  `/v1/companies/{ticker}` + `/v1/politicians` rows, join to our `congress_trades_analysis` on
  (politician, ticker), and report rank correlation / disagreements between our `conflict_score`
  and their score. Write findings into this doc under a "GovGreed validation results" heading
  (like the cheap-learn results table).
- **Purpose:** calibrate/trust our self-hosted scores; find systematic blind spots (e.g. a
  committee→sector edge in `committee_map.py` we're missing). **Anti-goal:** importing their scores
  into any user-facing surface or making any job depend on their API.
- Respect their free-tier limits and ToS; key via env (`GOVGREED_API_KEY`), absent → script no-ops
  with a clear message. OpenAPI spec: `https://www.govgreed.com/api/v1/openapi.json`.

### 5.3 FEC contributions → "Triple Signal" (the one genuinely new collection — deferred)

Adding FEC campaign-contribution data would let us replicate their "Triple Signal" (committee
jurisdiction overlap + trade + donor-industry match) using our **existing** `committee_map.py`
sector mapping for the donor-industry → sector leg. But this is a **new collection source**, which
the guardrails gate behind the Learn layer proving existing collectors earn their keep. Capture it
here; **do not build it** until 5.1 ships and the track-record screen shows congress signals have
edge. When unblocked: official free FEC API (`api.data.gov` key), new `campaign_contributions`
table + job following the `jobs_congress.py` pattern, additive and INSUFFICIENT_DATA-safe.

### Similar projects / sources worth investigating

Captured as a research backlog — any project mining the same public data is a useful reference for
our own scoring, enrichment, and blind spots. **Investigate, don't depend.**

| Source | Type | Why look |
|--------|------|----------|
| **GovGreed** (govgreed.com) | Commercial + free API | The trigger for Pillar 5; 7-layer ML scoring, "Triple Signals", Bill Pass Index. Benchmark via §5.2. |
| **QuiverQuant / Capitol Trades / Unusual Whales** | Commercial | Competing congress/insider dashboards; compare what signals they surface vs ours. |
| **burd5/congress_stock_trading** (GitHub) | OSS pipeline | Senate + House PDF scraping → Postgres → DBT; reference for scraper robustness. |
| **kadoa-org/congress-trading-monitor** (GitHub) | OSS dataset + dashboard | Open dataset of every congressional trade; cross-check our ingestion completeness. |
| **johnisanerd/Apify-Congressional-Trading-Data-Scraper** | OSS / Apify actor | Clean JSON of House + Senate PTRs; potential backfill/redundancy for our FMP+scraper. |
| **Congress.gov API** (api.data.gov) | Official free | Bills, committees, members, **roll-call votes** — the path to bill/vote correlation (Tier 3). |
| **ProPublica Congress API** | Official-ish free | Members, votes, bills, committees; alternate to Congress.gov. |
| **FEC API + bulk data** (api.data.gov) | Official free | Campaign contributions — the §5.3 "Triple Signal" donor leg. |
| **OpenSecrets** | Bulk data / tools | Donations + lobbying aggregation; reference for donor→industry mapping. |

When a new comparable platform shows up (the prompt for this pillar), add a row here and decide
whether it warrants a §5.2-style read-only benchmark before anything else.

### Pillar 5 checklist

- [x] **5.1a** congress herd-buy service + `GET /api/congress/herd-buys` + Today-screen block (mirror `insider_clusters_service`) — shipped 2026-06-20
- [ ] **5.1b** politician greediness leaderboard (conflict × volume, with realized-return column) on the congress page — after H5
- [ ] **5.1c** late-filer flag (disclosure − transaction > 45d) on congress page + dossier — after H5
- [x] **5.1** record congress herd reading as `stance_history` source for outcome scoring — **Phase H5** (shipped 2026-07-20)
- [ ] **5.2** `validate_against_govgreed.py` read-only audit + results table in this doc
- [ ] **5.3** FEC "Triple Signal" — **deferred** until Learn layer clears the new-collection guardrail (and after H1 + H5)

---

## Cheap-learn results

Run date: **2026-06-10** (script: `web_dashboard/scripts/run_cheap_learn_audits.py`; raw JSON:
`docs/cheap_learn_audit_results.json`).

| Audit | Finding | Implication |
|-------|---------|-------------|
| 1. Article supply | 2,545 articles / 30d; dominant type `Ticker News` (2,022); `ETF Analysis` 269 from 1 source; 9 ETF rows with null `sector` | Sector meta quality OK but ETF sector invariant needs occasional cleanup |
| 2. Domain health | Table `research_domain_health` **not present** in Research DB | Shape B theme research should wait until domain-health tracking ships |
| 3. Theme coverage | rate_cuts 123/39 domains; ai_capex 698/64; lithium **22/13**; geopolitics 415/60; retail_consumer **26/14** | Lithium and retail_consumer below ~20-article / ~5-domain bar — **Shape B premature** for those themes |
| 4. Contradiction supply | **24** `ticker_meta_analysis` rows in 14d with `contradictions ≥ 2` AND `confidence < 0.5` (~1.7/day) | Below ~10/day steady-state — **defer dedicated Shape C job** until ledger + scoring mature; revisit after 30d |
| 5. Hypothesis evaluable | `^RUT` has **318** rows in Supabase `benchmark_data` | 7/30/90d stance scoring is feasible |
| 6. Discovery target | Supabase `etf_holdings_log` dropped (holdings in Research `etf_holdings_log`) | Run cross-check against `watched_tickers_v2` via Research DB when sizing Shape E |

**Decision:** Ship Pillar 1 (stance ledger + outcomes + flips) first. Start Shape A (Smart Prioritizer) only after track-record has signal. Defer Shape B/C until audits #2 and #4 improve.

## Source-ROI results (Phase H1)

Run date: **2026-07-15** (script: `web_dashboard/scripts/run_source_roi_report.py`; raw JSON:
[`docs/source_roi_report_results.json`](source_roi_report_results.json)). Domain credit uses
fractional **1/N** when a stance cites multiple article domains.

### By source (7d / 30d)

| Source | 7d scored | 7d hit rate | 7d mean excess | 30d scored | 30d hit rate | 30d mean excess |
|--------|-----------|-------------|----------------|------------|--------------|-----------------|
| `ticker_meta_analysis` | 862 | 44.1% | −0.58 | 156 | 51.3% | −1.45 |
| `ticker_analysis` | 446 | 47.8% | −0.28 | 85 | 52.9% | −1.84 |
| `action_queue_ai_review` | 25 | 68.0% | −4.24 | — | — | — |
| `confluence` | 3 | 33.3% | −3.51 | — | — | — |

90d outcomes: **0 rows** yet (ledger still maturing).

### Evidence coverage (on the 7d join)

| Source | % with `evidence` | % with article_ids |
|--------|-------------------|--------------------|
| `ticker_meta_analysis` | 87.3% | 78.0% |
| `ticker_analysis` | 81.4% | 71.6% |
| `action_queue_ai_review` / `confluence` | 0% (by design) | 0% |

Older 30d `ticker_analysis` rows predate G1 (0% article_ids on that horizon slice) — domain ROI
is only trustworthy on post-provenance ledger rows.

### Top domains by 7d scored weight (fractional)

| Domain | Scored (weight) | Hit rate | Mean excess |
|--------|-----------------|----------|-------------|
| finance.yahoo.com | 299.7 | 42.8% | −1.33 |
| theglobeandmail.com | 147.5 | 43.7% | −0.71 |
| aol.com | 56.6 | 39.4% | −1.15 |
| seekingalpha.com | 49.2 | 51.3% | −0.11 |
| ETF AI Analysis | 44.1 | 43.2% | −1.41 |
| ca.finance.yahoo.com | 40.1 | 56.5% | +0.35 |
| morningstar.com | 7.6 (low-n) | 71.3% | +2.48 |

### Decision notes (2026-07-15)

1. **Directional hit rates hover ~44–53%** on meta/analysis — barely better than a coin flip at
   7d; 30d slightly better on rate but **mean excess vs ^RUT is still negative**. Do not unlock
   new collectors (G6 / §4.5 / §4.6 / §5.3) on the strength of current ROI.
2. **Queue ALIGNED vs TENSION** on 7d: ALIGNED 100% (tiny n) vs TENSION 60% — calibration signal
   exists but sample is small; keep logging before retiring the review pass.
3. **Yahoo Finance dominates** article evidence weight; Canadian/Yahoo hosts and SA are the only
   domains with meaningful 7d mass. Domain down-weighting is premature until 30d evidence coverage
   catches up (post-G1). Next Learn step stays **H2** (feed clusters / dilution / prior stance into
   the meta bundle) rather than new feeds.

### Phase A checklist

- [x] 1.1 `stance_history` table + INSERT hooks (meta, ticker_analysis, action_queue review)
- [x] 1.2 `stance_outcomes` nightly scoring job (7/30/90d vs ^RUT)
- [x] 1.3 `GET /api/dashboard/stance-flips`
- [x] B0 cheap-learn audits (this section)
- [x] **Verified live in prod 2026-06-11** — see post-ship verification below

## Sequencing

```mermaid
flowchart TD
    A1["A1 · stance_history ledger writes"] --> A2["A2 · outcome scoring job"]
    A1 --> A3["A3 · stance-flip API"]
    B0["B0 · run the six cheap-learn audits"] --> E1["E · Shape C contradiction drill-down"]
    A3 --> B1["B1 · Today screen (+ card migration)"]
    B1 --> B2["B2 · Ideas inbox"]
    A2 --> C1["C · Track-record screen"]
    B1 --> D1["D · dossier evidence timeline"]
    C1 --> E1
    G1["G1 · provenance"] --> H1["H1 · Source-ROI report ✓"]
    A2 --> H1
    H1 --> H2["H2 · Meta-bundle injection ✓"]
    H1 -.->|"gates (ROI weak)"| F56["§4.5 / §4.6 / G6 / §5.3"]
    H3["H3 · account-based retro recipient ✓"]
    H2 --> H4["H4 · Trend memory ✓"]
    H5["H5 · congress herd → ledger ✓"]
    H6["H6 · executive conflict scoring ✓"]
    H7["H7 · Ideas usage check ✓"]
    H5 -.->|"after H closes"| I1["I1 · story dedup + corroboration"]
    H5 -.->|"after H closes"| I2["I2 · FRED stress → regime_json"]
```

| Phase | Scope | Size |
|-------|-------|------|
| **A** (now — time-sensitive) | 1.1 ledger + 1.2 scoring + 1.3 flips; B0 cheap learns | days — **shipped 2026-06-10** |
| **B** | 2.1 Today screen, then 2.2 Ideas inbox | ~1–2 wk — **shipped 2026-06-10 (V1)** |
| **C** | 2.4 Track record (after ledger matures) | days — **shipped 2026-06-10 (V1; 30d mature ~2026-07-10)** |
| **D** | 2.3 dossier timeline; 2.5 polish; 4.4 earnings | ~1–2 wk — **partial 2026-06-10** |
| **E** | Pillar 3 Shape C + weekly retro | ~1 wk — **Shape C gated; retro code + account recipient shipped** |
| **F** | 4.1 dilution watch; 4.5/4.6 as appetite allows | ongoing — **4.1/G3 shipped; 4.5/4.6 gated by H1** |
| **G** | Stance provenance; dilution watch; EDGAR filing watch; confluence scorer; retro Mailgun; Yahoo SEDI insiders — see [`PHASE_G_PLAN.md`](PHASE_G_PLAN.md) | ~2 wk — **G1–G5 + G7 shipped; G6 optional** |
| **H** (closed 2026-07-27) | Source-ROI; meta-bundle; trend memory; congress herd; executive scoring; retro; Ideas usage | **H1–H7 shipped** — Ideas quality P1–P4 followed same day; human triage still the habit bar |
| **I** (backlog / next) | Collection quality + macro — **I1 story dedup ✅**; FRED/stress, Form 4, SEC/Fed feeds | **I1 shipped 2026-07-29**; I2–I5 open |
| **J** (backlog) | Event/news catalyst backtesting — labeled world events + article themes → abnormal returns → repeatable playbooks | after I (needs clean news + I2 stress optional) — **not started** |
| **K** (backlog) | YouTube captions → `research_articles` — earnings/IR + curated channels; reuse summarize/meta | **K1-K5 + K7 + K8 shipped** (allowlist poll and holdings sweep both scheduled and enabled); K5 (2026-09-29, re-checked 2026-11-02): allowlist +4.4pp, sweep ~neutral → curated: K12 blocklist + K13 promote/block lists shipped 2026-11-03, re-check ~2026-12-01; K6/K9–K11/K14 open |
| **Z** (next — before S) | §2.8 Zero-review operation: Z1 Ideas auto-admit + Z3 score every directional claim → Z2 paper book → Z5 delisting rule, Z4 auto-apply YouTube lists, Z7 retro → Z6 auto source demotion (after CIs) | **not started** (added 2026-11-12) |
| **S** (backlog, after Z1–Z3) | §2.7 Attention inbox + personal context (Silvia borrows): S1 alert table → S2 earnings/move alerts → S3 settings + email push; then S5 linked citations, S4 assistant memory | **not started** (added 2026-11-12) |
| **L** (active, added 2026-11-12) | Winners-first precursor study: peer-relative winners/losers → hindsight theses → precursor lift vs controls → frozen rules scored forward. See [Phase L](#phase-l--winners-first-precursor-study) | **L1, L3, L3b done; L4 running; L2 deferred** |

### Phase H — Close the Learn ↔ Synthesize loop (**closed 2026-07-27**)

**Created 2026-07-15** from the [2026-07-15 design review](#key-findings-from-the-2026-07-15-design-review).
H1 source-ROI is shipped; still do **not** start §4.5 / §4.6 / §5.3 / G6 while ROI/baselines
show no clear collector edge (M5). Pattern donor for bundle work: Insights R1
(`### Human ticker thesis threads` + feature flags).

#### H checklist (recommended order)

- [x] **H1 · Source-ROI report** (P0) — hit rate + excess return sliced by `stance_history.source`
  and by evidence article domain (G1 `metadata` / evidence manifest). Extended
  `build_track_record_summary` + `/track-record` +
  `web_dashboard/scripts/run_source_roi_report.py` →
  [`docs/source_roi_report_results.json`](source_roi_report_results.json). Shipped 2026-07-15;
  see [Source-ROI results](#source-roi-results-phase-h1) below.
- [x] **H2 · Meta-bundle injection** — feature-flagged artifact families into
  `build_artifact_bundle_with_evidence` (mirror R1) behind `META_ANALYSIS_PHASE_H2`
  (default on). Families: `insider_cluster`, `dilution`, `filing`, `confluence`,
  `prior_stance`. Prompt rule #9. Shipped 2026-07-15.
- [x] **H3 · Weekly retro recipient** — account-based resolution via
  `RETRO_DIGEST_RECIPIENT_ACCOUNTS`; production deploy defaults to dashboard account
  `Lance Colton`, resolving its current `user_profiles.email` at send time. Ambiguous
  account matches are skipped. Direct `RETRO_DIGEST_RECIPIENTS` remains supported.
  Shipped 2026-07-16.
- [x] **H4 · Trend memory** — prior regime history into market brief (last 10 sessions) and
  rotation-rank history into sector meta (last 4 runs), behind `META_ANALYSIS_TREND_MEMORY`
  (default on). Prompt rules updated; kill with `=false`. Shipped 2026-07-16.
- [x] **H5 · Congress herd → `stance_history`** — nightly `congress_herd` job calls
  `record_congress_herd_stances` → `record_stance_safe(..., source='congress_herd',
  stance='BULLISH')` (mirror confluence). Today/API remain read-only. Shipped 2026-07-20;
  5.1b/5.1c remain follow-ons.
- [x] **H6 · Executive conflict scoring (v1)** — `chamber='Executive'` sessions use
  `EXECUTIVE_SESSION_PROMPT_TEMPLATE` (policy/contract levers) instead of committee
  rubric; collector stays on. See [`executive_trade_scoring_plan.md`](executive_trade_scoring_plan.md).
  Shipped 2026-07-21.
- [x] **H7 · Ideas usage check** — re-checked Research DB `idea_triage` on **2026-07-27**:
  **0 human** Accept/Dismiss/Snooze (product signal, not plumbing). Inbox pool was large
  (~695 Alpha/Opportunity articles) and topped by boilerplate. **Follow-on (same day):**
  Ideas quality P1–P4 shipped — see [§2.2](#22-ideas-inbox--which-new-ideas-merit-attention)
  and [`.cursor/plans/ideas_inbox_quality.plan.md`](../.cursor/plans/ideas_inbox_quality.plan.md).
  Do **not** train a relevance scorer on triage labels; exclude `decided_by='auto_cleanup'`
  from any usage metric. ~~Success bar remains ≥1 genuine human Accept/Dismiss.~~
  **Superseded 2026-11-12 by §2.8 Z1:** Ideas are measured by auto-admitting top ideas into
  the scored universe, not by clicks.

#### Still gated (do not start in Phase H)

| Item | Why gated |
|------|-----------|
| **G6** FINRA daily short volume | Optional; new feed |
| **§4.5** Short interest / days-to-cover | New collection; after source-ROI |
| **§4.6** 13F ownership deltas | New collection; after source-ROI |
| **§5.3** FEC Triple Signal | Explicitly deferred until congress Learn edge proven |
| **Shape A/B** LLM research selection | After ROI + (for B) domain-health / theme coverage |

### Phase I — Collection quality & macro context (WorldMonitor borrows)

**Created 2026-07-20** from [`docs/research/WORLDMONITOR.md`](research/WORLDMONITOR.md).
**Do not start until Phase H closes** (H5–H7). These are clean-room ideas only —
**never** fork WorldMonitor AGPL handlers into this repo; reimplement algorithms / call
the MIT `worldmonitor-sdk` if needed. Do **not** stand up a second meta-analysis stack or
use their BTC Market Radar as a micro-cap BUY/CASH gate.

| ID | Item | Why | Gate |
|----|------|-----|------|
| **I1** | Story dedup + `corroboration_count` | Exact URL/text-hash dedup lets SearXNG+RSS double-count the same catalyst; port hashed dual-view cosine technique into Python; feed count into `calculate_relevance_score` | ✅ **Shipped 2026-07-29** |
| **I2** | FRED stress (+ optional equity F&G) → `regime_json` | Narrative regime has no quantitative curve/stress backing; `pandas-datareader` already unused in requirements | New macro inputs; after H |
| **I3** | Finish `sec_form4_poc.py` → raw Form 4 codes, then P/S conviction filter | Quiver scrape already collapsed codes; filter needs EDGAR XML | After H |
| **I4** | Add SEC + Fed press-release feeds; 3 new SearXNG queries | Confirmed live: 6 feeds in `rss_feeds` (not 4); `finance.yahoo.com`/`seekingalpha.com` already top source-ROI domains via SearXNG, no feed needed; SEC/Fed press releases confirmed absent from every path (RSS, domain-health, source-ROI) | Ops/verify anytime; cheap |
| **I5** | Optional `worldmonitor-sdk` / MCP for macro only | MIT SDK; cache hard; Pro quota tight | Lowest priority; prefer I1–I2 in-house |

#### I checklist

- [x] **I1 · Story dedup + corroboration** — clean-room `web_dashboard/story_identity.py`
  (dual-view hashed vectors + containment); wired into `market_research_job` +
  `rss_feed_ingest_job` (skip extract/summarize on match); `corroboration_count` /
  `corroboration_sources` on `research_articles`; relevance boost via
  `calculate_relevance_score`. Flag: `STORY_DEDUP_ENABLED` (default on). Migration:
  `database/migrations/2026-07_add_story_corroboration.sql` —
  `python web_dashboard/scripts/apply_story_corroboration_migration.py --apply`.
  Shipped 2026-07-29.
  **Follow-on (later):** widen candidates beyond Market News and attach newsletters /
  YouTube once K2 lands — see [§2.2 cross-source idea clusters](#22-ideas-inbox--which-new-ideas-merit-attention).
- [ ] **I2 · FRED stress → `market_daily_brief.regime_json`** — spike with
  `pandas-datareader` (no new dep); optional equity Fear & Greed blend later.
- [ ] **I3 · Raw Form 4 ingestion + P/S filter** — finish `sec_form4_poc.py`, then
  conviction filter on open-market P/S only.
- [ ] **I4 · RSS feed additions** — add SEC (`sec.gov/news/pressreleases.rss`) and Fed
  (`federalreserve.gov/feeds/press_all.xml`) direct feeds; add 3 SearXNG/Google-News queries
  (financial regulation/enforcement, IPO news, economic data — CPI/GDP/jobs) to the
  `market_research_job` rotation. Skip Yahoo Finance/Seeking Alpha as dedicated feeds — already
  arriving via SearXNG and top-scored in source-ROI; a dedicated feed would just raise the
  near-dup rate I1 is meant to fix.
- [ ] **I5 · Optional WorldMonitor SDK/MCP** — macro/news context only; last resort after I1–I2.

### Phase J — Event / news catalyst backtesting

**Created 2026-07-22.** Goal: find securities that **move hard and repeatedly** around
recognizable news / world-event classes — defense & weapons primes when conflict escalates,
pandemic beneficiaries during COVID waves, energy names on supply shocks, etc. — so a human
can get a short, evidence-backed watchlist when a similar event starts forming.

**Full integration map:** [`docs/PHASE_JK_PLAN.md`](PHASE_JK_PLAN.md) (schema sketch, job list,
which pipelines auto-consume vs need explicit wiring — Ideas is Alpha/Opportunity-only today).

This is a **Learn-layer** capability (historical pattern mining → inspectable playbooks), not
autonomous trading and not “add another news feed.” Prefer existing `research_articles`,
price history, sector/theme tags, and (once shipped) Phase I story clusters + FRED stress.

**Do not start until Phase I has landed I1** (story dedup — otherwise event windows double-count
the same catalyst) and Phase H is closed. I2 (FRED stress) is optional but useful as a
non-narrative event marker.

#### Why this belongs here

| Existing piece | Gap Phase J fills |
|----------------|-------------------|
| Nightly article ingest + theme tags | Articles are scored for *today’s* ticker meta; we never ask “which names historically exploded around *this class* of event?” |
| `stance_outcomes` / source-ROI | Grades *our* stances, not exogenous macro shocks |
| Sector / market regime | Regime is present-tense; no replay of named historical episodes (COVID, Ukraine invasion, rate-hike cycle, …) |
| Ideas / Today | Need a path from “event rhymes with past episode” → ranked tickers with abnormal-return evidence |

#### Mental model

```mermaid
flowchart LR
    E["Event corpus<br/>labeled windows + article clusters"]
    U["Universe<br/>holdings · watchlist · theme peers"]
    R["Return engine<br/>abnormal ret / vol vs baseline"]
    P["Playbooks<br/>event_class → ticker stats"]
    S["Surface<br/>Ideas / Today when live news matches"]
    E --> R
    U --> R
    R --> P
    P --> S
```

#### Design constraints

- **Human-in-the-loop only** — playbooks suggest watchlists / Ideas candidates; never auto-orders.
- **No new collectors to start** — seed events automatically from existing articles (§2.8, no hand-seeding); optional public
  event calendars later only if J1–J3 prove signal.
- **Repeatability > one-off pumps** — a name that spiked once in 2020 is anecdote; a name (or
  thin peer set) that responded the same way across ≥2 analogous windows is a candidate.
- **Micro-cap honest** — liquidity / days-to-exit (§4.3) must appear on any surfaced name;
  “predictable” that you can’t exit is worthless.
- **Inspectable** — every playbook row links event window dates, article IDs / story clusters,
  and the return series used.

#### J checklist (recommended order)

- [ ] **J1 · Event corpus v0** — curated table of named historical episodes with
  `event_class`, `start_date`, `end_date` (or peak window), optional `geo` / `severity`, and
  notes. Seed ~8–15 hand-labeled windows first (COVID waves, major conflict escalations,
  energy shocks, rate-panic weeks, etc.). Schema in Research DB; admin/script seed only —
  no LLM required for v0.
- [ ] **J2 · Article → event linking** — attach `research_articles` (and Phase I story clusters
  when available) to event windows by date overlap + theme/keyword/`event_class` tags.
  Output: evidence pack per event (article IDs, tickers mentioned, domains).
- [ ] **J3 · Abnormal-return backtest engine** — for each event × candidate ticker (holdings,
  watchlist, theme peers from articles/ETF holdings): compute excess return and vol vs a
  market/sector baseline over configurable windows (e.g. T−5…T+20 trading days). Persist
  results (`event_backtest_results` or similar). Pure math / yfinance — no LLM.
- [ ] **J4 · Playbook rollup** — aggregate across events in the same `event_class`: hit rate of
  direction, median excess return, consistency score, sample size. Emit
  `event_class → ranked tickers` playbooks with min-N gates so one-off spikes don’t rank.
- [ ] **J5 · Live rhyme surfacing** — when current news / regime / (optional) FRED stress
  matches an `event_class` (rules or light classifier), push top playbook names into Ideas
  or a Today “event rhymes” block with the historical evidence link. Feature-flagged;
  queue-managed if any LLM classification is used.
- [ ] **J6 · Optional enrichment** — only after J4 shows useful consistency: expand event
  corpus via LLM-assisted labeling of article clusters; optional external event calendars;
  sector-level playbooks (not just tickers). Still no AGPL WorldMonitor fork — macro context
  via I2 / I5 only.

#### Still gated / out of scope for J

| Item | Why |
|------|-----|
| Auto-trading off playbooks | North star remains human approval |
| Standing up a second “world events” collector farm | Use existing news + curated windows first |
| Treating BTC Market Radar / WorldMonitor conflict maps as buy gates | Wrong universe; license risk |
| Replacing source-ROI / stance Learn | Complementary — exogenous shocks vs our own calls |

### Phase K — YouTube captions → research articles

**Created 2026-07-22.** Goal: treat long-form video (earnings calls, investor days, curated
finance / macro channels) as first-class text evidence by pulling **captions/subtitles** and
normalizing them into rows the existing article pipeline already understands
(`research_articles` → extract tickers / summarize / meta fusion / Phase J event linking).

**Full integration map:** [`docs/PHASE_JK_PLAN.md`](PHASE_JK_PLAN.md) (caption stack, summarize
requirement for meta snippets, Ideas allowlist gotcha, source-ROI `source` grain, length/cost).

Absorbs the deferred **“Earnings-call transcript summarization”** item from
[`PHASE_G_PLAN.md`](PHASE_G_PLAN.md) (gated there on source-ROI; H1 has since shipped).

**Do not start until Phase H closes.** Prefer **after I1** (story dedup) so the same talk
mirrored on YouTube + a news write-up does not double-count. This *is* a new collector —
keep the allowlist tiny until source-ROI on `article_type = 'YouTube Transcript'` (or similar)
looks useful.

#### Why this belongs here

| Existing piece | Gap Phase K fills |
|----------------|-------------------|
| SearXNG / RSS / email / scrape | Text web only; misses primary-source spoken content (CEO Q&A, channel deep-dives) |
| Social posts (Reddit / StockTwits) | Short-form chatter, not hour-long structured narrative |
| §4.4 earnings calendar | Dates only — no transcript body to reason over |
| Phase G deferred earnings transcripts | Same need; never scheduled as a phase |

#### Mental model

```mermaid
flowchart LR
    C["Curated sources<br/>channel IDs · video URL allowlist"]
    Y["Caption fetch<br/>official / auto subs"]
    N["Normalize<br/>title · url · published_at · body text"]
    A["research_articles<br/>article_type = YouTube Transcript"]
    P["Existing pipeline<br/>summarize · tickers · meta · J2"]
    C --> Y --> N --> A --> P
```

#### Design constraints

- **Captions, not audio ASR first** — prefer available caption tracks (manual then auto).
  Local ASR only as fallback when no captions exist and the video is on the allowlist.
- **Article-shaped, not a parallel store** — unique `url` = canonical watch URL (with stable
  video id); body = cleaned caption text (drop `[Music]`, collapse duplicates); metadata
  carries `video_id`, `channel_id`, `duration_s`, `caption_lang`, `caption_kind`
  (manual vs auto).
- **Curated allowlist only** — start with: (1) IR / earnings uploads for holdings + watchlist
  when discoverable, (2) a short hand-picked channel list (macro / sector experts you already
  trust). No open-web “ingest all finance video.”
- **Reuse consumers** — after insert, the same summarize / relevance / ticker-extract paths as
  other articles; do **not** build a separate YouTube meta stack.
- **Storage / egress hygiene** — fetch for internal analysis; don’t re-host video; pace and
  proxy egress; skip age-restricted / no-caption videos cleanly.
- **Queue-managed LLM** — any transcript summarization goes through the AI task queue like
  other article enrichment.

#### Runtime deps (K1)

Pinned in `web_dashboard/requirements.txt`: a **caption provider** library for caption bodies
and a **listing client** for allowlisted channel/playlist discovery, metadata, and VTT
fallback. Thin local wrapper in `yt_captions.py` — do not vendor random one-off CLIs.
Pin versions; treat fetch failures as soft-skip (`blocked` / `no_captions` / …).

#### K checklist (recommended order)

- [x] **K1 · PoC caption fetch** — **done 2026-07-27:** `web_dashboard/yt_captions.py` +
  `scripts/yt_caption_poc.py`; caption provider first (manual then auto EN), listing-client
  VTT fallback. Soft-fail reasons: `blocked` / `age_restricted` / `no_captions` / …. Details in
  [`PHASE_JK_PLAN.md`](PHASE_JK_PLAN.md) K1 notes.
- [x] **K2 · Normalize → `research_articles`** — **done 2026-07-29:**
  `web_dashboard/yt_articles.py` + `scripts/yt_article_ingest.py` (run-once, one
  video or one `youtube_sources` row). Upsert by canonical watch URL (unique `url`);
  `article_type = 'YouTube Transcript'`; title/`published_at` from video metadata; body =
  cleaned captions capped at `YOUTUBE_TRANSCRIPT_MAX_CHARS` (64k default);
  `source = youtube:{channel_id}` (channel grain — never bare `youtube.com`, so source-ROI
  can rank an IR channel apart from a macro pundit). Collector facts (`video_id`,
  `channel_id`, `duration_s`, `caption_lang`, `caption_kind`) live in the new additive
  `research_articles.source_metadata` JSONB (migration
  `database/migrations/2026-07_add_article_source_metadata.sql`) — not `claims`, which the
  summarizer overwrites. Summarize + ticker extraction reuse the
  `symbol_article_scraper_job` path, queue-managed via new AI-task-queue job
  `youtube_transcript_summary` when enabled (falls back to inline). Transcript summarizer
  budget raised to 16k chars so an hour-long call keeps its Q&A; bodies over that (or
  duration ≥ 20 min) route to Z.AI GLM with a 48k high-context budget — never WebAI.
  Retention/domain-health
  deferred with K3 (there is still no scheduled `delete_old_articles` caller for any type,
  and domain health is keyed on hosts, not channels).
- [x] **K3 · Allowlist job** — **done 2026-07-29:** `web_dashboard/scheduler/jobs_yt.py`
  (`youtube_caption_ingest_job`) + flat-playlist listing in `yt_captions.py`
  (`list_source_videos` / `list_channel_videos` / `list_search_videos`) + ops CLI
  `scripts/yt_sources_poll.py` (`--dry-run` / `--source-id` / `--list-only`). Polls every
  enabled `youtube_sources` row newest-first, stops at the `last_video_id` cursor, skips URLs
  already in `research_articles`, and lands the rest through the K2 `ingest_video`. Caps:
  `max_videos_per_poll` per source (default 5) + `YOUTUBE_INGEST_MAX_PER_RUN` (default 20)
  across the run. Cursor advances to the newest **listed** id unless a *retriable* failure
  (`blocked` / `unknown` / `dependency`) or a cap hit occurred — so one caption-less video can
  never stall a channel, and a rate-limit block re-walks the same window next poll. Soft-fails
  update `last_error_reason` / `consecutive_failures` / `captions_ok` without escaping the
  source loop. Registered daily at **5:20 AM ET** but `enabled_by_default: False` until ops
  curates the allowlist (and adds `YOUTUBE_PROXY_URL` if the host gets blocked).
  Holdings-scoped relevance filters `funds.is_production = true`. Deferred: ticker-expanding
  IR search, map-reduce chunking, retention. Details in
  [`PHASE_JK_PLAN.md`](PHASE_JK_PLAN.md) K3 notes.
- [x] **K4 · Enrichment parity** — **done 2026-08-06:** all 45 `YouTube Transcript` rows carry
  summary + sentiment + claims. `AI_QUEUE_ENABLED` unset means enrichment runs inline, so no
  queue wiring was needed. Embeddings were the one real gap: the K8 sweep landed 30 rows with
  `embedding IS NULL` (no `ollama_client` passed), which silently excludes a row from every
  similarity path — fixed and backfilled.
- [x] **K8 · Pull retrieval (holdings sweep)** — **done 2026-08-06:**
  `web_dashboard/yt_holdings_search.py` (name→video confirmation, §26) +
  `web_dashboard/scheduler/jobs_yt_sweep.py` (`youtube_holdings_sweep` job, daily 6:00 AM ET)
  + `scripts/yt_holdings_sweep.py` as the CLI over the same core. Reaches ~92% of the book vs
  K3's 8%. Two things the job does that a hand-run does not need: pre-filter against
  `research_articles` (`ingest_video` fetches captions *before* its own exists check, so a
  nightly re-offer would burn the whole budget on known videos), and round-robin the fetch
  budget across holdings so coverage wins over depth. Cap: `YOUTUBE_SWEEP_MAX_FETCHES` (15).
- [x] **K5 · Source-ROI slice** — **done 2026-09-29.** Stances since 2026-07-30 split by
  whether their `evidence.article_ids` cite a `YouTube Transcript`, and by whether the cited
  channel is on the allowlist (`youtube_sources`) or only reached via the K8 sweep. Same
  after-cost hit rule and day-bucketed shuffled baseline as `/track-record`:

  | Cites | n 7d | edge vs shuffled 7d | n 30d | edge vs shuffled 30d | mean excess after cost 30d |
  |---|---|---|---|---|---|
  | Allowlist video | 138 | **+11.3pp** | 111 | **+5.9pp** | **+3.75** |
  | Sweep-only video | 1,552 | −1.2pp | 861 | −2.3pp | −2.01 |
  | No YouTube, same tickers | 386 | +5.7pp | 323 | −0.2pp | −0.18 |

  **Verdict: keep the allowlist; the sweep was feeding stale evidence.** 66% of sweep videos
  were published >30d before fetch (31% >1y; some from 2010) because YouTube search ranks by
  all-time relevance, and both analysis services select articles by first-known clock
  (`available_at`/`fetched_at`), so an old video read as fresh news. In stances citing
  YouTube, ~50% of cited articles were transcripts. Observational, overlapping daily stances
  — effective n is smaller than shown; per-channel n is too thin to rank channels.
  **Fixes (same PR):** evidence queries in `ticker_analysis_service` / `meta_analysis_service`
  now require `published_at` within `ARTICLE_EVIDENCE_MAX_PUBLISH_AGE_DAYS` (default 30, `0`
  disables) of the first-known clock (`pit_time.article_fresh_publish_predicate`) — drops
  376/726 transcripts, 59/396 Alpha Research, 20/2,205 Ticker News; and the sweep refuses
  videos older than `YOUTUBE_SWEEP_MAX_AGE_DAYS` (30) — checked via `fetch_video_metadata`
  (no caption quota) while planning fetches, so a stale hit costs no budget and is not
  re-offered nightly, with a second guard in `ingest_video`. Date-sorted search was tried
  and dropped: yt-dlp 2026.07.04 has no `ytsearchdate`, and the `sp=CAI%253D` results URL
  no longer sorts by date (verified live).
  **Re-check done 2026-11-02** (`web_dashboard/scripts/k5_youtube_source_roi.py`, same
  after-cost rule + day-bucketed shuffled baseline, within-group):

  | Cites | n 30d | edge vs shuffled 30d | mean excess after cost 30d |
  |---|---|---|---|
  | Allowlist video | 165 | **+4.4pp** | **+1.15** |
  | Sweep-only video | 1,803 | −1.6pp | −1.51 |
  | No YouTube, same tickers | 435 | −2.2pp | −0.45 |

  Allowlist still earns its keep. Sweep is ~neutral (no worse than same-ticker stances without
  video). Post-fix sweep at 7d moved −3.4pp → **+3.6pp** (n=420), but only ~76 post-fix rows had
  30d outcomes — **re-check again ~2026-12-01 (K15)**. **Policy: never disable the sweep; curate it.**
  Per-channel 30d spread is wide: Global Market Pulse +9.9pp, Big Picture Investing +3.8pp,
  Schwab +2.8pp vs Jerry Romine −14.1pp, Scott's Stock DD −12.4pp, Dividend Guy −11.3pp,
  Dougie Finance −8.3pp, Satyajit Dasgupta −7.6pp (overlapping daily stances — a shortlist, not
  a verdict). Caveat: ~25% of Sep–Oct transcripts in this sample had a leaked-reasoning
  "summary" (no tickers/claims, NEUTRAL) until the 2026-11-02 backfill; re-run after.
- [x] **K12 · Channel blocklist** — done 2026-11-03. `web_dashboard/yt_channel_policy.py`:
  default = the 7 worst K5 channels; override via `system_settings.youtube_channel_blocklist`
  (`[{"channel_id","name","reason"}]`, `[]` blocks nothing). The sweep skips blocked channels
  before any caption fetch; ticker + meta analysis drop their transcripts from evidence (30 rows
  today). `youtube_sources.confidence_weight` is still never read by the evidence path.
- [x] **K13 · Promote / block shortlist** — done 2026-11-03. `k5_youtube_source_roi.py` ends with
  both lists (promote: sweep, edge ≥ +3pp and mean excess > 0; block: edge ≤ −7pp or mean
  excess ≤ −8). Run monthly; ~~a human approves~~ to be auto-applied by §2.8 **Z4**. 2026-11-02 data: promote Global Market Pulse,
  Big Picture Investing, Global News Daily, MB Capital; block AlphaStreet, Investing Talk
  Podcast, Fyfull (excess only, edge ~0). **2026-11-03 decision:** promoted Global Market Pulse
  (`UCILqmk1-PYEOsgKr_kEAotA`) and Big Picture Investing (`UCD6YjhZMNj_iz1tDAxc97_w`) to
  `youtube_sources`; the other promote/block candidates wait for the re-check.
- [ ] **K15 · Monthly YouTube re-check — next ~2026-12-01** (then monthly). Run
  `python web_dashboard/scripts/k5_youtube_source_roi.py` (or `--print-sql` + `--input` from a
  cloud session) and decide:
  1. Did the two promoted channels hold up as allowlist? Added 2026-11-03 as `youtube_sources`
     ids 16–17 (polling OK, first videos landed). **Caveat:** the script classifies by *current*
     `youtube_sources` membership, so their pre-promotion sweep history — the reason they were
     promoted — now counts as "Allowlist video" and flatters that group. Judge them only on
     stances from 2026-11-04 on, and read the allowlist row with and without them.
  2. Approve or reject the script's K13 PROMOTE / K12 BLOCK lists (block = add to
     `system_settings.youtube_channel_blocklist`; promote = add a `youtube_sources` row).
  3. Post-fix sweep: the 2026-11-02 run had only ~76 post-staleness-fix rows with 30d outcomes
     (7d edge −3.4pp → +3.6pp). Confirm at 30d.
  4. Newsletters (wired in 2026-11-03): edge of stances with evidence family `newsletters`.
  5. Re-run once the 2026-11-02 transcript backfill is ≥30d old — ~25% of the Sep–Oct sample
     had broken summaries.
- [ ] **K14 · YouTube on Today** — "what YouTube said this week about your holdings"; Today/Ideas
  only read Alpha Research / Opportunity Discovery today, so transcripts surface only via stances.
- [ ] **K6 · Optional ASR fallback** — only for allowlisted no-caption videos; local/cheap
  model; still land as the same article type.

#### Still gated / out of scope for K

| Item | Why |
|------|-----|
| Vacuuming trending finance YouTube | Noise + allowlist discipline; keep sources curated |
| Parallel “video insights” UI/stack | Must flow through `research_articles` |
| Replacing paid transcript vendors as a dependency | Optional later; captions-first is free enough for v0 |
| Auto-trading on video-derived stances | Same north star — human approval |

### Phase L — Winners-first precursor study

**Created 2026-11-12** (cream's idea). Index-relative scoring says ideas lag, but most stocks
move with their sector, and the market has been volatile. So work backwards: find the stocks
that beat their **peers**, explain the move with hindsight, find the signals that came *before*
it, and keep only signals that also hold up on data they were not found on. Fully automatic
(§2.8): no step waits on a human.

| Step | What | Guard against | Status |
|---|---|---|---|
| **L1** | **Peer-relative winners/losers.** Universe = IVV/IWM/IWC members on the *earliest* `etf_holdings_log` date (keeps later-delisted names → no survivorship). Peer group = **sector × size band** (large/small/micro). `securities.industry` is empty for ~97% of names; industry peers are a later refinement. 63-trading-day windows starting each month from Jan 2026. `rel = return − peer median`; top 10% per group = winner, bottom 10% = loser, rest = control. Also re-scores `alpha_idea` against peers. Script: `web_dashboard/scripts/winners_study.py` (`prices` / `label` / `rescore-ideas`, `prices --fill` for rate-limited gaps), cache in the host-mounted `logs/study/`. **Done 2026-11-12:** 2,854-name universe, 30 peer groups, 8 windows (Jan–Aug starts), ~275 winners / ~245 losers per window → `logs/study/windows.csv.gz`. 168 tickers have no yfinance data (mostly delisted), so some survivorship remains. **Ideas vs peers** (same 1,094 rows scored both ways): 30d hit 48.0% / mean −1.87% (median −0.39%) vs index −1.32%; 90d 42.7% / −1.88% vs index −2.50%. **Sector moves don't explain the lag:** bullish ideas still trail their own peers by ~2% over 1–3 months, and the mean is worse than the median, so a few blow-ups drag it down. | Sector moves passing as skill; survivorship | ✅ done |
| **L3b** | **ARK copy-trade backtest (2020-09 → 2026-11).** 27,050 trades of the six active ARK funds from ARK's own daily trade notifications (archived by arkfunds.io; decisions, not fund flows). Entry at the close of the day after the trade; excess = stock − the trading fund's own ETF; month-clustered bootstrap. Design fixed before results: `web_dashboard/scripts/ark_history_study.py`. 99.3% of events priced. **Result: ARK's trades are anti-signals.** Over 63 days, buys −2.4% vs the fund, sells +2.7%, buy−sell **−5.0 pp (CI −8.0…−2.0)**; at 126 days, −10.0 pp (CI −15.0…−5.3). Large trades show the same sign (−3.4 pp at 63d). Negative in 5 of 6 funds and in every year 2021–2026; only the 4-month 2020 stub is positive. **Not just momentum:** ARK buys after a name fell (median −9.9 pp vs the fund over the prior 63 days) and sells after it rose (+7.3), but within each prior-return quintile buys still trail sells by 1.4–8.0 pp. **Portfolios** (equal weight, names traded in the last 63 days, no costs, 2020-12 → 2026-11): copy buys −1.4%/yr, copy sells +8.9%/yr, ARKK −7.8%/yr, QQQ +15.2%/yr, SPY +14.5%/yr. **Verdict:** copying ARK loses money; fading it beats ARK but not the index, so it is not a strategy either. Its use is as a mild **bearish flag** ("ARK has been adding X") to score forward in L4. The 2026 L3 'ARK names outperform' effect was universe exposure, consistent with this. Theme/index ETFs are rules-based and have no free multi-year holdings archive; their 2026 adds/cuts showed nothing (L3). | Copy-trading a famous manager because their names are in the news | ✅ done |
| **L2** | **Hindsight theses (LLM, ~200 calls).** For sampled winners *and losers*, read the articles around the window; label the catalyst (earnings/guidance, M&A, contract/FDA, theme/rotation, squeeze, unexplained) and propose "what should have tipped us off". Proposals are **candidates for L3, not evidence**. AI task queue. | Narrative fallacy: every winner has a good story | — |
| **L3** | **Precursor lift.** For each candidate signal, how often it appears in the 30–60 days *before* the window (point-in-time dates only: `disclosure_date`, `fetched_at`, `analysis_date`) among winners vs losers vs controls → lift + CI. Sources: insider buys/clusters, congress buys, ETF adds/weight increases (`etf_holdings_changes`), article volume/sentiment spikes, `signal_analysis`, dilution (negative), our own stances. No fundamentals: only today's snapshot exists, so they would leak the future. Script: `web_dashboard/scripts/precursor_study.py` (60-day pre-period; each signal judged only on windows its source fully covers; diff of winsorised mean `rel` with vs without the signal, ticker-clustered bootstrap CI; discovery = Jan–Apr starts, holdout = Jun–Aug, May skipped as the overlap gap). **Done 2026-11-12: nothing confirmed.** Three signals passed discovery and all failed the holdout: `article_burst` (+15.9 pp → −0.1), `article_bullish` (+4.3 → −0.8), `insider_sell_heavy` (+4.0 → −1.5). Those were regime effects, not precursors. Insider buys, insider clusters, congress buys and our own bullish ideas show no lift in either period (ideas only have holdout coverage: +0.1, CI −3.0…+3.4). Momentum (top or bottom 10% over the prior 60 days) went from neutral to about −3.5 pp, i.e. mean reversion in Jun–Aug. **ETF signals, flow-adjusted (rerun same day).** A raw share-count change is mostly fund flow: creations and redemptions move every holding by the same %. So signals use only new positions, exits, and a holding's % change minus the fund's median % change that day (±2 pp), over a 30-day pre-period, per family: ARK active, ARK indexed (PRNT/IZRL), 16 theme ETFs, iShares (feed dead since 2026-05-15, discovery only). Results: **theme-ETF adds and cuts show nothing** (cuts +7.0 in discovery → −1.2 in holdout). iShares adds and cuts show nothing. **ARK adds** come out +5.9 pp (CI crosses 0) and +7.7 pp (CI +1.0…+16.3), **but ARK cuts are just as positive** (+3.0 / +9.6). So the earlier `ark_buy` effect is "names ARK trades in outperformed their peers in 2026", not ARK's judgement. The real test is adds *versus* cuts on the same names, over years of history; that is the next step (ARK daily-trade archive). ARK new positions are too rare to judge (14 in ten months). Outputs: `logs/study/precursor_{features.csv.gz,discovery.csv,holdout.csv}`. | Base rates: a signal that is equally common before losers is noise | ✅ done |
| **L4** | **Out-of-sample + forward scoring.** Discover on Jan–Jul windows, confirm on Aug–Oct (untouched until then). Survivors are frozen as rules and written to `stance_history` as `precursor:<rule>` sources, scored by `stance_outcomes` like `alpha_idea`; Z6 demotes them if they decay. **Started 2026-11-12:** first rule live is `precursor:ark_buy` (BEARISH on the first ARK active-fund buy of a name in 30 days; from L3b), written nightly at 23:15 ET by `scheduler/jobs_ark_trade_ledger.py` from arkfunds.io and scored like any source. The job fails loudly if the API is down. **Monthly re-test:** `scheduler/jobs_phase_l_restudy.py` (first Saturday 03:00 ET) re-runs L1+L3. Discovery stays frozen (windows before 2026-05-01) while the holdout grows (windows from 2026-06-01). ETF changes against a snapshot more than 7 days old are dropped (feed outages). The result goes to `logs/study/precursor_latest.json` and the weekly retro section "Signal re-test (monthly)". | Multiple comparisons: dozens of signals × windows find some by luck | 🟡 running |

### Phase B–F checklist (2026-06-10)

- [x] **B · §2.1** `/today`, `GET /api/today/briefing`, `today.ts`
- [x] **B · §2.2** `/ideas`, `idea_triage` table, triage API + `ideas.ts`
- [x] **C · §2.4** `/track-record`, `GET /api/track-record/summary`, verdict calibration slice
- [x] **D · §2.3** `GET /api/ticker/<ticker>/evidence-timeline` + dossier timeline panel on ticker details
- [x] **D · §2.5** `_freshness_badge.html` component (reuse on AI surfaces incrementally)
- [x] **D · §4.4** `GET /api/earnings/calendar` (yfinance, no persistence)
- [x] **E · Shape C** `contradiction_drilldown_job` (audit #4 gate; AI task queue)
- [x] **E · weekly retro** `weekly_stance_retro_job` (log summary; Mailgun digest hookup next)
- [x] **F · §4.1** `dilution_watch_job` advisory V1 (ticker scope scan; EDGAR hookup next)
- [ ] **F · §4.5/4.6** short interest / 13F — **gated by Phase H1** (source-ROI); not started
- [x] **Quick win · §4.2** insider cluster buys (2026-06-11): `insider_clusters_service.py`,
  `GET /api/insiders/cluster-buys`, Today-screen block. 3+ distinct insiders buying within
  30d, held/watchlist tickers ranked first. Live check found 15 clusters on day one.
  **Note (2026-07-15):** Today-only — not yet in ticker meta bundle (Phase H2).
- [x] **Quick win · §4.3** liquidity/exit-risk panel (2026-06-11): `liquidity_service.py`,
  `GET /api/liquidity/panel`, Today-screen block. Days-to-exit = shares / (10% × 1-mo avg
  daily volume), share-based so currency never enters the math; yfinance volumes cached 6h
  and kept out of the briefing payload (panel loads async). Holdings-table column still open.
- [x] **§2.6 Insights review loop** (2026-07): due queue + `insights_thesis_evaluation`; R1
  meta injection + R2 Today/Ideas attention + R3 thesis advice → `stance_history` **all shipped**.
  Pattern for Phase H2 bundle injection.

Quick wins remaining: 2.5 badges rollout slots into any phase as a palate cleanser.

### Phase G checklist (planned 2026-06-11)

Full specs, research tasks, and acceptance criteria live in
[`docs/PHASE_G_PLAN.md`](PHASE_G_PLAN.md) — keep the two checklists in sync.

- [x] **G1** stance evidence provenance (article IDs into `stance_history.metadata`) — P0,
  unblocks the source-ROI report; every stance written without it is unattributable forever.
  Shipped 2026-06-13.
- [x] **G3** dilution watch via **shares-outstanding** (free; yfinance `get_shares_full`) —
  **shipped 2026-06-14**; replaces the §4.1 placeholder; detects realized dilution for **all
  tickers incl. `.TO`**; live run flagged GLO.TO +59%, GANX +37%, OKLO +25%, PANW +21% (365d),
  LTRX +12% (90d). *SEDAR+/SEDI dropped: only free path is a CAPTCHA bypass (ToS), only clean path
  is a paid feed (declined); Canadian insider gap accepted.*
- [x] **G2** **EDGAR (US)** filing-risk watch (`filing_events`, new `sec_filings` job): the
  *forward* dilution signal (shelf/S-3) + distress/late-filing, delisting, activist 13D —
  categories the share count can't show. **Shipped 2026-06-14** (shared SEC client, ticker→CIK
  map, classifier, Today `filing_alerts` block + dossier timeline, 21 tests; `enabled_by_default`
  True in prod). See [`PHASE_G_PLAN.md`](PHASE_G_PLAN.md) G2.
- [x] **G4** confluence scorer (`confluence_events`, ledger hook at score ≥ 3, Today block) — shipped 2026-06-17
- [x] **G5** weekly retro → Mailgun digest — **code shipped 2026-06-20** (`retro_digest_service.py`);
  account-based recipient resolution + deploy default shipped as **Phase H3** (2026-07-16)
- [x] **G7** Canadian insider coverage via yfinance (`source` on `insider_trades`, weekly job) — shipped 2026-06-20
- [ ] **G6** FINRA daily short volume (optional) — **gated by Phase H1**; do not start in H

## Post-ship verification (2026-06-20)

Checked with `web_dashboard/scripts/verify_stance_pipeline.py` (read-only; rerun anytime):

- **Ledger is live.** Meta + ticker_analysis hooks writing nightly; G1 provenance at
  100% for those sources (action_queue stores `verdict` in metadata by design — not
  the `evidence` article-ID manifest).
- **`stance_outcomes` scoring live.** First 7d scores landed **2026-06-19** (~127 rows
  by 2026-06-20). Track-record `/track-record` uses 7d data now; **30d horizon matured
  ~2026-07-10** — Phase H1 (source-ROI) is unblocked. Fixed 2026-06-20: NaN yfinance returns
  no longer crash `build_track_record_summary` (purged + skipped on insert).
- **`sec_filings` enabled in prod** — `filing_events` populated; job runs weekdays 18:30 ET.
  **Note (2026-07-15):** Today/dossier only — not in meta bundle until H2.
- **`confluence` live** — events + Today block shipping. **Same gap:** not in meta bundle (H2).
- **G5 retro Mailgun** — code shipped (`retro_digest_service.py`); Phase H3 now resolves
  the `Lance Colton` dashboard account to its current profile email at send time.
- **`idea_triage` empty of human decisions** at June verify — **H7 re-check 2026-07-27:
  still 0 human rows** (~695 Alpha/Opportunity articles in pool). Ideas quality P1–P4
  shipped same day; any `auto_cleanup` dismissals are machine hygiene, not engagement.
  ~~Product signal on human use remains open until Accept/Dismiss get clicked.~~ Human use is
  no longer the measure. See §2.8 Z1 (2026-11-12).

Two real findings from the June 2026 ledger rollout (still relevant):

1. **Test-fund pollution reached the LLM pipeline.** `get_tickers_to_analyze()` pulled
   holdings from **all** funds, and test-suite runs leave TEST_* funds with fixture
   positions (STOCK1, FIFO, COMPLEX, …) in prod Supabase — so the nightly job spent real
   model cycles on fake tickers and wrote them into `ticker_analysis`,
   `ticker_meta_analysis`, and the new ledger. **Fixed in code** (holdings now filtered to
   `funds.is_production = true`, with unfiltered fallback if the lookup fails; tests in
   `tests/test_ticker_analysis_service.py`). **Data cleanup is a manual step:**
   `python web_dashboard/scripts/cleanup_test_fund_pollution.py --fix-tfsa --apply`.
2. **TFSA was never flagged `is_production`.** Only Project Chimera and RRSP carry the
   flag, so the action-queue AI review job (and now the holdings filter) silently skip
   TFSA. The cleanup script's `--fix-tfsa` flag corrects it.

Root cause worth keeping in mind: the test suite writes into prod Supabase (TEST_*
funds). Until tests run against the Docker sandbox by default, expect recurring
TEST_* residue — production jobs must filter by `is_production`.

## Guardrails (carry over from the meta roadmap, plus new)

- **No autonomous trading.** Outputs are suggestions a human approves. Ever. (The Z2 paper
  book is simulation in the Research DB, not trading.)
- **Nothing depends on human review (2026-11-12).** Every feature must run, be measured and
  improve with zero human reads or clicks. Human actions are optional extra signal, never a
  gate or success metric. A surface that makes a claim ships with its automatic scorer. See
  [§2.8](#28-zero-review-operation--backlog-do-first).
- **No new collection jobs until the Learn layer says which existing ones earn their keep.**
  As of 2026-07-15 that means: **finish Phase H1 (source-ROI) before G6 / §4.5 / §4.6 / §5.3.**
  Phase I (WorldMonitor borrows) starts **after Phase H closes**; I1 is a quality fix on
  existing news paths, not a license to add feeds early. Phase J (event/news catalyst
  backtesting) starts **after I1**; it mines existing articles + curated event windows — do
  not invent new event collectors until J4 proves repeatable signal. Phase K (YouTube
  captions → articles) is an allowlisted new collector — start only after H closes (prefer
  after I1); kill channels that fail the source-ROI slice (K5).
- **No AGPL infection.** WorldMonitor platform code is AGPL-3.0 — learn locally from
  `.research_worldmonitor/` (gitignored); reimplement algorithms clean-room or use the MIT
  SDK. Never merge their TypeScript handlers into this app.
- **No collector-into-a-void.** If a job writes data with no route, analysis, or ledger consumer,
  either ship the consumer or disable the job. (Executive trades: scoring v1 shipped as H6;
  spot-check before considering kill.)
- New value must be a **new artifact type, a queue decision, or a screen** — not "more articles."
  Prefer **reading existing scored/structured outputs back into synthesis** (Phase H2/H4) over
  new collectors.
- New LLM call sites go through `collect_with_summary_model_chain` and the **AI task queue**
  (queue-managed; don't add new global-mutex jobs).
- Additive schema only: new tables/columns with fallbacks; never repurpose
  `ticker_meta_analysis`'s UPSERT semantics — the ledger is a **separate** append-only table.
- Flask is production; Streamlit is prototype-maintenance only. Edit TypeScript in
  `web_dashboard/src/js/`, never `static/js/`. Don't delete `verification/`.
- Keep this doc updated when phases land; it is linked from the README's top.

---

## Appendix — Agent kickoff prompts

Ready-to-paste prompts for a coding agent (Cursor plan mode, etc.) live here so they're never
lost. Paste as-is; each instructs the agent to read the relevant doc first.

### Phase H kickoff (current — use this one)

> You are working in the Portfolio-AI repo (Windows + PowerShell, venv at `.\venv`). Read
> `docs/ROADMAP.md` in full — especially **Key findings from the 2026-07-15 design review** and
> **Phase H** — plus Guardrails and `.claude/CLAUDE.md` / `AGENTS.md` for conventions (Flask is
> production; edit TypeScript in `web_dashboard/src/js/` never `static/js/`; Decimal for money;
> TEST fund for local data; run the right pytest suite).
>
> Implement Phase H **in checklist order (H1 → H2 → H3 ops → H4 → H5 → H6 → H7), one item per
> PR-sized change set**. H1 (source-ROI) is P0 and gates new collectors. H2 mirrors Insights R1
> meta-bundle injection (feature-flagged artifact families: insider clusters, dilution/filing/
> confluence, prior stance + track record). H3 is ops-only (`RETRO_DIGEST_RECIPIENTS`). Do **not**
> start G6, §4.5, §4.6, or §5.3 in this phase.
>
> Hard rules: no autonomous trade execution; no new collection jobs; additive schema only;
> holdings-scoped work filters `funds.is_production = true`; don't touch `verification/`;
> check off Phase H items in `docs/ROADMAP.md` as they land; run relevant tests before declaring
> done. Where the review contradicts the codebase, trust the codebase and update the roadmap.

### Phase G kickoff (historical — G1–G5 + G7 shipped; G6 gated)

> You are working in the Portfolio-AI repo (Windows + PowerShell, venv at `.\venv`). Read
> `docs/PHASE_G_PLAN.md` in full — it was the Phase G implementation brief — plus the Guardrails
> section of `docs/ROADMAP.md` and `.claude/CLAUDE.md` for conventions (Flask is production,
> Streamlit is prototype-only; edit TypeScript in `web_dashboard/src/js/` never `static/js/`;
> use Decimal for money; run `python -m pytest tests/ -v` and keep it green).
>
> **Note:** Active work moved to **Phase H** in `docs/ROADMAP.md` (2026-07-15). Only pick up
> remaining G6 if Phase H1 source-ROI has cleared the new-collection guardrail.
>
> Implement any remaining Phase G item **one PR-sized change set**. Where this plan contradicts
> the codebase, trust the codebase and update the plan.
>
> Hard rules (the plan repeats them with detail): no autonomous trade execution; additive
> schema only; holdings-scoped jobs must filter `funds.is_production = true`; paginate
> Supabase REST past its 1000-row cap; SEC fair-access headers + throttling; if a data
> source's ToS is unclear or requires defeating an anti-bot measure, deliver a feasibility memo
> and stop for a human decision instead of working around it (this is why SEDAR+/SEDI was
> dropped); no new LLM call sites except where the plan marks
> them optional (and then only via `collect_with_summary_model_chain` + the AI task queue);
> don't touch `verification/`; check items off in both `PHASE_G_PLAN.md` and `ROADMAP.md` as
> they land; run the relevant test suite before declaring any item done. If a data assumption
> fails (a table or column the plan names doesn't exist), stop and re-verify against
> `docs/database/research_schema.md` and `database/schema/` rather than guessing.

### Phases A–F kickoff (historical — shipped 2026-06-10/11)

> You are working in the Portfolio-AI repo (Windows + PowerShell, venv at `.\venv`). Read
> `docs/ROADMAP.md` in full — it is the master plan — plus the Guardrails section of
> `docs/meta_analysis_roadmap.md` and `.claude/CLAUDE.md` for conventions (Flask is production,
> Streamlit is prototype-only; edit TypeScript in `web_dashboard/src/js/` never `static/js/`;
> use Decimal for money; run `python -m pytest tests/ -v` and keep it green).
>
> Implement the roadmap **in phase order, one phase per PR-sized change set**, starting with
> Phase A (Pillar 1): (1) `stance_history` append-only table in the Research DB matching the
> migration style of `ticker_meta_analysis`, with INSERT hooks in `meta_analysis_service.py`,
> `ticker_analysis_service.py`, and the action-queue AI review job (per ROADMAP §1.1: record
> the queue item's mechanical action as stance with fund_key; store the non-directional AI
> verdict as metadata — the action is computed in-memory and never persisted, so hook at
> review time), deduped against the latest row per (ticker, source, fund_key); (2) `stance_outcomes` scoring job
> (`web_dashboard/scheduler/jobs_stance_outcomes.py`, nightly, no LLM) computing 7/30/90-day
> returns vs ^RUT from existing benchmark data; (3) `GET /api/dashboard/stance-flips` API.
> Write unit tests for each (see `tests/test_jobs_rebalance.py` for job-test patterns). Then
> proceed to Phase B (Today screen per ROADMAP §2.1, then Ideas inbox §2.2), Phase C
> (track-record screen §2.4), Phase D (§2.3, §2.5, §4.4), Phase E (§Pillar 3), Phase F (§4.1+).
> Also run the six "cheap learn" SQL audits from `docs/meta_analysis_roadmap.md` (Exploratory
> section) early and write the results into `docs/ROADMAP.md` under a new "Cheap-learn results"
> heading.
>
> Hard rules: no autonomous trade execution; no new data-collection jobs; new LLM call sites
> must use `collect_with_summary_model_chain` and the AI task queue; additive schema only —
> never alter `ticker_meta_analysis`'s existing UPSERT; don't touch the `verification/` folder;
> update `docs/ROADMAP.md` phase table and check off items as you complete them; run the
> relevant test suite (`tests/test_flask_*.py` for Flask changes, `-k "not flask"` for core)
> before declaring any phase done. If a data assumption fails (e.g., a table or column named in
> the roadmap doesn't exist), stop and re-verify against `docs/database/research_schema.md` and
> `database/schema/` rather than guessing.

### Phase J / K kickoff (backlog — do not start until H closes + prefer I1)

> You are working in the Portfolio-AI repo (Windows + PowerShell, venv at `.\venv`). Read
> `docs/ROADMAP.md` Phase J and Phase K, then **`docs/PHASE_JK_PLAN.md` in full** (integration
> map). Also Guardrails in ROADMAP and `AGENTS.md` (Research DB via Postgres for articles;
> Flask uses SupabaseRepository for fund data; Decimal; TEST fund locally).
>
> Implement **one checklist item per PR-sized change**. Prefer K1 PoC or J1+J3 math first —
> see kickoff snippets at the bottom of `PHASE_JK_PLAN.md`. Critical gotchas already verified
> in code: ticker meta only embeds article **title/conclusion/sentiment** (top 6 / 90d);
> Ideas inbox only lists `Alpha Research` + `Opportunity Discovery`; sector meta only reads
> `ETF Analysis`. Do **not** assume a new `research_articles` row appears on Ideas or in
> sector meta. Summarize is mandatory before YouTube rows are useful to meta.
>
> Hard rules: no autonomous trading; allowlisted YouTube only; additive Research schema;
> holdings filters use `funds.is_production = true`; AI enrichment via task queue; no AGPL
> WorldMonitor code; don't touch `verification/`; update ROADMAP checklists + PHASE_JK_PLAN
> open questions as you resolve them.
